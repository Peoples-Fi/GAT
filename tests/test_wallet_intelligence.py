import json
from datetime import datetime, timezone

import pytest

from agents import wallet_intelligence as wallet
from agents import solana_rpc


MINT = "So11111111111111111111111111111111111111112"
WALLET_A = "11111111111111111111111111111111"
WALLET_B = "Vote111111111111111111111111111111111111111"
FUNDER = "SysvarRent111111111111111111111111111111111"


def balance(owner, amount):
    return {
        "owner": owner, "mint": MINT,
        "uiTokenAmount": {"amount": str(amount), "decimals": 0},
    }


def tx(signature, block_time, owner):
    return {
        "signature": signature, "blockTime": block_time, "slot": 123,
        "meta": {
            "err": None, "preTokenBalances": [],
            "postTokenBalances": [balance(owner, 10)],
        },
    }


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def test_extract_early_wallets_orders_positive_balance_changes():
    records = [
        tx("later", 1_800_000_100, WALLET_B),
        tx("earlier", 1_800_000_000, WALLET_A),
    ]
    result = wallet.extract_early_wallet_candidates(records, MINT)
    assert [row["wallet"] for row in result] == [WALLET_A, WALLET_B]
    assert result[0]["signature"] == "earlier"
    assert result[0]["token_amount_delta"] == 10.0


def test_funding_parser_applies_wallet_and_time_window():
    acquired = 1_800_000_000
    records = [
        {"fromUserAccount": FUNDER, "toUserAccount": WALLET_A,
         "blockTime": acquired - 60},
        {"fromUserAccount": WALLET_B, "toUserAccount": WALLET_A,
         "blockTime": acquired - 90_000},
    ]
    assert wallet.extract_incoming_funders(
        records, WALLET_A, acquired
    ) == [FUNDER]


def test_shared_funder_requires_two_distinct_wallets():
    result = wallet.build_shared_funder_signals([
        {"wallet": WALLET_A, "funders": [FUNDER]},
        {"wallet": WALLET_B, "funders": [FUNDER]},
    ])
    assert len(result) == 1
    assert result[0]["wallet_count"] == 2
    assert "not proof" in result[0]["interpretation"]


@pytest.mark.parametrize("url", [
    "http://mainnet.helius-rpc.com/?api-key=secret",
    "https://example.com/?api-key=secret",
    "https://helius-rpc.com.evil.invalid/?api-key=secret",
    "",
])
def test_helius_url_guard_rejects_unsupported_endpoints(url):
    assert not wallet._helius_url_allowed(url)


def test_pagination_metadata_is_treated_as_incomplete_coverage():
    assert wallet._has_more({"data": [], "paginationToken": "next-page"})
    assert wallet._has_more({"data": [], "pagination_token": "next-page"})
    assert not wallet._has_more({"data": [], "paginationToken": None})
    assert not wallet._has_more([{"signature": "one"}])


def test_helius_url_guard_accepts_https_rpc():
    assert wallet._helius_url_allowed(
        "https://mainnet.helius-rpc.com/?api-key=redacted"
    )


def test_collection_is_disabled_without_network_or_files(monkeypatch, tmp_path):
    monkeypatch.setattr(wallet.settings, "GAT_WALLET_INTELLIGENCE_ENABLED", False)

    def forbidden(*args, **kwargs):
        raise AssertionError("network must remain disabled")

    result = wallet.collect_pending_wallet_intelligence(
        rankings_path=tmp_path / "not-present.json",
        request_callable=forbidden,
    )
    assert result["status"] == "DISABLED"
    assert result["requests_used"] == 0


def test_invalid_budget_state_fails_closed(tmp_path):
    path = tmp_path / "budget.json"
    path.write_text("{invalid", encoding="utf-8")
    with pytest.raises(wallet.WalletIntelligenceError):
        wallet._read_object(path, {})


def test_collection_is_cost_capped_cached_and_records_shared_funding(
    monkeypatch, tmp_path
):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    stamp = int(now.timestamp())
    ranking_path = tmp_path / "rankings.json"
    report_path = tmp_path / "report.json"
    budget_path = tmp_path / "budget.json"
    ranking_path.write_text(json.dumps([{
        "mint": MINT, "decision": "TRADE_CANDIDATE", "rank": 1,
    }]), encoding="utf-8")

    monkeypatch.setattr(wallet.settings, "GAT_WALLET_INTELLIGENCE_ENABLED", True)
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_RPC_URL",
        "https://mainnet.helius-rpc.com/?api-key=redacted",
    )
    monkeypatch.setattr(wallet.settings, "WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE", 6)
    monkeypatch.setattr(wallet.settings, "WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY", 150)
    monkeypatch.setattr(wallet.settings, "WALLET_INTELLIGENCE_MAX_TRANSACTIONS", 100)
    monkeypatch.setattr(wallet.settings, "WALLET_INTELLIGENCE_MAX_EARLY_WALLETS", 5)
    monkeypatch.setattr(wallet.settings, "WALLET_INTELLIGENCE_CACHE_SECONDS", 86400)
    monkeypatch.setattr(
        solana_rpc, "request_with_shared_limit",
        lambda call, *args, **kwargs: call(*args, **kwargs),
    )

    calls = []

    def fake_post(url, json, **kwargs):
        calls.append(json["method"])
        if json["method"] == "getTransactionsForAddress":
            return FakeResponse({"result": [
                tx("first-a", stamp - 300, WALLET_A),
                tx("first-b", stamp - 200, WALLET_B),
            ]})
        return FakeResponse({"result": [{
            "fromUserAccount": FUNDER,
            "toUserAccount": json["params"][0],
            "blockTime": stamp - 600,
        }]})

    result = wallet.collect_pending_wallet_intelligence(
        rankings_path=ranking_path,
        report_path=report_path,
        budget_path=budget_path,
        request_callable=fake_post,
        now=now,
    )
    assert result["status"] == "COMPLETED"
    assert result["requests_used"] == 3
    assert result["credits_estimated"] == 120
    assert result["shared_funder_signals"] == 1
    assert calls == [
        "getTransactionsForAddress",
        "getTransfersByAddress",
        "getTransfersByAddress",
    ]

    budget = json.loads(budget_path.read_text(encoding="utf-8"))
    assert budget["credits_used"] == 120
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["tokens"][0]["shared_funders"][0]["wallet_count"] == 2

    cached = wallet.collect_pending_wallet_intelligence(
        rankings_path=ranking_path,
        report_path=report_path,
        budget_path=budget_path,
        request_callable=fake_post,
        now=now,
    )
    assert cached["status"] == "CACHED"
    assert len(calls) == 3


