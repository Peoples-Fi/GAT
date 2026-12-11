import json

import agents.scout as scout


def _item(status, mint, strategy="EARLY-STAGE", score=72.0):
    return {
        "status": status,
        "score": score,
        "strategy_version": 1,
        "reasons": ["Near-threshold: liquidity"] if status == "WATCHLIST" else [],
        "metrics": {
            "address": mint,
            "symbol": "TEST",
            "name": "Test Token",
            "pair_address": "PairAddress",
            "liquidity": 12000,
            "market_cap": 100000,
            "volume_1h": 20000,
            "age_hours": 2.5,
            "price_usd": 0.001,
            "price_observed_at": "2026-12-11T12:00:00+00:00",
            "sources": ["LATEST PROFILES"],
        },
    }


def test_save_watchlist_persists_watch_candidates_separately(tmp_path, monkeypatch):
    output = tmp_path / "scout_watchlist.json"
    monkeypatch.setattr(scout, "SCOUT_WATCHLIST_FILE", output)

    count = scout.save_watchlist({
        "EARLY-STAGE": [_item("WATCHLIST", "WatchMint123")],
        "ESTABLISHED": [],
    })

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert count == 1
    assert saved[0]["mint"] == "WatchMint123"
    assert saved[0]["status"] == "WATCHLIST"
    assert saved[0]["strategies"] == ["EARLY-STAGE"]
    assert saved[0]["reasons"] == ["Near-threshold: liquidity"]


def test_qualified_mint_is_not_duplicated_in_watchlist(tmp_path, monkeypatch):
    output = tmp_path / "scout_watchlist.json"
    monkeypatch.setattr(scout, "SCOUT_WATCHLIST_FILE", output)

    results = {
        "EARLY-STAGE": [
            _item("QUALIFIED", "QualifiedMint123"),
            _item("WATCHLIST", "WatchMint123"),
        ],
        "ESTABLISHED": [
            _item("WATCHLIST", "QualifiedMint123", "ESTABLISHED"),
        ],
    }

    scout.save_watchlist(results)
    saved = json.loads(output.read_text(encoding="utf-8"))

    assert [item["mint"] for item in saved] == ["WatchMint123"]


def test_watchlist_is_deduplicated_across_strategies(tmp_path, monkeypatch):
    output = tmp_path / "scout_watchlist.json"
    monkeypatch.setattr(scout, "SCOUT_WATCHLIST_FILE", output)

    scout.save_watchlist({
        "EARLY-STAGE": [_item("WATCHLIST", "SharedMint123")],
        "ESTABLISHED": [
            _item("WATCHLIST", "SharedMint123", "ESTABLISHED", 68.0)
        ],
    })

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert len(saved) == 1
    assert saved[0]["strategies"] == ["EARLY-STAGE", "ESTABLISHED"]


def test_clean_empty_scan_clears_stale_watchlist(tmp_path, monkeypatch):
    output = tmp_path / "scout_watchlist.json"
    output.write_text('[{"mint":"OldMint123"}]', encoding="utf-8")
    monkeypatch.setattr(scout, "SCOUT_WATCHLIST_FILE", output)

    assert scout.save_watchlist({"EARLY-STAGE": []}) == 0
    assert json.loads(output.read_text(encoding="utf-8")) == []
