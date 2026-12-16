def main():

    print("=" * 60)
    print("GAT | FILTER MODULE")
    print("Mode: SECURITY ANALYSIS ONLY")
    print("Trading execution: DISABLED")
    print("=" * 60)

    # Clear previous cycle security results
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_FILE.open("w", encoding="utf-8") as file:
        json.dump([], file)

    # Load one validated policy snapshot per FILTER cycle. Invalid policy state
    # blocks the cycle; FILTER never falls back to weaker static thresholds.
    try:
        from agents import adaptive_policy

        policy_document = adaptive_policy.load_policy(
            settings.ADAPTIVE_POLICY_FILE
        )
        active_policy = policy_document["active_policy"]
        active_policy_version = policy_document["active_version"]
        filter_policy_snapshot = {
            key: active_policy[key]
            for key in (
                "max_top_holder_pct",
                "max_top10_holders_pct",
                "critical_top10_pct",
                "min_lp_locked_pct",
                "min_meaningful_pool_usd",
            )
        }
        global MAX_TOP_HOLDER_PCT
        global MAX_TOP10_HOLDERS_PCT
        global CRITICAL_TOP10_PCT
        global MIN_LP_LOCKED_PCT
        global MIN_MEANINGFUL_POOL_USD

        MAX_TOP_HOLDER_PCT = active_policy["max_top_holder_pct"]
        MAX_TOP10_HOLDERS_PCT = active_policy["max_top10_holders_pct"]
        CRITICAL_TOP10_PCT = active_policy["critical_top10_pct"]
        MIN_LP_LOCKED_PCT = active_policy["min_lp_locked_pct"]
        MIN_MEANINGFUL_POOL_USD = active_policy["min_meaningful_pool_usd"]
        print(
            "[FILTER POLICY] "
            f"version={active_policy_version}; "
            f"top1={MAX_TOP_HOLDER_PCT:g}%; "
            f"top10={MAX_TOP10_HOLDERS_PCT:g}%; "
            f"critical={CRITICAL_TOP10_PCT:g}%; "
            f"lp_locked={MIN_LP_LOCKED_PCT:g}%; "
            f"pool_usd={MIN_MEANINGFUL_POOL_USD:g}"
        )
    except Exception as exc:
        print(
            "[FILTER POLICY ERROR] Active policy unavailable; "
            f"cycle blocked ({type(exc).__name__})."
        )
        return

    if not INPUT_FILE.exists():

        print("\nCandidates file not found.")
        print("Run SCOUT first: python agents/scout.py")
        return

    try:

        with INPUT_FILE.open("r", encoding="utf-8") as file:
            candidates = json.load(file)

    except (OSError, json.JSONDecodeError) as exc:

        print(
            f"[FILTER ERROR] Cannot read candidates: {exc}"
        )

        return

    if not isinstance(candidates, list):

        print(
            "[FILTER ERROR] Candidates file must contain a JSON list"
        )

        return

    if not candidates:

        print("\nNo qualified candidates to analyze.")
        return


    global _rpc_http_requests
    global _rpc_budget_exhausted
    global _last_rpc_request_time

    _rpc_http_requests = 0
    _rpc_budget_exhausted = False
    _last_rpc_request_time = 0.0

    results = []

    for index, candidate in enumerate(candidates, start=1):

        print(
            f"\n[FILTER] Candidate {index}/{len(candidates)}"
        )

        try:

            if not isinstance(candidate, dict):
                raise ValueError("Invalid candidate format")

            if not candidate.get("mint"):
                raise ValueError("Candidate mint is missing")

            result = analyze_token(candidate)

        except Exception as exc:

            print(
                f"[FILTER ERROR] Candidate failed: {exc}"
            )

            result = {
                "mint": (
                    candidate.get("mint")
                    if isinstance(candidate, dict)
                    else None
                ),
                "symbol": (
                    candidate.get("symbol", "UNKNOWN")
                    if isinstance(candidate, dict)
                    else "UNKNOWN"
                ),
                "status": "REVIEW",
                "error": str(exc),
                "reasons": [
                    "Unexpected analysis error",
                    str(exc),
                ],
                "security_assessment": classify_security_findings(
                    [],
                    ["Unexpected analysis error"],
                ),
                "checks": {
                    "locker_verified": False,
                    "lp_verification": {
                        "available": False,
                        "markets": [],
                        "warnings": [
                            "Unexpected analysis error"
                        ],
                    },
                },
            }

        result = _preserve_candidate_strategy_identity(
            result,
            candidate,
        )
        result["filter_policy_version"] = active_policy_version
        result["filter_policy_snapshot"] = dict(filter_policy_snapshot)
        results.append(result)

        print(f"Status: {result['status']}")

        for reason in result.get("reasons", []):
            print(f"  - {reason}")

        time.sleep(DELAY_SECONDS)

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with OUTPUT_FILE.open("w", encoding="utf-8") as file:

        json.dump(
            results,
            file,
            indent=2,
            ensure_ascii=False,
        )

    passed = sum(
        r["status"] == "PASSED"
        for r in results
    )

    review = sum(
        r["status"] == "REVIEW"
        for r in results
    )

    rejected = sum(
        r["status"] == "REJECTED"
        for r in results
    )

    print("\n" + "=" * 60)
    print("FILTER SUMMARY")
    print("=" * 60)

    print(f"Analyzed: {len(results)}")
    print(f"PASSED: {passed}")
    print(f"REVIEW: {review}")
    print(f"REJECTED: {rejected}")

    severity_counts = {}
    reason_code_counts = {}
    for item in results:
        assessment = item.get("security_assessment")
        if not isinstance(assessment, dict):
            continue
        severity = assessment.get("severity", "UNKNOWN")
        severity_counts[severity] = severity_counts.get(severity, 0) + 1
        for code in assessment.get("reason_codes", []):
            if isinstance(code, str) and code:
                reason_code_counts[code] = reason_code_counts.get(code, 0) + 1

    print(f"SEVERITY_COUNTS: {json.dumps(severity_counts, sort_keys=True)}")
    print(f"REASON_CODE_COUNTS: {json.dumps(reason_code_counts, sort_keys=True)}")
    print(
        f"RPC HTTP requests: "
        f"{_rpc_http_requests}/{RPC_MAX_HTTP_REQUESTS}"
    )
    print(
        f"RPC budget exhausted: "
        f"{_rpc_budget_exhausted}"
    )
    print(f"Results saved: {OUTPUT_FILE}")
    print("Trading execution: DISABLED")


if __name__ == "__main__":
    main()

