from pathlib import Path

from agents import filter as filter_agent


_COMPONENTS = (
    "filter_holders.py",
    "filter_assessment.py",
    "filter_rpc.py",
    "filter_token_accounts.py",
    "filter_liquidity.py",
    "filter_wallet_history.py",
    "filter_holder_analysis.py",
    "filter_security_analysis.py",
    "filter_pipeline.py",
)


def test_filter_is_a_small_facade_over_present_components():
    package_dir = Path(filter_agent.__file__).resolve().parent
    assert len(Path(filter_agent.__file__).read_text(encoding="utf-8").splitlines()) < 180
    for component in _COMPONENTS:
        path = package_dir / component
        assert path.is_file(), component
        assert path.stat().st_size > 0, component


def test_filter_components_share_the_legacy_patchable_namespace():
    for name in (
        "rpc_call",
        "decode_meteora_pool_mints",
        "verify_liquidity_markets",
        "extract_protocol_instruction_activity",
        "calculate_holder_concentration",
        "analyze_token",
        "main",
        "classify_security_findings",
        "collect_verified_pool_vault_exclusions",
):
        function = getattr(filter_agent, name)
        assert function.__globals__ is filter_agent.__dict__, name
