import json
import multiprocessing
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


def _reserve_budget_worker(path, barrier, results, daily_cap, credits):
    import time

    wallet.settings.WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY = daily_cap
    original_read_object = wallet._read_object

    def delayed_read_object(*args, **kwargs):
        value = original_read_object(*args, **kwargs)
        time.sleep(0.05)
        return value

    wallet._read_object = delayed_read_object
    barrier.wait(timeout=15)
    cycle = {"requests_used": 0, "credits_estimated": 0}
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    try:
        wallet._reserve(path, now, credits, cycle)
        results.put("RESERVED")
    except wallet.WalletBudgetExhausted:
        results.put("EXHAUSTED")
    except Exception as exc:
        results.put(f"ERROR:{type(exc).__name__}:{exc}")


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
    monkeypatch.setattr(wallet.settings, "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED", False)

    def forbidden(*args, **kwargs):
        raise AssertionError("network must remain disabled")

    result = wallet.collect_pending_wallet_intelligence(
        rankings_path=tmp_path / "not-present.json",
        request_callable=forbidden,
    )
    assert result["status"] == "DISABLED"
    assert result["requests_used"] == 0


def test_collection_is_blocked_without_manual_quota_confirmation(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(wallet.settings, "GAT_WALLET_INTELLIGENCE_ENABLED", True)
    monkeypatch.setattr(wallet.settings, "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED", False)

    def forbidden(*args, **kwargs):
        raise AssertionError("network must remain blocked before quota confirmation")

    result = wallet.collect_pending_wallet_intelligence(
        rankings_path=tmp_path / "rankings.json",
        report_path=tmp_path / "report.json",
        budget_path=tmp_path / "budget.json",
        request_callable=forbidden,
    )

    assert result["status"] == "BLOCKED_QUOTA_NOT_CONFIRMED"
    assert result["requests_used"] == 0
    assert result["credits_estimated"] == 0
    assert not (tmp_path / "report.json").exists()
    assert not (tmp_path / "budget.json").exists()


@pytest.mark.parametrize(
    "stored_date",
    ["2026-12-12", "not-a-date", "20261211"],
)
def test_reserve_rejects_future_or_noncanonical_budget_dates_without_reset(
    tmp_path, stored_date
):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    path = tmp_path / "budget.json"
    original = {
        "schema_version": 1,
        "utc_date": stored_date,
        "credits_used": 100,
        "requests_used": 4,
    }
    path.write_text(json.dumps(original), encoding="utf-8")
    cycle = {"requests_used": 0, "credits_estimated": 0}

    with pytest.raises(wallet.WalletIntelligenceError):
        wallet._reserve(path, now, 10, cycle)

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert cycle == {"requests_used": 0, "credits_estimated": 0}


def test_reserve_rejects_boolean_schema_version_without_reset(tmp_path):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    path = tmp_path / "budget.json"
    original = {
        "schema_version": True,
        "utc_date": "2026-12-11",
        "credits_used": 0,
        "requests_used": 0,
    }
    path.write_text(json.dumps(original), encoding="utf-8")
    cycle = {"requests_used": 0, "credits_estimated": 0}

    with pytest.raises(wallet.WalletIntelligenceError):
        wallet._reserve(path, now, 10, cycle)

    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert cycle == {"requests_used": 0, "credits_estimated": 0}


def test_reserve_rolls_only_a_valid_previous_utc_date(tmp_path):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    path = tmp_path / "budget.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "utc_date": "2026-12-10",
        "credits_used": 150,
        "requests_used": 9,
    }), encoding="utf-8")
    cycle = {"requests_used": 0, "credits_estimated": 0}

    wallet._reserve(path, now, 10, cycle)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["utc_date"] == "2026-12-11"
    assert saved["credits_used"] == 10
    assert saved["requests_used"] == 1
    assert cycle == {"requests_used": 1, "credits_estimated": 10}


def test_reserve_serializes_daily_budget_across_processes(tmp_path):
    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("cross-process flock test requires POSIX fork")

    context = multiprocessing.get_context("fork")
    workers = 6
    path = tmp_path / "budget.json"
    barrier = context.Barrier(workers + 1)
    results = context.Queue()
    processes = [
        context.Process(
            target=_reserve_budget_worker,
            args=(str(path), barrier, results, 30, 10),
        )
        for _ in range(workers)
    ]

    try:
        for process in processes:
            process.start()
        barrier.wait(timeout=15)

        for process in processes:
            process.join(timeout=15)
        assert all(not process.is_alive() for process in processes)
        assert all(process.exitcode == 0 for process in processes)
        outcomes = [results.get(timeout=3) for _ in processes]
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        results.close()

    assert outcomes.count("RESERVED") == 3
    assert outcomes.count("EXHAUSTED") == 3
    assert not any(item.startswith("ERROR:") for item in outcomes)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["credits_used"] == 30
    assert saved["requests_used"] == 3
    assert (tmp_path / "budget.json.lock").exists()


@pytest.mark.parametrize("credits", [0, -1, True, 1.5])
def test_reserve_rejects_invalid_credit_amounts(tmp_path, credits):
    cycle = {"requests_used": 0, "credits_estimated": 0}
    with pytest.raises(wallet.WalletIntelligenceError, match="BUDGET_RESERVATION_INVALID"):
        wallet._reserve(
            tmp_path / "budget.json",
            datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc),
            credits,
            cycle,
        )

    assert not (tmp_path / "budget.json").exists()
    assert cycle == {"requests_used": 0, "credits_estimated": 0}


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
    monkeypatch.setattr(wallet.settings, "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED", True)
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_RPC_URL",
        "https://mainnet.helius-rpc.com/?api-key=redacted",
    )
    monkeypatch.setattr(wallet.settings, "WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE", 9)
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_PARSED_SCAN_MAX_TRANSACTIONS", 1000
    )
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
        if "/v1/parsed-events/scan" in url:
            match = json.get("match", {})
            calls.append(("parsed_scan", json.get("address")))
            if "mints" in match:
                data = [parsed_result(timestamp=stamp)]
            elif json.get("address") == MINT:
                data = [pumpfun_create_event(MINT, FUNDER, stamp - 100, "creator")]
            else:
                data = [
                    pumpfun_create_event(
                        WALLET_B, FUNDER, stamp - 10_000, "prior-launch"
                    )
                ]
            return FakeResponse({
                "data": data,
                "scan": {
                    "stoppedOn": "windowEnd",
                    "scannedTransactions": 300,
                    "matchedTransactions": len(data),
                    "creditsCharged": 11,
                },
            })

        method = json["method"]
        calls.append((method, json["params"][0]))
        if method == "getTransactionsForAddress":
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
    assert result["requests_used"] == 6
    assert result["credits_estimated"] == 63
    assert result["shared_funder_signals"] == 1
    assert result["dex_buys"] == 1
    assert result["dex_sells"] == 0
    assert result["creator_status"] == "IDENTIFIED"
    assert result["creator_launches"] == 1
    assert [item[0] for item in calls] == [
        "getTransactionsForAddress",
        "getTransfersByAddress",
        "getTransfersByAddress",
        "parsed_scan",
        "parsed_scan",
        "parsed_scan",
    ]
    assert [item[1] for item in calls[3:]] == [
        MINT, MINT, wallet.PUMPFUN_PROGRAM,
    ]

    budget = json.loads(budget_path.read_text(encoding="utf-8"))
    assert budget["credits_used"] == 63
    report = json.loads(report_path.read_text(encoding="utf-8"))
    saved = report["tokens"][0]
    assert datetime.fromisoformat(saved["completed_at"]).tzinfo is not None
    assert saved["completed_at"] == report["completed_at"]
    assert saved["shared_funders"][0]["wallet_count"] == 2
    assert saved["dex_swaps"]["buys"] == 1
    assert saved["creator"]["address"] == FUNDER
    assert saved["creator_history"]["launches_returned"] == 1

    cached = wallet.collect_pending_wallet_intelligence(
        rankings_path=ranking_path,
        report_path=report_path,
        budget_path=budget_path,
        request_callable=fake_post,
        now=now,
    )
    assert cached["status"] == "CACHED"
    assert len(calls) == 6





def parsed_result(*, instruction="buy", creator=None, mint=None, timestamp=1_800_000_000):
    mint = mint or MINT
    creator = creator or FUNDER
    return {
        "signature": f"sig-{instruction}-{timestamp}",
        "blockTime": timestamp,
        "parserStatus": "OK",
        "parsed": {
            "feePayer": WALLET_B,
            "summary": {
                "type": "swap",
                "description": "parsed swap",
                "parsedData": {
                    "protocol": "jupiter",
                    "input_mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                    "output_mint": mint,
                    "in_amount": "1000000",
                    "actual_out_amount": "2500000",
                },
            },
            "instructions": [{
                "instructionName": "route",
                "decoded": {
                    "accounts": [{
                        "name": "user_transfer_authority",
                        "pubkey": WALLET_A,
                        "isSigner": True,
                    }],
                },
            }],
        },
    }


def pumpfun_create_event(mint, creator, timestamp=1_800_000_000, signature="create"):
    return {
        "signature": signature,
        "blockTime": timestamp,
        "parserStatus": "OK",
        "parsed": {
            "feePayer": WALLET_B,
            "instructions": [{
                "programId": wallet.PUMPFUN_PROGRAM,
                "programName": "pump.fun",
                "instructionName": "create_v2",
                "decoded": {
                    "args": {"creator": creator},
                    "accounts": [
                        {"name": "mint", "pubkey": mint, "isSigner": True},
                    ],
                },
            }],
        },
    }


def test_parsed_swap_classifier_proves_buy_direction_and_keeps_fee_payer_separate():
    result = wallet.classify_parsed_swap(parsed_result(), MINT)
    assert result["direction"] == "BUY"
    assert result["input_mint"] != MINT
    assert result["output_mint"] == MINT
    assert result["trader_wallet"] == WALLET_A
    assert result["fee_payer"] == WALLET_B
    assert result["trader_wallet"] != result["fee_payer"]


def test_parsed_swap_classifier_proves_sell_direction():
    record = parsed_result()
    record["parsed"]["summary"]["parsedData"]["input_mint"] = MINT
    record["parsed"]["summary"]["parsedData"]["output_mint"] = (
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    )
    result = wallet.classify_parsed_swap(record, MINT)
    assert result["direction"] == "SELL"


def test_transfer_or_unparsed_record_is_not_classified_as_dex_swap():
    transfer = parsed_result()
    transfer["parsed"]["summary"]["type"] = "transfer"
    assert wallet.classify_parsed_swap(transfer, MINT) is None

    failed = parsed_result()
    failed["parserStatus"] = "ERROR"
    assert wallet.classify_parsed_swap(failed, MINT) is None


def test_swap_summary_counts_only_decoded_buy_and_sell_events():
    buy = parsed_result(timestamp=1_800_000_010)
    sell = parsed_result(timestamp=1_800_000_020)
    sell["parsed"]["summary"]["parsedData"]["input_mint"] = MINT
    sell["parsed"]["summary"]["parsedData"]["output_mint"] = (
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    )
    transfer = parsed_result(timestamp=1_800_000_030)
    transfer["parsed"]["summary"]["type"] = "transfer"

    summary = wallet.summarize_parsed_swaps([buy, sell, transfer], MINT)
    assert summary["buys"] == 1
    assert summary["sells"] == 1
    assert len(summary["transactions"]) == 2


def test_creator_requires_decoded_pumpfun_create_argument_and_exact_mint():
    create = pumpfun_create_event(MINT, FUNDER)
    creator = wallet.extract_pumpfun_creator([create], MINT)
    assert creator["status"] == "IDENTIFIED"
    assert creator["address"] == FUNDER
    assert creator["evidence_basis"] == "HELIUS_PARSED_PUMPFUN_CREATE_ARGUMENT"

    wrong_mint = pumpfun_create_event(WALLET_B, FUNDER)
    assert wallet.extract_pumpfun_creator([wrong_mint], MINT) is None


def test_creator_launch_history_requires_same_decoded_creator_and_excludes_current_mint():
    current = pumpfun_create_event(MINT, FUNDER, signature="current")
    older = pumpfun_create_event(
        WALLET_A, FUNDER, timestamp=1_700_000_000, signature="older"
    )
    other_creator = pumpfun_create_event(
        WALLET_B, WALLET_A, timestamp=1_600_000_000, signature="other"
    )
    launches = wallet.extract_pumpfun_creator_launches(
        [current, older, other_creator], FUNDER, exclude_mint=MINT
    )
    assert len(launches) == 1
    assert launches[0]["mint"] == WALLET_A
    assert launches[0]["signature"] == "older"


@pytest.mark.parametrize(
    "invalid_value",
    [True, False, -1, 1.5, "11", float("nan"), float("inf")],
)
def test_scan_coverage_rejects_invalid_numeric_provider_metadata(invalid_value):
    coverage = wallet._scan_coverage({
        "scan": {
            "scannedTransactions": invalid_value,
            "matchedTransactions": invalid_value,
            "creditsCharged": invalid_value,
            "stoppedOn": "windowEnd",
        },
    })

    assert coverage["scanned_transactions"] is None
    assert coverage["matched_transactions"] is None
    assert coverage["credits_charged"] is None
    assert coverage["complete_for_scanned_scope"] is True


def test_scan_coverage_preserves_nonnegative_integer_provider_metadata():
    coverage = wallet._scan_coverage({
        "scan": {
            "scannedTransactions": 1000,
            "matchedTransactions": 0,
            "creditsCharged": 11,
            "stoppedOn": "windowEnd",
        },
    })

    assert coverage["scanned_transactions"] == 1000
    assert coverage["matched_transactions"] == 0
    assert coverage["credits_charged"] == 11


def test_creator_history_marks_scan_coverage_and_launch_frequency():
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)
    creator = FUNDER
    launch = {
        "mint": WALLET_A,
        "created_at": "2026-12-10T00:00:00+00:00",
        "signature": "prior-launch",
    }
    complete_scan = {
        "data": [pumpfun_create_event(WALLET_A, FUNDER)],
        "scan": {
            "stoppedOn": "windowEnd",
            "scannedTransactions": 2,
            "matchedTransactions": 1,
            "creditsCharged": 11,
        },
    }
    summary = wallet.summarize_creator_history(
        creator, [launch], complete_scan, now
    )
    assert summary["status"] == "AVAILABLE"
    assert summary["launches_returned"] == 1
    assert summary["launches_last_7d"] == 1

    partial_scan = {
        "data": [],
        "paginationToken": "next",
        "scan": {"stoppedOn": "budget", "scannedTransactions": 1000},
    }
    partial = wallet.summarize_creator_history(
        creator, [], partial_scan, now
    )
    assert partial["status"] == "PARTIAL"
    assert partial["coverage"]["pagination_pending"] is True


def test_parsed_scan_uses_scoped_endpoint_and_reserves_worst_case_credits(
    monkeypatch, tmp_path
):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_RPC_URL",
        "https://mainnet.helius-rpc.com/?api-key=redacted",
    )
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_PARSED_SCAN_MAX_TRANSACTIONS", 1000
    )
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE", 9
    )
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY", 150
    )
    monkeypatch.setattr(
        wallet.settings, "WALLET_INTELLIGENCE_TIMEOUT_SECONDS", 10
    )
    monkeypatch.setattr(wallet.settings, "RPC_MIN_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(
        solana_rpc, "request_with_shared_limit",
        lambda call, *args, **kwargs: call(*args, **kwargs),
    )

    calls = []

    def fake_post(url, json, **kwargs):
        calls.append((url, json))
        return FakeResponse({
            "data": [],
            "scan": {
                "stoppedOn": "windowEnd",
                "scannedTransactions": 1000,
                "matchedTransactions": 0,
                "creditsCharged": 11,
            },
        })

    cycle = {"requests_used": 0, "credits_estimated": 0}
    result = wallet._parsed_scan_request(
        MINT, {"mints": [{"mint": MINT}]},
        now=now,
        budget_path=tmp_path / "budget.json",
        cycle=cycle,
        request_callable=fake_post,
    )
    assert result["scan"]["creditsCharged"] == 11
    assert cycle == {"requests_used": 1, "credits_estimated": 11}
    assert calls[0][0] == (
        "https://mainnet.helius-rpc.com/v1/parsed-events/scan?api-key=redacted"
    )
    assert calls[0][1]["budget"]["maxScannedTransactions"] == 1000
    assert "status" not in calls[0][1]

