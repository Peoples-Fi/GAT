from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile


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




def test_zip_validation_returns_only_release_root_on_stdout(tmp_path):
    source = INSTALLER.read_text(encoding="utf-8")
    command_start = source.index('RELEASE_ROOT="$(python3.12')
    newline = chr(10)
    heredoc_start = source.index("<<'PY'" + newline, command_start) + len("<<'PY'" + newline)
    heredoc_end = source.index(newline + "PY" + newline + ")", heredoc_start)
    validation_script = source[heredoc_start:heredoc_end]

    archive_path = tmp_path / "source.zip"
    root = "gat-abcdef123456"
    required_paths = (
        "main.py",
        "requirements.txt",
        "config/settings.py",
        "agents/listener.py",
        "agents/bi_listener_incubator.py",
        "ops/bi_listener_incubator_service.py",
        "ops/install_oracle_data_collection_release.sh",
        "ops/systemd/gat-data-collection@.service",
    )
    with ZipFile(archive_path, "w") as archive:
        for relative_path in required_paths:
            archive.writestr(f"{root}/{relative_path}", "")

    result = subprocess.run(
        [sys.executable, "-", str(archive_path)],
        input=validation_script,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == root + chr(10)
    assert f"ARCHIVE_ROOT: {root}" in result.stderr
    assert "ARCHIVE_FILES: 8" in result.stderr
    assert "PRIVATE_CONTENT: NONE" in result.stderr
    assert "REQUIRED_FILES: OK" in result.stderr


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

def test_installer_uses_verified_helius_env_and_validates_it_before_backup():
    source = INSTALLER.read_text(encoding="utf-8")
    assert 'ENV_INPUT="${GAT_ENV_SOURCE:-/opt/gat/releases/c6ab088ca345/.env}"' in source
    assert 'ENV_SOURCE_HELIUS_KEY: INVALID' in source
    assert 'ENV_SOURCE_RPC: NOT_Z2' in source
    assert 'ENV_SOURCE_RPC_KEY: MISMATCH' in source
    assert source.index("ENV_SOURCE_HELIUS: VALID") < source.index("RESPALDAR DATOS EXISTENTES")


def test_installer_resolves_relative_sha_manifest_from_installer_directory():
    source = INSTALLER.read_text(encoding="utf-8")
    assert 'if [[ "$SHA_INPUT" != /* && ! -e "$SHA_INPUT" && -e "$SCRIPT_DIR/$SHA_INPUT" ]]; then' in source
    assert 'SHA_INPUT="$SCRIPT_DIR/$SHA_INPUT"' in source
    assert "no existe como archivo regular en la ruta indicada" in source

