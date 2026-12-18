from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "ops" / "install_oracle_data_collection_release.sh"
UNIT = ROOT / "ops" / "systemd" / "gat-data-collection@.service"


def test_data_collection_installer_has_valid_bash_syntax():
    result = subprocess.run(
        ["bash", "-n", str(INSTALLER)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_installer_never_runs_paper_grok_or_starts_services():
    source = INSTALLER.read_text(encoding="utf-8")
    forbidden = (
        "ops.paper_preflight",
        "ops.grok_preflight",
        "ops.paper_service",
        "run_service(max_cycles=1)",
        "systemctl enable",
        "systemctl start",
        "GAT_PAPER_TRADING_ENABLED=true",
        "LIVE_TRADING_ENABLED=true",
        "GAT_GROK_DIRECTOR_ENABLED=true",
    )
    for marker in forbidden:
        assert marker not in source
    for marker in (
        "GAT_LISTENER_ENABLED=true",
        "GAT_BI_LISTENER_INCUBATOR_ENABLED=true",
        "GAT_LISTENER_FEEDS_PIPELINE=false",
        "GAT_BI_MARKET_DATA_ENABLED=true",
        "GAT_BI_OUTCOME_LABELS_ENABLED=true",
        "GAT_BI_MODEL_TRAINING_ENABLED=false",
        "GAT_GROK_DIRECTOR_ENABLED=false",
        "GAT_PAPER_TRADING_ENABLED=false",
        "LIVE_TRADING_ENABLED=false",
        "python -m pytest -q",
        "HELIUS_KEY_FINGERPRINT: MISMATCH",
        "mainnet.global.z2.helius-rpc.com",
        "ops.helius_rpc_preflight --check-network",
    ):
        assert marker in source
    assert source.index("python -m pytest -q") < source.index('cp -R -- "$DATA_SOURCE"')
    assert source.index("python -m pytest -q") < source.index('install -m 600 -- "$ENV_SOURCE"')
    assert "PRUEBAS COMPLETAS (SIN .ENV NI DATOS REALES)" in source
    assert "rm -rf -- \"$RELEASE_PATH/data\"" in source


def test_systemd_data_collection_unit_is_continuous_and_read_only():
    source = UNIT.read_text(encoding="utf-8")
    required = (
        "ExecStart=/opt/gat/releases/%i/.venv/bin/python -m main",
        "Environment=GAT_LISTENER_ENABLED=true",
        "Environment=GAT_BI_LISTENER_INCUBATOR_ENABLED=true",
        "Environment=GAT_LISTENER_FEEDS_PIPELINE=false",
        "Environment=GAT_CYCLE_INTERVAL_SECONDS=300",
        "Environment=GAT_BI_LISTENER_INCUBATOR_INTERVAL_SECONDS=60",
        "Environment=GAT_BI_MARKET_DATA_INTERVAL_SECONDS=300",
        "Environment=GAT_BI_MARKET_DATA_ENABLED=true",
        "Environment=GAT_BI_OUTCOME_LABELS_ENABLED=true",
        "Environment=GAT_BI_MODEL_TRAINING_ENABLED=false",
        "Environment=GAT_GROK_DIRECTOR_ENABLED=false",
        "Environment=GAT_GROK_SCOUT_ENABLED=false",
        "Environment=GAT_PAPER_TRADING_ENABLED=false",
        "Environment=LIVE_TRADING_ENABLED=false",
        "mainnet.global.z2.helius-rpc.com",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "ReadWritePaths=/opt/gat/releases/%i/data",
    )
    for marker in required:
        assert marker in source
    assert "systemctl enable" not in source
    assert "systemctl start" not in source
