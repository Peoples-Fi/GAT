from pathlib import Path


UNIT_FILE = (
    Path(__file__).resolve().parents[1]
    / "ops"
    / "gat-paper-release@.service"
)


def test_release_unit_isolated_and_paper_only():
    unit = UNIT_FILE.read_text(encoding="utf-8")

    required = (
        "User=ubuntu",
        "WorkingDirectory=/opt/gat/releases/%i",
        "Environment=LIVE_TRADING_ENABLED=false",
        "Environment=GAT_LIVE_TRADING_ENABLED=false",
        "Environment=GAT_PAPER_TRADING_ENABLED=true",
        "Environment=GAT_LISTENER_ENABLED=false",
        "Environment=GAT_LLM_ENABLED=true",
        "Environment=GAT_GROK_SCOUT_ENABLED=true",
        "Environment=GAT_LLM_TOOLS_ENABLED=true",
        "Environment=GAT_WALLET_INTELLIGENCE_ENABLED=false",
        "Environment=GAT_BI_MARKET_DATA_ENABLED=true",
        "ExecStartPre=/opt/gat/releases/%i/.venv/bin/python -m ops.paper_preflight",
        "ExecStart=/opt/gat/releases/%i/.venv/bin/python -m ops.paper_service",
        "Environment=GAT_PAPER_SERVICE_LOG_FILE=/var/log/gat/paper-%i.log",
        "LogsDirectory=gat",
        "LogsDirectoryMode=0750",
        "ReadWritePaths=/opt/gat/releases/%i/data /var/log/gat",
        "TimeoutStopSec=1500",
        "UMask=0077",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
    )

    for value in required:
        assert value in unit

    assert "Environment=LIVE_TRADING_ENABLED=true" not in unit
    assert "EnvironmentFile=" not in unit
