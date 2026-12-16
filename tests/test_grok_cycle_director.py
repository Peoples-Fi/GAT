import json
import os
from datetime import datetime, timezone

import pytest

from agents.llm import grok_director
from agents.llm.xai_client import XAIRequestError


MINT_A = "So11111111111111111111111111111111111111112"
MINT_B = "11111111111111111111111111111111"


def portfolio(
    *,
    posture="BALANCED",
    risk_multiplier=1.0,
    max_positions=3,
    exposure_pct=20.0,
    daily_loss_pct=3.0,
):
    return {
        "capital_posture": posture,
        "risk_budget_multiplier": risk_multiplier,
        "max_open_positions": max_positions,
        "max_total_exposure_pct": exposure_pct,
        "max_daily_loss_pct": daily_loss_pct,
        "rationale": "Test capital policy.",
        "security_alerts": [],
    }


def decision(mint, **overrides):
    item = {
        "mint": mint,
        "decision": "APPROVE",
        "score": 85,
        "confidence": "high",
        "security_assessment": "CLEAR",
        "risk_multiplier": 0.8,
        "rationale": "Evidence supports further evaluation.",
        "narrative": "Narrative signal is consistent with supplied data.",
        "catalysts": [],
        "security_concerns": [],
        "required_checks": [],
        "risks": [],
        "evidence_urls": [],
    }
    item.update(overrides)
    return item


def make_response(mints, **portfolio_overrides):
    return {
        "portfolio_directive": portfolio(**portfolio_overrides),
        "candidates": [decision(mint) for mint in mints],
    }


class FakeClient:
    def __init__(self, response_factory=None, *, cost_ticks=10_000_000):
        self.response_factory = response_factory
        self.cost_ticks = cost_ticks
        self.calls = []

    def create_response(self, **kwargs):
        self.calls.append(kwargs)
        request = json.loads(kwargs["input"])
        mints = [item["mint"] for item in request["candidates"]]
        index = len(self.calls)
        payload = (
            self.response_factory(index, mints)
            if self.response_factory
            else make_response(mints)
        )
        return {
            "id": f"resp-{index}",
            "status": "completed",
            "text": json.dumps(payload),
            "function_calls": [],
            "usage": {
                "input_tokens": 20,
                "output_tokens": 10,
                "cost_in_usd_ticks": self.cost_ticks,
            },
            "raw": {"citations": [], "output": []},
        }



@pytest.mark.parametrize(
    ("message", "expected_code"),
    [
        ("Timeout de xAI. No se reintentó para evitar solicitudes duplicadas.",
         "XAI_TRANSPORT_TIMEOUT"),
        ("Error de transporte xAI: ConnectionError",
         "XAI_TRANSPORT_ERROR"),
    ],
)
def test_transport_errors_are_recorded_with_safe_diagnostics(
    tmp_path, monkeypatch, message, expected_code
):
    monkeypatch.setattr(grok_director.settings, "XAI_API_KEY", "test-secret-key")
    monkeypatch.setattr(grok_director.settings, "GAT_LLM_TIMEOUT_SECONDS", 30.0)
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_TIMEOUT_SECONDS", 900.0
    )
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_SEARCH_ENABLED", True
    )

    class FailingClient:
        def create_response(self, **kwargs):
            raise XAIRequestError(
                message + " authorization: Bearer test-secret-key"
            )

    director = grok_director.GrokCycleDirector(
        client=FailingClient(),
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
        batch_size=4,
        max_requests_per_day=10,
    )
    result = director.analyze(
        "transport-diagnostic-cycle",
        [{"mint": MINT_A}],
        now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "REQUEST_ERROR"
    assert result["error_type"] == "XAIRequestError"
    assert result["error_code"] == expected_code
    assert "test-secret-key" not in result["error_detail"]
    assert "[REDACTED]" in result["error_detail"]
    assert result["failed_batch_index"] == 1
    assert result["requests_made"] == 1
    assert result["request_diagnostics"] == {
        "timeout_seconds": 900.0,
        "streaming": True,
        "reasoning_effort": "low",
        "search_enabled": True,
        "max_output_tokens": 1200,
        "max_input_chars": 20000,
        "daily_budget_usd": 0.5,
        "request_reserve_usd": 0.05,
        "max_requests_per_utc_day": 10,
        "batch_size": 4,
        "batch_count": 1,
    }
    assert result["candidates"] == []
    assert not (tmp_path / "history.jsonl").exists()

def test_build_cycle_candidates_merges_scout_filter_analyst_and_history(tmp_path):
    events = [
        {
            "event_type": "SCOUT_STRATEGY_EVALUATION",
            "mint": MINT_A,
            "symbol": "SOLX",
            "name": "Sol X",
            "observed_at": "2026-12-14T12:00:00+00:00",
            "strategy": "EARLY-STAGE",
            "status": "QUALIFIED",
            "score": 90,
            "price_usd": 0.01,
            "liquidity_usd": 25000,
            "volume_1h_usd": 50000,
            "market_cap_usd": 100000,
            "discovery_sources": ["DEXSCREENER"],
        },
        {
            "event_type": "SCOUT_STRATEGY_EVALUATION",
            "mint": MINT_A,
            "observed_at": "2026-12-14T12:00:00+00:00",
            "strategy": "ESTABLISHED",
            "status": "WATCHLIST",
            "score": 65,
            "price_usd": 0.01,
            "liquidity_usd": 25000,
            "volume_1h_usd": 50000,
            "market_cap_usd": 100000,
            "discovery_sources": ["X"],
        },
        {
            "event_type": "SCOUT_PAIR_NOT_FOUND",
            "mint": MINT_B,
            "observed_at": "2026-12-14T12:00:00+00:00",
            "reason": "No matching pair",
        },
    ]
    analyst_results = [{
        "mint": MINT_A,
        "opportunity_score": 82.0,
        "opportunity_class": "STRONG",
        "filter_status": "PASSED",
        "security_approved": True,
        "security_assessment": {
            "severity": "CLEAR",
            "verification_complete": True,
        },
        "analysis_reasons": [],
        "filter_reasons": [],
        "grok_discovery": {"summary": "Original discovery note"},
    }]
    history_path = tmp_path / "history.jsonl"
    history_path.write_text(
        json.dumps({
            "mint": MINT_A,
            "cycle_id": "previous-cycle",
            "assessed_at": "2026-12-13T12:00:00+00:00",
            "decision": "WATCH",
            "score": 60,
            "rationale": "Previous caution.",
        }) + "\n",
        encoding="utf-8",
    )

    candidates = grok_director.build_cycle_candidates(
        events,
        analyst_results,
        history_path,
    )
    by_mint = {item["mint"]: item for item in candidates}

    assert set(by_mint) == {MINT_A, MINT_B}
    assert len(by_mint[MINT_A]["scout_evaluations"]) == 2
    assert by_mint[MINT_A]["analyst_evidence"]["filter_status"] == "PASSED"
    assert by_mint[MINT_A]["prior_grok_decisions"][0]["decision"] == "WATCH"
    assert by_mint[MINT_B]["scout_evaluations"][0]["status"] == "NOT_EVALUABLE"


def test_director_analyzes_every_candidate_and_uses_conservative_portfolio_merge(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        grok_director.settings,
        "GAT_GROK_DIRECTOR_SEARCH_ENABLED",
        True,
    )

    def response_factory(index, mints):
        if index == 1:
            return make_response(
                mints,
                posture="BALANCED",
                risk_multiplier=0.9,
                max_positions=3,
                exposure_pct=20.0,
                daily_loss_pct=3.0,
            )
        return make_response(
            mints,
            posture="DEFENSIVE",
            risk_multiplier=0.4,
            max_positions=1,
            exposure_pct=8.0,
            daily_loss_pct=1.0,
        )

    client = FakeClient(response_factory)
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
        batch_size=1,
        max_requests_per_day=10,
    )

    result = director.analyze(
        "cycle-001",
        [{"mint": MINT_A}, {"mint": MINT_B}],
        now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "COMPLETED"
    assert result["candidate_count"] == 2
    assert {item["mint"] for item in result["candidates"]} == {MINT_A, MINT_B}
    assert result["portfolio_directive"]["capital_posture"] == "DEFENSIVE"
    assert result["portfolio_directive"]["risk_budget_multiplier"] == 0.4
    assert result["portfolio_directive"]["max_open_positions"] == 1
    assert result["portfolio_directive"]["max_total_exposure_pct"] == 8.0
    assert result["portfolio_directive"]["max_daily_loss_pct"] == 1.0

    assert len(client.calls) == 2
    assert client.calls[0]["tools"][0]["type"] == "x_search"
    assert client.calls[0]["tools"][1]["type"] == "web_search"
    assert client.calls[0]["max_turns"] == 1
    assert client.calls[0]["parallel_tool_calls"] is False
    assert client.calls[0]["stream"] is True
    assert client.calls[0]["reasoning_effort"] == "low"
    assert client.calls[1]["tools"][0]["type"] == "x_search"
    assert client.calls[1]["tools"][1]["type"] == "web_search"
    assert client.calls[1]["max_turns"] == 1
    assert client.calls[1]["parallel_tool_calls"] is False
    assert client.calls[1]["stream"] is True
    assert client.calls[1]["reasoning_effort"] == "low"

    usage = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    assert usage["days"]["2026-12-14"]["requests"] == 2
    assert result["usage"] == {
        "input_tokens": 40,
        "output_tokens": 20,
        "cost_in_usd_ticks": 20_000_000,
    }
    assert result["usage_cost_usd"] == 0.002
    daily = usage["days"]["2026-12-14"]
    assert daily["total_cost_in_usd_ticks"] == 20_000_000
    assert daily["reserved_cost_in_usd_ticks"] == 0
    assert len((tmp_path / "history.jsonl").read_text(encoding="utf-8").splitlines()) == 2
    assert (os.stat(tmp_path / "history.jsonl").st_mode & 0o777) == 0o600



def test_grok_director_uses_dedicated_timeout_without_changing_global_llm_timeout(
    monkeypatch,
):
    monkeypatch.setattr(grok_director.settings, "GAT_LLM_TIMEOUT_SECONDS", 30.0)
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_TIMEOUT_SECONDS", 900.0
    )
    monkeypatch.setattr(grok_director.settings, "XAI_API_KEY", "unit-test-key")
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_SEARCH_ENABLED", True
    )

    director = grok_director.GrokCycleDirector(enabled=True)
    client = director._get_client()

    assert client.timeout_seconds == 900.0
    assert client.tools_enabled is True
    assert grok_director.settings.GAT_LLM_TIMEOUT_SECONDS == 30.0

def test_daily_budget_exhaustion_discards_partial_cycle_decisions(tmp_path):
    client = FakeClient()
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
        batch_size=1,
        max_requests_per_day=1,
    )

    result = director.analyze(
        "cycle-budget",
        [{"mint": MINT_A}, {"mint": MINT_B}],
        now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "DAILY_BUDGET_EXHAUSTED"
    assert result["candidates"] == []
    assert result["portfolio_directive"] is None
    assert result["requests_made"] == 1
    assert len(client.calls) == 1
    assert not (tmp_path / "history.jsonl").exists()


def test_empty_cycle_still_calls_grok_for_portfolio_direction(tmp_path):
    client = FakeClient()
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
    )

    result = director.analyze(
        "empty-cycle",
        [],
        now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "COMPLETED"
    assert result["candidate_count"] == 0
    assert result["candidates"] == []
    assert result["portfolio_directive"]["capital_posture"] == "CAPITAL_PRESERVATION"
    assert result["portfolio_directive"]["risk_budget_multiplier"] == 0
    assert result["requests_made"] == 0
    assert result["usage_cost_usd"] == 0
    assert result["cost_reporting_status"] == "NO_REQUESTS"
    assert client.calls == []


def test_missing_provider_cost_retains_reserve_and_blocks_later_calls(tmp_path):
    class UnpricedClient(FakeClient):
        def create_response(self, **kwargs):
            response = super().create_response(**kwargs)
            response["usage"].pop("cost_in_usd_ticks")
            return response

    client = UnpricedClient()
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
        max_requests_per_day=20,
    )
    now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
    first = director.analyze("unpriced-1", [{"mint": MINT_A}], now=now)
    second = director.analyze("unpriced-2", [{"mint": MINT_B}], now=now)

    assert first["status"] == "COST_UNAVAILABLE"
    assert first["cost_reporting_status"] == "UNAVAILABLE_RESERVE_RETAINED"
    assert second["status"] == "DAILY_BUDGET_EXHAUSTED"
    assert len(client.calls) == 1
    usage = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    daily = usage["days"]["2026-12-14"]
    assert daily["unpriced_requests"] == 1
    assert daily["reserved_cost_in_usd_ticks"] == 5_000_000_000


def test_provider_cost_over_daily_usd_budget_discards_cycle_decisions(tmp_path):
    client = FakeClient(cost_ticks=6_000_000_000)
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
        daily_budget_usd=0.50,
        request_reserve_usd=0.05,
    )
    result = director.analyze(
        "over-budget-cycle",
        [{"mint": MINT_A}],
        now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "DAILY_BUDGET_OVERRUN"
    assert result["usage_cost_usd"] == 0.6
    assert result["candidates"] == []
    assert result["portfolio_directive"] is None
    usage = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    assert usage["days"]["2026-12-14"]["budget_overrun"] is True
    assert not (tmp_path / "history.jsonl").exists()


def test_default_grok_request_uses_low_reasoning_and_no_search(tmp_path, monkeypatch):
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_SEARCH_ENABLED", False
    )
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_REASONING_EFFORT", "low"
    )
    client = FakeClient()
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
    )
    result = director.analyze(
        "low-cost-cycle",
        [{"mint": MINT_A}],
        now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "COMPLETED"
    assert client.calls[0]["tools"] is None
    assert client.calls[0]["reasoning_effort"] == "low"
    assert client.calls[0]["max_output_tokens"] == (
        grok_director.settings.GAT_GROK_DIRECTOR_MAX_OUTPUT_TOKENS
    )


def test_daily_usage_ledger_retains_complete_calendar_month(tmp_path):
    director = grok_director.GrokCycleDirector(
        client=FakeClient(),
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
        max_requests_per_day=20,
    )
    start = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    for day_index in range(31):
        current = start + __import__("datetime").timedelta(days=day_index)
        day = current.date().isoformat()
        assert director._reserve_request(
            day, f"cycle-{day_index}", current.isoformat()
        ) is True
        director._record_outcome(
            day,
            "COMPLETED",
            usage={"input_tokens": 0, "output_tokens": 0},
            response_id=f"response-{day_index}",
            cost_ticks=0,
        )

    usage = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    assert len(usage["days"]) == 31
    assert "2026-12-01" in usage["days"]
    assert "2026-12-31" in usage["days"]


def test_director_rejects_grok_approval_with_critical_security_assessment():
    payload = make_response([MINT_A])
    payload["candidates"][0]["security_assessment"] = "CRITICAL"

    with pytest.raises(
        grok_director.GrokDirectorError,
        match="seguridad crítica",
    ):
        grok_director.GrokCycleDirector._validate_batch_response(
            json.dumps(payload),
            [MINT_A],
            raw={"citations": [], "output": []},
        )


def test_director_rejects_missing_mint_from_batch_response():
    payload = json.dumps(make_response([]))
    with pytest.raises(
        grok_director.GrokDirectorError,
        match="omitió o alteró",
    ):
        grok_director.GrokCycleDirector._validate_batch_response(
            payload,
            [MINT_A],
        )


def test_director_run_uses_only_scout_events_after_cycle_offset(tmp_path):
    events_path = tmp_path / "scout_evaluations.jsonl"
    old_event = {
        "event_type": "SCOUT_STRATEGY_EVALUATION",
        "mint": MINT_A,
        "observed_at": "2026-12-13T12:00:00+00:00",
        "strategy": "EARLY-STAGE",
        "status": "QUALIFIED",
        "score": 80,
    }
    new_event = {
        "event_type": "SCOUT_STRATEGY_EVALUATION",
        "mint": MINT_B,
        "observed_at": "2026-12-14T12:00:00+00:00",
        "strategy": "EARLY-STAGE",
        "status": "QUALIFIED",
        "score": 85,
    }
    events_path.write_text(json.dumps(old_event) + "\n", encoding="utf-8")
    offset = events_path.stat().st_size
    with events_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(new_event) + "\n")

    analyst_path = tmp_path / "analyst.json"
    analyst_path.write_text("[]", encoding="utf-8")
    client = FakeClient()
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
    )

    result = director.run(
        "cycle-offset",
        offset,
        scout_events_path=events_path,
        analyst_results_path=analyst_path,
        now=datetime(2026, 12, 14, 12, tzinfo=timezone.utc),
    )

    assert result["status"] == "COMPLETED"
    assert result["candidate_count"] == 0
    assert result["candidates"] == []
    assert result["prefilter"]["input_candidates"] == 1
    assert result["prefilter"]["eligible_candidates"] == 0
    assert result["prefilter"]["rejected_candidates"] == 1
    assert client.calls == []



def test_run_uses_configured_default_scout_evaluations_path(tmp_path, monkeypatch):
    events_path = tmp_path / "scout_evaluations.jsonl"
    events_path.write_text("", encoding="utf-8")
    analyst_path = tmp_path / "analyst_results.json"
    analyst_path.write_text("[]", encoding="utf-8")

    monkeypatch.setattr(grok_director.settings, "SCOUT_EVALUATIONS_FILE", events_path)
    monkeypatch.setattr(grok_director.settings, "ANALYST_OUTPUT", analyst_path)
    monkeypatch.setattr(grok_director, "build_portfolio_context", lambda: {})

    client = FakeClient()
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
    )

    result = director.run("default-path-cycle", 0, now=datetime(
        2026, 12, 14, 12, tzinfo=timezone.utc
    ))

    assert result["status"] == "COMPLETED"
    assert result["candidate_count"] == 0
    assert result["prefilter"]["input_candidates"] == 0
    assert result["requests_made"] == 0
    assert client.calls == []



def test_run_sends_only_fresh_risk_prefilter_survivors_and_respects_cycle_cap(
    tmp_path, monkeypatch
):
    now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
    quote_at = (now - __import__("datetime").timedelta(seconds=30)).isoformat()
    events_path = tmp_path / "scout_evaluations.jsonl"
    events = []
    for mint, score in ((MINT_A, 84), (MINT_B, 91)):
        events.append({
            "event_type": "SCOUT_STRATEGY_EVALUATION",
            "mint": mint,
            "symbol": "TEST",
            "name": "Test token",
            "pair_address": f"PAIR_{mint}",
            "dex": "raydium",
            "observed_at": now.isoformat(),
            "price_observed_at": quote_at,
            "price_timestamp_quality": "PROVIDER",
            "market_observed_at": quote_at,
            "price_usd": 0.01,
            "liquidity_usd": 25000,
            "market_cap_usd": 100000,
            "volume_1h_usd": 50000,
            "price_change_1h_pct": 10,
            "age_hours": 1,
            "buys_1h": 30,
            "sells_1h": 10,
            "discovery_sources": ["LATEST PROFILES"],
            "strategy": "EARLY-STAGE",
            "status": "QUALIFIED",
            "score": score,
        })
    events_path.write_text(
        "".join(json.dumps(item) + "\n" for item in events),
        encoding="utf-8",
    )
    analyst_path = tmp_path / "analyst.json"
    analyst_path.write_text(json.dumps([
        {
            "mint": mint,
            "opportunity_score": score,
            "opportunity_class": "STRONG",
            "filter_status": "PASSED",
            "security_approved": True,
            "security_conditional": False,
            "security_assessment": {
                "severity": "CLEAR",
                "verification_complete": True,
                "critical_findings": [],
            },
            "analysis_reasons": [],
            "filter_reasons": [],
        }
        for mint, score in ((MINT_A, 84), (MINT_B, 91))
    ]), encoding="utf-8")

    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_SEARCH_ENABLED", False
    )
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_DIRECTOR_MAX_CANDIDATES_PER_CYCLE", 1
    )
    monkeypatch.setattr(
        grok_director.settings, "GAT_GROK_PREFILTER_MAX_PRICE_AGE_SECONDS", 180.0
    )
    client = FakeClient()
    director = grok_director.GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "result.json",
    )

    result = director.run(
        "cycle-prefilter-cap",
        0,
        scout_events_path=events_path,
        analyst_results_path=analyst_path,
        now=now,
    )

    assert result["status"] == "COMPLETED"
    assert result["prefilter"]["input_candidates"] == 2
    assert result["prefilter"]["eligible_candidates"] == 2
    assert result["prefilter"]["selected_for_grok"] == 1
    assert result["prefilter"]["truncated_mints"] == [MINT_A]
    assert result["candidate_count"] == 1
    assert [item["mint"] for item in result["candidates"]] == [MINT_B]
    request = json.loads(client.calls[0]["input"])
    assert [item["mint"] for item in request["candidates"]] == [MINT_B]
    assert client.calls[0]["tools"] is None
