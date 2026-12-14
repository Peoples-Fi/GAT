"""Structured FILTER security findings and severity classification.

Unknown warning formats are treated as verification gaps, never as clear signals.
"""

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

_CONDITIONAL_FILTER_CODES = {
    "RUGCHECK_MODERATE_RISK",
    "TOP_HOLDER_CONCENTRATION",
    "TOP10_HOLDER_CONCENTRATION",
    "INSIDER_NETWORKS_DETECTED",
    "TOKEN_METADATA_MUTABLE",
    "RPC_TOP_ACCOUNT_CONCENTRATION",
}


def _structured_filter_warning(warning):
    """Map a stable warning prefix to a code; unknowns fail closed as data gaps."""
    text = str(warning).strip()
    for prefix, code, category in _FILTER_WARNING_RULES:
        if text.startswith(prefix):
            return {"code": code, "category": category, "message": text}
    return {
        "code": "FILTER_UNCLASSIFIED_WARNING",
        "category": "GAP",
        "message": text,
    }


def classify_security_findings(critical_findings, warning_findings):
    """Classify FILTER findings using structured codes, never substring heuristics."""
    critical = [
        str(item).strip()
        for item in (critical_findings or [])
        if str(item).strip()
    ]
    warning_records = [
        _structured_filter_warning(item)
        for item in (warning_findings or [])
        if str(item).strip()
    ]
    gap_records = [
        item for item in warning_records if item["category"] == "GAP"
    ]
    elevated_records = [
        item for item in warning_records if item["category"] == "ELEVATED"
    ]
    critical_codes = ["FILTER_CRITICAL_FINDING"] if critical else []
    gap_codes = [item["code"] for item in gap_records]
    elevated_codes = [item["code"] for item in elevated_records]

    if critical:
        severity = "CRITICAL"
    elif gap_records and elevated_records:
        severity = "ELEVATED_AND_UNVERIFIED"
    elif gap_records:
        severity = "UNVERIFIED"
    elif elevated_records:
        severity = "ELEVATED"
    else:
        severity = "CLEAR"

    conditional_eligible = (
        severity == "ELEVATED"
        and not critical
        and bool(elevated_codes)
        and all(code in _CONDITIONAL_FILTER_CODES for code in elevated_codes)
    )
    return {
        "severity": severity,
        "verification_complete": not gap_records,
        "conditional_eligible": conditional_eligible,
        "critical_findings": critical,
        "critical_codes": critical_codes,
        "elevated_findings": [item["message"] for item in elevated_records],
        "elevated_codes": elevated_codes,
        "verification_gaps": [item["message"] for item in gap_records],
        "verification_gap_codes": gap_codes,
        "reason_codes": critical_codes + elevated_codes + gap_codes,
        "finding_records": warning_records,
    }
