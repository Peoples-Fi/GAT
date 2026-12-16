def analyze_creator_history(creator, creator_tokens):

    result = {
        "available": False,
        "status": "UNAVAILABLE",
        "creator": creator,

        "history_completeness": "UNKNOWN",

        "tokens_received": 0,
        "tokens_analyzed": 0,

        "invalid_records": 0,
        "duplicate_records": 0,

        "tokens_with_market_cap": 0,
        "tokens_without_market_cap": 0,

        "tokens_with_creation_date": 0,
        "tokens_without_creation_date": 0,

        "earliest_creation": None,
        "latest_creation": None,

        "market_cap_min": None,
        "market_cap_max": None,
        "market_cap_median": None,

        "launches_last_24h": None,
        "launches_last_7d": None,
        "launches_last_30d": None,

        "average_launch_interval_hours": None,
        "median_launch_interval_hours": None,

        "tokens": [],
        "warnings": [],
    }

    # --------------------------------------------------------
    # 1. VALIDATE CREATOR
    # --------------------------------------------------------

    creator_valid = (
        isinstance(creator, str)
        and bool(creator.strip())
    )

    if not creator_valid:

        result["warnings"].append(
            "Creator address unavailable or invalid"
        )

    # --------------------------------------------------------
    # 2. VALIDATE HISTORY
    # --------------------------------------------------------

    if creator_tokens is None:

        result["warnings"].append(
            "Creator token history unavailable"
        )

        return result

    if not isinstance(creator_tokens, list):

        result["status"] = "INVALID"

        result["warnings"].append(
            "Creator token history has an invalid format"
        )

        return result

    result["available"] = True
    result["tokens_received"] = len(creator_tokens)

    if not creator_tokens:

        result["status"] = (
            "EMPTY" if creator_valid else "INCOMPLETE"
        )

        result["warnings"].append(
            "No creator token history records returned"
        )

        return result

    # --------------------------------------------------------
    # 3. INITIALIZE
    # --------------------------------------------------------

    seen_mints = set()

    creation_dates = []
    market_caps = []

    # One consistent UTC reference for all time windows.

    reference_time = datetime.now(timezone.utc)

    # --------------------------------------------------------
    # 4. ANALYZE RECORDS
    # --------------------------------------------------------

    for item in creator_tokens:

        if not isinstance(item, dict):

            result["invalid_records"] += 1
            continue

        mint = item.get("mint")

        if not isinstance(mint, str) or not mint.strip():

            result["invalid_records"] += 1
            continue

        mint = mint.strip()

        if mint in seen_mints:

            result["duplicate_records"] += 1
            continue

        seen_mints.add(mint)

        token_record = {
            "mint": mint,
            "market_cap": None,
            "created_at": None,
        }

        record_invalid = False

        # ----------------------------------------------------
        # MARKET CAP
        # ----------------------------------------------------

        market_cap = item.get("marketCap")

        if market_cap is None:

            result["tokens_without_market_cap"] += 1

        else:

            try:

                if isinstance(market_cap, bool):
                    raise ValueError("Boolean market cap")

                market_cap = float(market_cap)

                if (
                    not math.isfinite(market_cap)
                    or market_cap < 0
                ):
                    raise ValueError("Invalid market cap")

                token_record["market_cap"] = market_cap

                market_caps.append(market_cap)

                result["tokens_with_market_cap"] += 1

            except (TypeError, ValueError, OverflowError):

                result["tokens_without_market_cap"] += 1
                record_invalid = True

        # ----------------------------------------------------
        # CREATION DATE
        # ----------------------------------------------------

        created_at = item.get("createdAt")

        if not isinstance(created_at, str) or not created_at.strip():

            result["tokens_without_creation_date"] += 1

        else:

            try:

                normalized_date = created_at.strip()

                if normalized_date.endswith("Z"):

                    normalized_date = (
                        normalized_date[:-1] + "+00:00"
                    )

                parsed_date = datetime.fromisoformat(
                    normalized_date
                )

                if parsed_date.tzinfo is None:

                    parsed_date = parsed_date.replace(
                        tzinfo=timezone.utc
                    )

                parsed_date = parsed_date.astimezone(
                    timezone.utc
                )

                # Reject future creation dates.

                if parsed_date > reference_time:

                    raise ValueError(
                        "Creation date is in the future"
                    )

                token_record["created_at"] = (
                    parsed_date.isoformat()
                )

                creation_dates.append(parsed_date)

                result["tokens_with_creation_date"] += 1

            except (TypeError, ValueError, OverflowError):

                result["tokens_without_creation_date"] += 1
                record_invalid = True

        if record_invalid:

            result["invalid_records"] += 1

        result["tokens"].append(token_record)

    # --------------------------------------------------------
    # 5. TOTALS
    # --------------------------------------------------------

    result["tokens_analyzed"] = len(result["tokens"])

    # --------------------------------------------------------
    # 6. CREATION DATE STATISTICS
    # --------------------------------------------------------

    if creation_dates:

        creation_dates.sort()

        result["earliest_creation"] = (
            creation_dates[0].isoformat()
        )

        result["latest_creation"] = (
            creation_dates[-1].isoformat()
        )

        # Count launches relative to current UTC time.

        result["launches_last_24h"] = sum(
            0 <= (reference_time - date).total_seconds() <= 86400
            for date in creation_dates
        )

        result["launches_last_7d"] = sum(
            0 <= (reference_time - date).total_seconds() <= 604800
            for date in creation_dates
        )

        result["launches_last_30d"] = sum(
            0 <= (reference_time - date).total_seconds() <= 2592000
            for date in creation_dates
        )

        # ----------------------------------------------------
        # LAUNCH INTERVALS
        # ----------------------------------------------------

        intervals = []

        for index in range(1, len(creation_dates)):

            interval_seconds = (
                creation_dates[index]
                - creation_dates[index - 1]
            ).total_seconds()

            # Ignore simultaneous timestamps.

            if interval_seconds > 0:

                intervals.append(
                    interval_seconds / 3600
                )

        if intervals:

            result["average_launch_interval_hours"] = (
                sum(intervals) / len(intervals)
            )

            result["median_launch_interval_hours"] = (
                float(statistics.median(intervals))
            )

    # --------------------------------------------------------
    # 7. MARKET CAP STATISTICS
    # --------------------------------------------------------

    if market_caps:

        market_caps.sort()

        result["market_cap_min"] = market_caps[0]
        result["market_cap_max"] = market_caps[-1]

        result["market_cap_median"] = (
            float(statistics.median(market_caps))
        )

    # --------------------------------------------------------
    # 8. DATA QUALITY
    # --------------------------------------------------------

    if result["invalid_records"] > 0:

        result["warnings"].append(
            "Creator history contains invalid records"
        )

    if result["duplicate_records"] > 0:

        result["warnings"].append(
            "Duplicate creator token records detected"
        )

    if result["tokens_without_market_cap"] > 0:

        result["warnings"].append(
            "Some creator token records have missing or invalid market caps"
        )

    if result["tokens_without_creation_date"] > 0:

        result["warnings"].append(
            "Some creator token records have missing or invalid creation dates"
        )

    result["warnings"].append(
        "Creator history completeness cannot be independently established"
    )

    # --------------------------------------------------------
    # 9. FINAL CLASSIFICATION
    # --------------------------------------------------------

    if result["tokens_analyzed"] == 0:

        result["status"] = "EMPTY"

        result["warnings"].append(
            "No valid creator token records could be analyzed"
        )

    elif (
        result["invalid_records"] > 0
        or result["duplicate_records"] > 0
        or result["tokens_without_market_cap"] > 0
        or result["tokens_without_creation_date"] > 0
        or not creator_valid
    ):

        result["status"] = "INCOMPLETE"

    else:

        result["status"] = "AVAILABLE"

    return result

def analyze_insider_graph(graph):

    result = {
        "available": False,
        "analysis_complete": False,
        "network_type": None,
        "nodes_analyzed": 0,
        "unique_participants": 0,
        "links_analyzed": 0,
        "invalid_nodes": 0,
        "duplicate_nodes": 0,
        "invalid_links": 0,
        "orphan_links": 0,
        "warnings": [],
        "reason": None,
    }

    if not isinstance(graph, dict):
        result["reason"] = "Invalid insider graph response"
        return result

    nodes = graph.get("nodes")
    links = graph.get("links")

    if not isinstance(nodes, list):
        result["reason"] = "Invalid insider graph nodes structure"
        return result

    if not isinstance(links, list):
        result["reason"] = "Invalid insider graph links structure"
        return result

    network_type = graph.get("network_type")

    if network_type not in ("trade", "transfer"):
        result["warnings"].append(
            "Unknown or missing insider network type"
        )
    else:
        result["network_type"] = network_type

    valid_node_ids = set()
    participants = set()

    for node in nodes:

        if not isinstance(node, dict):
            result["invalid_nodes"] += 1
            continue

        node_id = node.get("id")

        if not isinstance(node_id, (str, int)):
            result["invalid_nodes"] += 1
            continue

        node_id = str(node_id).strip()

        if not node_id:
            result["invalid_nodes"] += 1
            continue

        if node_id in valid_node_ids:
            result["duplicate_nodes"] += 1
            continue

        valid_node_ids.add(node_id)
        result["nodes_analyzed"] += 1

        participant = node.get("participant")

        if isinstance(participant, str) and participant.strip():
            participants.add(participant.strip())

    result["unique_participants"] = len(participants)

    for link in links:

        if not isinstance(link, dict):
            result["invalid_links"] += 1
            continue

        source = link.get("source")
        target = link.get("target")

        if source is None or target is None:
            result["invalid_links"] += 1
            continue

        source = str(source).strip()
        target = str(target).strip()

        if not source or not target:
            result["invalid_links"] += 1
            continue

        if (
            source not in valid_node_ids
            or target not in valid_node_ids
        ):
            result["orphan_links"] += 1
            continue

        result["links_analyzed"] += 1

    result["available"] = True

    if result["nodes_analyzed"] == 0:
        result["warnings"].append(
            "Insider graph contains no valid nodes"
        )

    if result["invalid_nodes"] > 0:
        result["warnings"].append(
            "Insider graph contains invalid nodes"
        )

    if result["duplicate_nodes"] > 0:
        result["warnings"].append(
            "Insider graph contains duplicate nodes"
        )

    if result["invalid_links"] > 0:
        result["warnings"].append(
            "Insider graph contains invalid links"
        )

    if result["orphan_links"] > 0:
        result["warnings"].append(
            "Insider graph contains links to unknown nodes"
        )

    result["analysis_complete"] = (
        result["invalid_nodes"] == 0
        and result["duplicate_nodes"] == 0
        and result["invalid_links"] == 0
        and result["orphan_links"] == 0
        and result["network_type"] is not None
        and result["nodes_analyzed"] > 0
    )

    return result

def analyze_top_authority_histories(rpc_holders):

    result = {
        "available": False,
        "authorities_analyzed": 0,
        "authorities": [],
        "analysis_complete": False,
        "warnings": [],
        "reason": None,
    }

    if not isinstance(rpc_holders, dict):
        result["reason"] = "Invalid RPC holder response"
        return result

    if not rpc_holders.get("available"):
        result["reason"] = "RPC holder data unavailable"
        return result

    if not rpc_holders.get("authority_analysis_available"):
        result["reason"] = (
            rpc_holders.get("authority_analysis_reason")
            or "Authority analysis unavailable"
        )
        return result

    authority_records = rpc_holders.get("authorities")

    if not isinstance(authority_records, list):
        result["reason"] = "Invalid authority records structure"
        return result

    seen_addresses = set()
    selected_authorities = []

    for record in authority_records:

        if not isinstance(record, dict):
            continue

        address = record.get("authority")

        if not isinstance(address, str) or not address.strip():
            continue

        address = address.strip()

        if address in seen_addresses:
            continue

        seen_addresses.add(address)

        selected_authorities.append(record)

        if len(selected_authorities) >= MAX_AUTHORITIES_TO_ANALYZE:
            break

    if not selected_authorities:
        result["reason"] = "No valid authority addresses found"
        return result

    result["available"] = True

    all_analyses_complete = True

    for record in selected_authorities:

        address = record["authority"].strip()

        try:

            history = analyze_wallet_transaction_history(
                address,
                max_transactions=MAX_TRANSACTIONS_PER_AUTHORITY,
            )

        except Exception as exc:

            history = {
                "available": False,
                "address": address,
                "transactions_requested": (
                    MAX_TRANSACTIONS_PER_AUTHORITY
                ),
                "transactions_analyzed": 0,
                "transfers": [],
                "transfer_count": 0,
                "history_complete": False,
                "analysis_complete": False,
                "error": str(exc),
            }

        if not isinstance(history, dict):
            history = {
                "available": False,
                "address": address,
                "transactions_analyzed": 0,
                "transfers": [],
                "transfer_count": 0,
                "history_complete": False,
                "analysis_complete": False,
                "error": "Invalid authority history response",
            }

        authority_result = {
            "authority": address,
            "balance_pct": record.get("balance_pct"),
            "token_accounts": record.get("token_accounts"),
            "token_programs": record.get("token_programs", []),
            "history": history,
        }

        result["authorities"].append(authority_result)
        result["authorities_analyzed"] += 1

        if (
            history.get("available") is not True
            or history.get("analysis_complete") is not True
        ):

            all_analyses_complete = False

            result["warnings"].append(
                "Authority transaction history unavailable "
                "or incomplete: "
                f"{address}"
            )

    result["analysis_complete"] = (
        all_analyses_complete
        and result["authorities_analyzed"] > 0
    )

    return result


_FILTER_WARNING_RULES = (
    ("RugCheck moderate risk score:", "RUGCHECK_MODERATE_RISK", "ELEVATED"),
    ("Top holder concentration:", "TOP_HOLDER_CONCENTRATION", "ELEVATED"),
    ("Top 10 holders concentration:", "TOP10_HOLDER_CONCENTRATION", "ELEVATED"),
    ("Insider networks detected:", "INSIDER_NETWORKS_DETECTED", "ELEVATED"),
    ("Token metadata is mutable", "TOKEN_METADATA_MUTABLE", "ELEVATED"),
    ("Independent RPC top account concentration:", "RPC_TOP_ACCOUNT_CONCENTRATION", "ELEVATED"),
    ("RugCheck warnings:", "RUGCHECK_WARNING_FLAGS", "ELEVATED"),
    ("Transfer fee configuration detected;", "TOKEN_TRANSFER_FEE_CONFIG", "ELEVATED"),
    ("Default account state configuration detected;", "TOKEN_DEFAULT_ACCOUNT_STATE", "ELEVATED"),
    ("Transfer hook detected;", "TOKEN_TRANSFER_HOOK", "ELEVATED"),
    ("Pausable token configuration detected;", "TOKEN_PAUSABLE_CONFIG", "ELEVATED"),
    ("Confidential transfer fee configuration detected", "TOKEN_CONFIDENTIAL_FEE_CONFIG", "ELEVATED"),
    ("Interest-bearing configuration detected;", "TOKEN_INTEREST_BEARING_CONFIG", "ELEVATED"),
    ("Scaled UI amount configuration detected;", "TOKEN_SCALED_UI_AMOUNT", "ELEVATED"),
    ("High token concentration under one authority:", "HIGH_AUTHORITY_CONCENTRATION", "ELEVATED"),
    ("High concentration among authorities", "HIGH_TOP20_AUTHORITY_CONCENTRATION", "ELEVATED"),
    ("Low LP locked percentage in meaningful markets:", "LOW_LP_LOCK_PERCENTAGE", "ELEVATED"),
    ("Locker records found, but lock validity", "LOCKER_RECORDS_UNVERIFIED", "ELEVATED"),
    ("LP lock reported by market data,", "LP_LOCK_NOT_INDEPENDENTLY_VERIFIED", "ELEVATED"),
    ("Token-2022 metadata discrepancy detected", "TOKEN2022_METADATA_MISMATCH", "ELEVATED"),
    ("Creator history: suspicious prior launches", "CREATOR_PRIOR_LAUNCH_RISK", "ELEVATED"),
    ("Creator history: RugCheck", "CREATOR_HISTORY_RISK_CONTEXT", "ELEVATED"),
    ("Creator history: Creator history contains invalid records", "CREATOR_HISTORY_INVALID_RECORDS", "GAP"),
    ("Creator history: Duplicate creator token records", "CREATOR_HISTORY_DUPLICATE_RECORDS", "GAP"),
    ("Creator history: Some creator token records have missing", "CREATOR_HISTORY_MISSING_FIELDS", "GAP"),
    ("Creator history: Creator history completeness cannot", "CREATOR_HISTORY_INCOMPLETE", "GAP"),
    ("Creator history: No valid creator token records", "CREATOR_HISTORY_EMPTY", "GAP"),
    ("RugCheck report unavailable", "RUGCHECK_REPORT_UNAVAILABLE", "GAP"),
    ("Unable to verify security report", "SECURITY_REPORT_UNVERIFIED", "GAP"),
    ("Locker information unavailable", "LOCKER_INFORMATION_UNAVAILABLE", "GAP"),
    ("Independent LP verification unavailable", "LP_VERIFICATION_UNAVAILABLE", "GAP"),
    ("Token-2022 extensions could not be verified", "TOKEN2022_EXTENSION_DATA_UNAVAILABLE", "GAP"),
    ("RPC holder verification unavailable", "RPC_HOLDER_DATA_UNAVAILABLE", "GAP"),
    ("Mint authority information unavailable", "MINT_AUTHORITY_DATA_UNAVAILABLE", "GAP"),
    ("Freeze authority information unavailable", "FREEZE_AUTHORITY_DATA_UNAVAILABLE", "GAP"),
    ("RugCheck normalized score unavailable", "RUGCHECK_SCORE_UNAVAILABLE", "GAP"),
    ("RugCheck holder concentration data is invalid", "RUGCHECK_HOLDER_DATA_INVALID", "GAP"),
    ("RugCheck holder concentration unavailable", "RUGCHECK_HOLDER_DATA_UNAVAILABLE", "GAP"),
    ("Insider graph contains", "INSIDER_GRAPH_INVALID_OR_INCOMPLETE", "GAP"),
    ("RugCheck insider graph analysis is incomplete", "INSIDER_GRAPH_INCOMPLETE", "GAP"),
    ("Unknown or missing insider network type", "INSIDER_NETWORK_TYPE_UNAVAILABLE", "GAP"),
    ("Metadata mutability information unavailable", "METADATA_MUTABILITY_UNAVAILABLE", "GAP"),
    ("No meaningful liquidity market verified", "NO_MEANINGFUL_LIQUIDITY_MARKET", "GAP"),
    ("LP lock information incomplete in meaningful markets", "LP_LOCK_DATA_INCOMPLETE", "GAP"),
    ("No independent locker records or verified LP lock found", "NO_VERIFIED_LP_LOCK", "GAP"),
    ("Unknown Token-2022 extensions detected", "UNKNOWN_TOKEN2022_EXTENSION", "GAP"),
    ("Token-2022 metadata comparison incomplete", "TOKEN2022_METADATA_COMPARISON_INCOMPLETE", "GAP"),
    ("Token program unavailable;", "TOKEN_PROGRAM_UNAVAILABLE", "GAP"),
    ("Independent RPC account concentration unavailable", "RPC_ACCOUNT_CONCENTRATION_UNAVAILABLE", "GAP"),
    ("RPC authority concentration analysis unavailable:", "RPC_AUTHORITY_CONCENTRATION_UNAVAILABLE", "GAP"),
    ("RPC authority concentration data is invalid", "RPC_AUTHORITY_CONCENTRATION_INVALID", "GAP"),
    ("Authority transaction history analysis is incomplete:", "AUTHORITY_HISTORY_INCOMPLETE", "GAP"),
    ("Authority history:", "AUTHORITY_HISTORY_WARNING", "GAP"),
    ("Creator history:", "CREATOR_HISTORY_WARNING", "GAP"),
)


def analyze_token(candidate):

    mint = candidate["mint"]
    symbol = candidate.get("symbol", "UNKNOWN")

    print(f"\n[FILTER] Analyzing {symbol}")
    print(f"Mint: {mint}")

    report = get_rugcheck_report(mint)

    if not isinstance(report, dict):

        return {
            "mint": mint,
            "symbol": symbol,
            "status": "REVIEW",
            "error": "RugCheck report unavailable",
            "checks": {
                "locker_scan_status": None,
                "locker_records_found": False,
                "locker_verified": False,
                "lp_verification": {
                    "available": False,
                    "markets": [],
                    "warnings": [
                        "RugCheck report unavailable"
                    ],
                },
                "token_2022_extensions": {
                    "available": False,
                    "active_extensions": [],
                    "warnings": [
                        "Token extension information unavailable"
                    ],
                    "critical": [],
                },
                "token_2022_onchain": {
                    "available": False,
                    "reason": "RugCheck report unavailable",
                },
                "token_2022_metadata_comparison": {
                    "status": "INCOMPLETE",
                    "fields": {},
                },
                "rpc_holder_data": {
                    "available": False,
                    "reason": "RugCheck report unavailable",
                },
            },
            "reasons": [
                "Unable to verify security report",
                "Locker information unavailable",
                "Independent LP verification unavailable",
                "Token-2022 extensions could not be verified",
                "RPC holder verification unavailable",
            ],
            "security_assessment": classify_security_findings(
                [],
                [
                    "Unable to verify security report",
                    "Locker information unavailable",
                    "Independent LP verification unavailable",
                    "Token-2022 extensions could not be verified",
                    "RPC holder verification unavailable",
                ],
            ),
        }

    reasons = []
    critical = []
    warnings = []

    token = report.get("token") or {}
    metadata = report.get("tokenMeta") or {}
    risks = report.get("risks") or []
    networks = report.get("insiderNetworks") or []

    if not isinstance(token, dict):
        token = {}

    if not isinstance(metadata, dict):
        metadata = {}

    if not isinstance(risks, list):
        risks = []

    if not isinstance(networks, list):
        networks = []

    # 1. Mint authority

    mint_authority = report.get("mintAuthority")

    if "mintAuthority" not in report:
        warnings.append(
            "Mint authority information unavailable"
        )

    elif mint_authority is not None:
        critical.append(
            "Mint authority is still active"
        )

    # 2. Freeze authority

    freeze_authority = report.get("freezeAuthority")

    if "freezeAuthority" not in report:
        warnings.append(
            "Freeze authority information unavailable"
        )

    elif freeze_authority is not None:
        critical.append(
            "Freeze authority is still active"
        )

    # 3. RugCheck normalized risk score

    normalized_score = report.get("score_normalised")

    try:

        normalized_score = float(normalized_score)

        if not math.isfinite(normalized_score):
            normalized_score = None

    except (TypeError, ValueError):

        normalized_score = None

    if normalized_score is None:

        warnings.append(
            "RugCheck normalized score unavailable"
        )

    elif normalized_score > 40:

        critical.append(
            f"RugCheck normalized risk score: {normalized_score}"
        )

    elif normalized_score >= 21:

        warnings.append(
            f"RugCheck moderate risk score: {normalized_score}"
        )

    # 4. RugCheck risk flags

    danger_risks = []
    warning_risks = []

    for risk in risks:

        if not isinstance(risk, dict):
            continue

        name = risk.get("name", "Unknown risk")
        level = str(risk.get("level", "")).lower()

        if level == "danger":
            danger_risks.append(name)

        elif level == "warn":
            warning_risks.append(name)

    if danger_risks:

        critical.append(
            "RugCheck danger risks: " + ", ".join(danger_risks)
        )

    if warning_risks:

        warnings.append(
            "RugCheck warnings: " + ", ".join(warning_risks)
        )

    # 5. RugCheck holder concentration

    holder_data = calculate_holder_concentration(report)

    if not isinstance(holder_data, dict):
        holder_data = {
            "available": False,
            "reason": "Invalid holder concentration response",
        }

    if holder_data.get("available"):

        try:

            top_holder_pct = float(
                holder_data.get("top_holder_pct")
            )

            top10_pct = float(
                holder_data.get("top10_pct")
            )

            if (
                not math.isfinite(top_holder_pct)
                or not math.isfinite(top10_pct)
                or not 0 <= top_holder_pct <= 100
                or not 0 <= top10_pct <= 100
            ):
                raise ValueError(
                    "Invalid holder concentration percentages"
                )

            if top_holder_pct >= MAX_TOP_HOLDER_PCT:

                warnings.append(
                    f"Top holder concentration: {top_holder_pct}%"
                )

            if top10_pct >= CRITICAL_TOP10_PCT:

                critical.append(
                    f"Top 10 holders concentration: {top10_pct}%"
                )

            elif top10_pct >= MAX_TOP10_HOLDERS_PCT:

                warnings.append(
                    f"Top 10 holders concentration: {top10_pct}%"
                )

        except (TypeError, ValueError):

            warnings.append(
                "RugCheck holder concentration data is invalid"
            )

            holder_data["available"] = False

    else:

        warnings.append(
            holder_data.get(
                "reason",
                "RugCheck holder concentration unavailable",
            )
        )

    # 6. Insider networks

    insider_details = [
        network
        for network in networks
        if isinstance(network, dict)
    ]

    if insider_details:

        network_types = sorted({
            str(network.get("type", "unknown"))
            for network in insider_details
        })

        warnings.append(
            "Insider networks detected: " + ", ".join(network_types)
        )

    # 6B. RugCheck insider graph analysis

    insider_graph_analysis = analyze_insider_graph(None)

    if insider_details:

        insider_graph = get_rugcheck_insider_graph(mint)

        insider_graph_analysis = analyze_insider_graph(
            insider_graph
        )

        if not insider_graph_analysis.get("analysis_complete"):

            warnings.append(
                "RugCheck insider graph analysis is incomplete: "
                + str(
                    insider_graph_analysis.get("reason")
                    or "Graph validation failed"
                )
            )

        for graph_warning in insider_graph_analysis.get(
            "warnings", []
        ):

            warnings.append(
                "Insider graph: " + graph_warning
            )

    # 7. Metadata mutability

    metadata_mutable = metadata.get("mutable")

    if metadata_mutable is True:

        warnings.append(
            "Token metadata is mutable"
        )

    elif metadata_mutable is None:

        warnings.append(
            "Metadata mutability information unavailable"
        )

    # 8. Liquidity market analysis

    markets = report.get("markets") or []

    if not isinstance(markets, list):
        markets = []

    meaningful_markets = []
    ignored_markets = []

    for index, market in enumerate(markets):

        if not isinstance(market, dict):
            continue

        lp = market.get("lp") or {}

        if not isinstance(lp, dict):
            continue

        try:

            base_usd = float(lp.get("baseUSD") or 0)
            quote_usd = float(lp.get("quoteUSD") or 0)

            if (
                not math.isfinite(base_usd)
                or not math.isfinite(quote_usd)
                or base_usd < 0
                or quote_usd < 0
            ):
                ignored_markets.append(index)
                continue

            market_liquidity = max(base_usd, quote_usd)

            if market_liquidity < MIN_MEANINGFUL_POOL_USD:
                ignored_markets.append(index)
                continue

            pct = lp.get("lpLockedPct")

            if pct is None:

                meaningful_markets.append({
                    "market_type": market.get("marketType"),
                    "pool": market.get("pubkey"),
                    "liquidity_usd": round(market_liquidity, 2),
                    "lp_locked_pct": None,
                })

                continue

            pct = float(pct)

            if (
                not math.isfinite(pct)
                or not 0 <= pct <= 100
            ):

                meaningful_markets.append({
                    "market_type": market.get("marketType"),
                    "pool": market.get("pubkey"),
                    "liquidity_usd": round(market_liquidity, 2),
                    "lp_locked_pct": None,
                })

                continue

            meaningful_markets.append({
                "market_type": market.get("marketType"),
                "pool": market.get("pubkey"),
                "liquidity_usd": round(market_liquidity, 2),
                "lp_locked_pct": round(pct, 2),
            })

        except (TypeError, ValueError):

            ignored_markets.append(index)

    known_lp_percentages = [
        market["lp_locked_pct"]
        for market in meaningful_markets
        if market["lp_locked_pct"] is not None
    ]

    if not meaningful_markets:

        min_lp_locked = None

        warnings.append(
            "No meaningful liquidity market verified"
        )

    elif len(known_lp_percentages) != len(meaningful_markets):

        min_lp_locked = (
            min(known_lp_percentages)
            if known_lp_percentages
            else None
        )

        warnings.append(
            "LP lock information incomplete in meaningful markets"
        )

    else:

        min_lp_locked = min(known_lp_percentages)

        if min_lp_locked < MIN_LP_LOCKED_PCT:

            warnings.append(
                f"Low LP locked percentage in meaningful markets: "
                f"{min_lp_locked}%"
            )

    # 8B. RugCheck locker information

    locker_scan_status = report.get("lockerScanStatus")

    lockers = report.get("lockers")
    locker_owners = report.get("lockerOwners")

    if not isinstance(lockers, dict):
        lockers = {}

    if not isinstance(locker_owners, dict):
        locker_owners = {}

    locker_records_found = bool(lockers)
    locker_verified = False

    if locker_records_found:

        warnings.append(
            "Locker records found, but lock validity and expiry "
            "have not been independently verified"
        )

    else:

        market_reports_lp_lock = any(
            market["lp_locked_pct"] is not None
            and market["lp_locked_pct"] > 0
            for market in meaningful_markets
        )

        if market_reports_lp_lock:

            warnings.append(
                "LP lock reported by market data, "
                "but no independent locker records were found"
            )

        else:

            warnings.append(
                "No independent locker records or verified LP lock found"
            )

    # 8C. Independent LP verification

    lp_verification = verify_liquidity_markets(
        mint,
        markets,
    )

    for warning in lp_verification.get("warnings", []):

        warnings.append(
            f"Independent LP verification: {warning}"
        )

    for finding in lp_verification.get("critical", []):

        critical.append(
            f"Independent LP verification: {finding}"
        )

    # 9. Token-2022 extension security analysis

    token_2022_data = analyze_token_2022_extensions(report)

    warnings.extend(
        token_2022_data.get("warnings", [])
    )

    if token_2022_data.get("available"):

        critical.extend(
            token_2022_data.get("critical", [])
        )

    # 9B. Independent Token-2022 metadata verification

    token_program = report.get("tokenProgram")

    if token_program == TOKEN_2022_PROGRAM:

        onchain_token_2022 = get_onchain_token_2022_extensions(mint)

        metadata_comparison = compare_token_2022_metadata(
            report,
            onchain_token_2022,
            mint,
        )

        if onchain_token_2022.get("unknown_extensions"):

            warnings.append(
                "Unknown Token-2022 extensions detected "
                "by the independent on-chain reader"
            )

        comparison_status = metadata_comparison.get("status")

        if comparison_status == "MISMATCH":

            warnings.append(
                "Token-2022 metadata discrepancy detected "
                "between RugCheck and Solana RPC"
            )

        elif comparison_status == "INCOMPLETE":

            warnings.append(
                "Token-2022 metadata comparison incomplete"
            )

    elif token_program is None:

        onchain_token_2022 = {
            "available": False,
            "reason": "Token program information unavailable",
        }

        metadata_comparison = {
            "status": "INCOMPLETE",
            "fields": {},
        }

        warnings.append(
            "Token program unavailable; "
            "independent metadata verification incomplete"
        )

    else:

        onchain_token_2022 = {
            "available": True,
            "applicable": False,
            "account_owner": token_program,
        }

        metadata_comparison = {
            "status": "NOT_APPLICABLE",
            "fields": {},
        }

    # 10. Independent Solana RPC holder verification.
    # Exclude only pool PDAs and vault token accounts proven by on-chain
    # protocol verification; never guess wallet addresses from labels.
    holder_exclusions = collect_verified_pool_vault_exclusions(
        lp_verification
    )
    rpc_holders = get_rpc_holder_data(
        mint,
        excluded_accounts=holder_exclusions["vault_accounts"],
        excluded_authorities=holder_exclusions["pool_authorities"],
    )

    if not isinstance(rpc_holders, dict):

        rpc_holders = {
            "available": False,
            "reason": "Invalid RPC holder response",
        }

    rpc_account_concentration = {
        "available": False,
        "top1_account_pct": None,
    }

    rpc_authority_concentration = {
        "available": False,
        "top1_authority_pct": None,
        "top20_authorities_pct": None,
    }

    if not rpc_holders.get("available"):

        warnings.append(
            rpc_holders.get(
                "reason",
                "RPC holder information unavailable",
            )
        )

    else:

        # 10A. RPC account concentration

        try:

            rpc_top1_account = float(
                rpc_holders.get("top1_account_pct")
            )

            if (
                not math.isfinite(rpc_top1_account)
                or not 0 <= rpc_top1_account <= 100
            ):
                raise ValueError(
                    "Invalid RPC top account percentage"
                )

            rpc_account_concentration = {
                "available": True,
                "top1_account_pct": round(
                    rpc_top1_account, 4
                ),
            }

            if rpc_top1_account >= MAX_TOP_HOLDER_PCT:

                warnings.append(
                    "Independent RPC top account concentration: "
                    f"{rpc_top1_account:.2f}%"
                )

        except (TypeError, ValueError):

            warnings.append(
                "Independent RPC account concentration unavailable "
                "or invalid"
            )

        # 10B. RPC authority concentration

        if not rpc_holders.get("authority_analysis_available"):

            warnings.append(
                "RPC authority concentration analysis unavailable: "
                + str(
                    rpc_holders.get(
                        "authority_analysis_reason",
                        "Authority verification incomplete",
                    )
                )
            )

        else:

            try:

                top1_authority_pct = float(
                    rpc_holders.get("top1_authority_pct")
                )

                top20_authorities_pct = float(
                    rpc_holders.get("top20_authorities_pct")
                )

                if (
                    not math.isfinite(top1_authority_pct)
                    or not math.isfinite(top20_authorities_pct)
                    or not 0 <= top1_authority_pct <= 100
                    or not 0 <= top20_authorities_pct <= 100
                    or top1_authority_pct > top20_authorities_pct + 0.01
                ):

                    raise ValueError(
                        "Invalid RPC authority concentration percentages"
                    )

                rpc_authority_concentration = {
                    "available": True,
                    "top1_authority_pct": round(
                        top1_authority_pct, 4
                    ),
                    "top20_authorities_pct": round(
                        top20_authorities_pct, 4
                    ),
                }

                if top1_authority_pct >= MAX_TOP_HOLDER_PCT:

                    warnings.append(
                        "High token concentration under one authority: "
                        f"{top1_authority_pct:.2f}%"
                    )

                if top20_authorities_pct >= CRITICAL_TOP10_PCT:

                    critical.append(
                        "Critical concentration among authorities "
                        "represented in the largest 20 token accounts: "
                        f"{top20_authorities_pct:.2f}%"
                    )

                elif top20_authorities_pct >= MAX_TOP10_HOLDERS_PCT:

                    warnings.append(
                        "High concentration among authorities "
                        "represented in the largest 20 token accounts: "
                        f"{top20_authorities_pct:.2f}%"
                    )

            except (TypeError, ValueError):

                warnings.append(
                    "RPC authority concentration data is invalid"
                )

                rpc_authority_concentration = {
                    "available": False,
                    "top1_authority_pct": None,
                    "top20_authorities_pct": None,
                    "reason": "Invalid authority concentration percentages",
                }

    # ------------------------------------------------------------
    # 10C. AUTHORITY TRANSACTION HISTORY
    # ------------------------------------------------------------

    authority_transaction_analysis = (
        analyze_top_authority_histories(rpc_holders)
    )

    if (
        rpc_holders.get("available")
        and rpc_holders.get("authority_analysis_available")
        and not authority_transaction_analysis.get("analysis_complete")
    ):

        warnings.append(
            "Authority transaction history analysis is incomplete: "
            + str(
                authority_transaction_analysis.get("reason")
                or "One or more authority histories could not be fully analyzed"
            )
        )

        for warning in authority_transaction_analysis.get("warnings", []):

            warnings.append(
                f"Authority history: {warning}"
            )

    # ------------------------------------------------------------
# 11. CREATOR HISTORY
# ------------------------------------------------------------
    creator = report.get("creator")
    creator_tokens = report.get("creatorTokens")

    creator_history = analyze_creator_history(
        creator,
        creator_tokens,
    )

    # Integrate creator history warnings

    for warning in creator_history.get("warnings", []):

        warnings.append(
            f"Creator history: {warning}"
        )

    # 12. Final classification

    if critical:

        status = "REJECTED"
        reasons.extend(critical)

    elif warnings:

        status = "REVIEW"
        reasons.extend(warnings)

    else:

        status = "PASSED"

    # 13. Final result
    security_assessment = classify_security_findings(
        critical,
        warnings,
    )

    return {
        "mint": mint,
        "symbol": symbol,
        "name": candidate.get("name"),
        "strategy": candidate.get("strategy"),
        "strategy_version": candidate.get("strategy_version"),
        "strategies": candidate.get("strategies", []),
        "scout_score": candidate.get("score"),
        "rugcheck_score_normalised": normalized_score,
        "status": status,
        "checks": {
            "mint_authority_active": (
                mint_authority is not None
                if "mintAuthority" in report
                else None
            ),
            "freeze_authority_active": (
                freeze_authority is not None
                if "freezeAuthority" in report
                else None
            ),
            "holder_concentration": holder_data,
            "rpc_holder_data": rpc_holders,
            "pool_vault_holder_exclusions": holder_exclusions,
            "rpc_account_concentration": rpc_account_concentration,
            "rpc_authority_concentration": rpc_authority_concentration,
            "authority_transaction_analysis": authority_transaction_analysis,
            "insider_networks_detected": len(insider_details),
            "insider_network_details": insider_details,
            "insider_graph_analysis": insider_graph_analysis,
            "metadata_mutable": metadata_mutable,
            "lp_locked_min_pct": min_lp_locked,
            "lp_markets_analyzed": meaningful_markets,
            "lp_markets_ignored": ignored_markets,
            "locker_scan_status": locker_scan_status,
            "locker_records_found": locker_records_found,
            "locker_verified": locker_verified,
            "lockers": lockers,
            "locker_owners": locker_owners,
            "lp_verification": lp_verification,
            "rugcheck_risks": risks,
            "creator": creator,
            "creator_tokens": creator_tokens,
            "creator_history_analysis": creator_history,
            "token_program": token_program,
            "token_2022_extensions": token_2022_data,
            "token_2022_onchain": onchain_token_2022,
            "token_2022_metadata_comparison": metadata_comparison,
        },
        "reasons": reasons,
        "reason_codes": security_assessment["reason_codes"],
        "security_assessment": security_assessment,
    }

# ============================================================
# FILTER MAIN
# ============================================================

def _preserve_candidate_strategy_identity(result, candidate):
    """Conserva la identidad del candidato incluso ante errores de FILTER."""
    if not isinstance(result, dict) or not isinstance(candidate, dict):
        return result

    for field in ("strategy", "strategy_version", "strategies"):
        if field in candidate:
            result[field] = candidate[field]

    return result


