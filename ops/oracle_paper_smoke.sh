#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

fail() {
    printf 'ORACLE SMOKE REJECTED | %s\n' "$1" >&2
    exit 1
}

case "$ROOT" in
    /opt/gat/releases/*) ;;
    *) fail "Ejecutar únicamente desde /opt/gat/releases/<release>; no tocar /opt/gat/app." ;;
esac

[[ "$(uname -m)" == "aarch64" ]] || fail "La arquitectura Oracle debe ser aarch64."
[[ -f .env && ! -L .env ]] || fail "Falta .env regular en el release aislado."
[[ "$(stat -c '%a' .env)" == "600" ]] || fail ".env debe tener permisos 600."
[[ "$(stat -c '%U' .env)" == "$(id -un)" ]] || fail ".env debe pertenecer al usuario que ejecuta el servicio."

PYTHON_BIN="${PYTHON_BIN:-python3.12}"
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "No se encontró $PYTHON_BIN."

"$PYTHON_BIN" - <<'PY'
import sys
if sys.version_info[:2] != (3, 12):
    raise SystemExit(
        f"Se requiere Python 3.12; encontrado: {sys.version.split()[0]}"
    )
print(f"PYTHON: {sys.version.split()[0]}")
PY

VENV="$ROOT/.venv"
[[ ! -L "$VENV" ]] || fail ".venv no puede ser enlace simbólico."
if [[ ! -x "$VENV/bin/python" ]]; then
    "$PYTHON_BIN" -m venv "$VENV"
fi
PY="$VENV/bin/python"

[[ ! -L "$ROOT/data" ]] || fail "data/ no puede ser enlace simbólico."
mkdir -p "$ROOT/data"

# Smoke aislado: PAPER sí; LIVE, Listener y wallet research no.
# Grok se habilita desde .env y se valida contra xAI antes del ciclo.
export LIVE_TRADING_ENABLED=false
export GAT_LIVE_TRADING_ENABLED=false
export GAT_PAPER_TRADING_ENABLED=true
export GAT_LISTENER_ENABLED=false
export GAT_WALLET_INTELLIGENCE_ENABLED=false
export GAT_BI_MARKET_DATA_ENABLED=false
export GAT_BI_GMGN_ENABLED=false
export GAT_CYCLE_INTERVAL_SECONDS=300
export GAT_RPC_MAX_HTTP_REQUESTS=500

"$PY" -m pip install --upgrade pip
"$PY" -m pip install -r requirements.txt
"$PY" -m pip check
"$PY" -m pip freeze > "$ROOT/data/oracle_paper_smoke_requirements.txt"
"$PY" -m compileall -q agents config main.py ops
"$PY" -m pytest -q

"$PY" - <<'PY'
import asyncio
from config import settings
from agents import executor
from main import run_service
from ops.grok_preflight import run_preflight

if settings.PAPER_TRADING_ENABLED is not True:
    raise SystemExit("PAPER_TRADING_ENABLED no quedó activo.")
if settings.LIVE_TRADING_ENABLED is not False:
    raise SystemExit("LIVE_TRADING_ENABLED no está desactivado.")
if executor.LIVE_TRADING_ENABLED is not False:
    raise SystemExit("EXECUTOR no mantiene LIVE desactivado.")
if not settings.SOLANA_RPC_URL.startswith("https://"):
    raise SystemExit("SOLANA_RPC_URL HTTPS no está configurado.")

grok = run_preflight()
print("GROK_XAI_PREFLIGHT: PASSED")
print(f"GROK_MODEL: {grok['model']}")
print(f"GROK_LATENCY_MS: {grok['latency_ms']}")

# The one live xAI preflight above is sufficient for this smoke.
# Prevent a second external search during the PAPER pipeline cycle.
settings.GAT_GROK_SCOUT_ENABLED = False
print("GROK_SCOUT_DURING_PAPER_SMOKE: DISABLED")

completed = asyncio.run(run_service(max_cycles=1))
if completed != 1:
    raise SystemExit(f"Se esperaba un ciclo PAPER; completados: {completed}")

from pathlib import Path
from ops import paper_session

progress_path = Path(paper_session.PROGRESS_FILE)
if progress_path.exists():
    paper_session.load_progress(progress_path)
else:
    paper_session.save_progress(
        paper_session.create_progress(), progress_path
    )

print("ORACLE PAPER SMOKE: PASSED")
print("PIPELINE_CYCLES: 1")
print("PAPER_SESSION: READY_FOR_168H")
print("LIVE: DISABLED")
print("PAPER: ENABLED")
PY
"$PY" -m ops.paper_preflight
