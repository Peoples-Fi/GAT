import json

import pytest
from datetime import datetime, timedelta, timezone

from config import settings
from ops import wallet_intelligence_preflight as preflight


def configure_valid(monkeypatch, budget_path):
    monkeypatch.setattr(
        settings,
        "WALLET_INTELLIGENCE_RPC_URL",
        "https://mainnet.helius-rpc.com/?api-key=do-not-print-this",
    )
    monkeypatch.setattr(settings, "GAT_WALLET_INTELLIGENCE_ENABLED", False)
    monkeypatch.setattr(settings, "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED", False)
    monkeypatch.setattr(settings, "LIVE_TRADING_ENABLED", False)
    monkeypatch.setattr(settings, "PAPER_TRADING_ENABLED", True)
    monkeypatch.setattr(settings, "WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY", 150)
    monkeypatch.setattr(settings, "WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE", 9)
    monkeypatch.setattr(settings, "WALLET_INTELLIGENCE_MAX_TRANSACTIONS", 100)
    monkeypatch.setattr(settings, "WALLET_INTELLIGENCE_MAX_EARLY_WALLETS", 5)
    monkeypatch.setattr(
        settings, "WALLET_INTELLIGENCE_PARSED_SCAN_MAX_TRANSACTIONS", 1000
    )
    monkeypatch.setattr(
        settings, "GAT_WALLET_INTELLIGENCE_INTERVAL_SECONDS", 86400.0
    )
    monkeypatch.setattr(
        settings, "WALLET_INTELLIGENCE_BUDGET_FILE", budget_path
    )


def test_preflight_is_read_only_sanitized_and_keeps_quota_unverified(
    monkeypatch, tmp_path
):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    serialized = json.dumps(report)
    assert report["configuration_ok"] is True
    assert report["activation_allowed"] is False
    assert report["activation_blocker"] == "HELIUS_QUOTA_NOT_CONFIRMED"
    assert report["helius_quota_manually_confirmed"] is False
    assert report["provider_url_valid"] is True
    assert report["api_key_present_in_query"] is True
    assert report["provider_host"] == "mainnet.helius-rpc.com"
    assert "do-not-print-this" not in serialized
    assert report["network_requests_made"] == 0
    assert report["credentials_printed"] is False
    assert report["helius_account_quota"].startswith("NOT_CONFIRMED")
    assert report["budget"]["status"] == "MISSING_INITIAL_STATE"
    assert budget_path.exists() is False


def test_preflight_allows_activation_only_after_manual_quota_confirmation(
    monkeypatch, tmp_path
):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    monkeypatch.setattr(settings, "GAT_WALLET_INTELLIGENCE_ENABLED", True)
    monkeypatch.setattr(settings, "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED", True)

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["configuration_ok"] is True
    assert report["activation_allowed"] is True
    assert report["activation_blocker"] is None
    assert report["helius_quota_manually_confirmed"] is True
    assert report["helius_account_quota"] == "MANUALLY_CONFIRMED_BY_OPERATOR"
    assert report["network_requests_made"] == 0
    assert budget_path.exists() is False


def test_preflight_cli_exit_code_requires_activation_readiness(
    monkeypatch, tmp_path
):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    assert preflight.main() == 2


def test_preflight_blocks_when_daily_internal_budget_cannot_cover_full_cycle(
    monkeypatch, tmp_path
):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    budget_path.write_text(json.dumps({
        "schema_version": 1,
        "utc_date": "2026-12-11",
        "credits_used": 60,
        "requests_used": 5,
    }), encoding="utf-8")

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["budget"]["credits_remaining"] == 90
    assert report["configuration_ok"] is False


def test_preflight_resets_only_stale_budget_in_its_read_only_report(
    monkeypatch, tmp_path
):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    original = {
        "schema_version": 1,
        "utc_date": "2026-12-10",
        "credits_used": 150,
        "requests_used": 9,
    }
    budget_path.write_text(json.dumps(original), encoding="utf-8")

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 0, 1, tzinfo=timezone.utc)
    )

    assert report["budget"]["status"] == "STALE_PREVIOUS_UTC_DAY"
    assert report["budget"]["credits_remaining"] == 150
    assert json.loads(budget_path.read_text(encoding="utf-8")) == original


def test_preflight_blocks_corrupted_budget_without_overwriting_it(
    monkeypatch, tmp_path
):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    budget_path.write_text("{broken", encoding="utf-8")

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["budget"]["status"] == "INVALID"
    assert report["configuration_ok"] is False
    assert budget_path.read_text(encoding="utf-8") == "{broken"


def test_preflight_rejects_missing_provider_key(monkeypatch, tmp_path):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    monkeypatch.setattr(
        settings, "WALLET_INTELLIGENCE_RPC_URL",
        "https://mainnet.helius-rpc.com/",
    )

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["provider_url_valid"] is True
    assert report["api_key_present_in_query"] is False
    assert report["configuration_ok"] is False


def test_preflight_rejects_non_helius_url(monkeypatch, tmp_path):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    monkeypatch.setattr(
        settings, "WALLET_INTELLIGENCE_RPC_URL",
        "https://example.com/?api-key=secret",
    )

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["provider_url_valid"] is False
    assert report["configuration_ok"] is False


def test_preflight_keeps_live_trading_disabled(monkeypatch, tmp_path):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    monkeypatch.setattr(settings, "LIVE_TRADING_ENABLED", True)

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["live_trading_enabled"] is True
    assert report["configuration_ok"] is False


def test_preflight_rejects_interval_shorter_than_one_day(monkeypatch, tmp_path):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    monkeypatch.setattr(
        settings, "GAT_WALLET_INTELLIGENCE_INTERVAL_SECONDS", 3600.0
    )

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["configuration_ok"] is False


@pytest.mark.parametrize(
    "stored_schema,stored_date",
    [
        (True, "2026-12-11"),
        (1, "20261211"),
        (1, "not-a-date"),
    ],
)
def test_preflight_rejects_noncanonical_budget_schema_and_date(
    monkeypatch, tmp_path, stored_schema, stored_date
):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    budget_path.write_text(json.dumps({
        "schema_version": stored_schema,
        "utc_date": stored_date,
        "credits_used": 0,
        "requests_used": 0,
    }), encoding="utf-8")

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["budget"]["status"] == "INVALID"
    assert report["configuration_ok"] is False


def test_preflight_rejects_future_utc_budget_date(monkeypatch, tmp_path):
    budget_path = tmp_path / "wallet_intelligence_budget.json"
    configure_valid(monkeypatch, budget_path)
    budget_path.write_text(json.dumps({
        "schema_version": 1,
        "utc_date": "2026-12-12",
        "credits_used": 0,
        "requests_used": 0,
    }), encoding="utf-8")

    report = preflight.build_preflight_report(
        datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    )

    assert report["budget"]["status"] == "INVALID"
    assert report["configuration_ok"] is False
