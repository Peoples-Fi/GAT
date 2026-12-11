import agents.scout as scout


def test_merge_grok_candidates_accepts_only_valid_solana_mints():
    valid_mint = "11111111111111111111111111111111"
    discovered = scout.DiscoveryResults()
    discovered.query_status["successful_sources"].append("LATEST PROFILES")

    merged, metadata = scout.merge_grok_candidates(
        discovered,
        {
            "status": "COMPLETED",
            "candidates": [
                {
                    "mint": valid_mint,
                    "summary": "Recent launch activity",
                    "confidence": "medium",
                    "sources": ["X Search"],
                    "evidence_urls": ["https://x.com/example/status/1"],
                },
                {
                    "mint": "not-a-solana-mint",
                    "summary": "Invalid",
                    "confidence": "high",
                    "evidence_urls": ["https://x.com/example/status/2"],
                },
            ],
        },
    )

    assert valid_mint in merged
    assert merged[valid_mint] == {"GROK_SCOUT"}
    assert metadata[valid_mint]["confidence"] == "medium"
    assert metadata[valid_mint]["evidence_urls"] == [
        "https://x.com/example/status/1"
    ]
    assert merged.query_status["successful_sources"] == ["LATEST PROFILES"]


def test_grok_merge_ignores_uncompleted_provider_results():
    discovered = scout.DiscoveryResults()
    merged, metadata = scout.merge_grok_candidates(
        discovered,
        {"status": "REQUEST_ERROR", "candidates": []},
    )

    assert merged == {}
    assert metadata == {}


def test_grok_discovery_helper_contains_provider_errors(monkeypatch):
    class BrokenGrokScout:
        def discover(self):
            raise RuntimeError("provider unavailable")

    from agents.llm import grok_scout

    monkeypatch.setattr(grok_scout, "GrokScout", BrokenGrokScout)
    result = scout.discover_grok_candidates()

    assert result == {
        "status": "ERROR",
        "candidates": [],
        "error_type": "RuntimeError",
    }
