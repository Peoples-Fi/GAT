#!/usr/bin/env bash
# Stage a new isolated GAT data-collection release on Oracle.
# Never enables/starts services and never runs PAPER/Grok/LIVE.
set -Eeuo pipefail
umask 077

fail() { printf 'ABORT: %s\n' "$*" >&2; exit 1; }

[[ "$(id -un)" == "ubuntu" ]] || fail "Ejecutar como usuario ubuntu."
[[ "$(uname -m)" == "aarch64" ]] || fail "Arquitectura Oracle esperada: aarch64."
command -v python3.12 >/dev/null 2>&1 || fail "Python 3.12 no está instalado."
command -v unzip >/dev/null 2>&1 || fail "unzip no está disponible."
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum no está disponible."
command -v tar >/dev/null 2>&1 || fail "tar no está disponible."

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ZIP_INPUT="${1:-}"
SHA_INPUT="${2:-$SCRIPT_DIR/SHA256SUMS}"
# Resolve a relative manifest next to the installer when the caller's CWD differs.
if [[ "$SHA_INPUT" != /* && ! -e "$SHA_INPUT" && -e "$SCRIPT_DIR/$SHA_INPUT" ]]; then
    SHA_INPUT="$SCRIPT_DIR/$SHA_INPUT"
fi
ENV_INPUT="${GAT_ENV_SOURCE:-/opt/gat/releases/c6ab088ca345/.env}"
DATA_INPUT="${GAT_DATA_SOURCE:-/opt/gat/app/data}"
RELEASE_BASE="/opt/gat/releases"
BACKUP_DIR="/opt/gat/backups"

if [[ -z "$ZIP_INPUT" ]]; then
    shopt -s nullglob
    candidates=("$SCRIPT_DIR"/gat-oracle-data-collection-source-*.zip)
    shopt -u nullglob
    [[ ${#candidates[@]} -eq 1 ]] || fail "Debe existir exactamente un ZIP de data collection junto al instalador."
    ZIP_INPUT="${candidates[0]}"
fi

[[ -f "$ZIP_INPUT" && ! -L "$ZIP_INPUT" ]] || fail "ZIP no válido."
[[ -f "$SHA_INPUT" && ! -L "$SHA_INPUT" ]] || fail "SHA256SUMS no válido: no existe como archivo regular en la ruta indicada."
[[ -f "$ENV_INPUT" && ! -L "$ENV_INPUT" ]] || fail "No existe el .env privado de origen."
[[ -d "$DATA_INPUT" && ! -L "$DATA_INPUT" ]] || fail "No existe el directorio de datos de origen."
[[ "$(stat -c '%a' "$ENV_INPUT")" == "600" ]] || fail "El .env de origen debe tener permisos 600."
[[ "$(stat -c '%U' "$ENV_INPUT")" == "ubuntu" ]] || fail "El .env de origen debe pertenecer a ubuntu."
[[ -z "$(find "$DATA_INPUT" -type l -print -quit)" ]] || fail "Los datos contienen enlaces simbólicos."

# Validate the private credential source before creating backups or releases.
python3.12 - "$ENV_INPUT" <<'PY'
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import hashlib
import sys

path = Path(sys.argv[1])
values = {}
for raw in path.read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    if line.startswith("export "):
        line = line[7:].lstrip()
    name, sep, value = line.partition("=")
    if not sep:
        continue
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"' ):
        value = value[1:-1]
    values[name.strip()] = value

key = values.get("HELIUS_API_KEY", "").strip()
rpc = values.get("SOLANA_RPC_URL", "").strip()
if not key or hashlib.sha256(key.encode()).hexdigest()[:12] != "39e57aa038b5":
    raise SystemExit("ENV_SOURCE_HELIUS_KEY: INVALID")
parsed = urlsplit(rpc)
if parsed.scheme != "https" or parsed.hostname != "mainnet.global.z2.helius-rpc.com":
    raise SystemExit("ENV_SOURCE_RPC: NOT_Z2")
if parse_qs(parsed.query, keep_blank_values=True).get("api-key") != [key]:
    raise SystemExit("ENV_SOURCE_RPC_KEY: MISMATCH")
print("ENV_SOURCE_HELIUS: VALID")
print("ENV_SOURCE_RPC: Z2")
PY

ZIP_PATH="$(realpath -- "$ZIP_INPUT")"
SHA_FILE="$(realpath -- "$SHA_INPUT")"
ENV_SOURCE="$(realpath -- "$ENV_INPUT")"
DATA_SOURCE="$(realpath -- "$DATA_INPUT")"
[[ "$(dirname -- "$ZIP_PATH")" == "$SCRIPT_DIR" ]] || fail "El ZIP debe estar junto al instalador."
[[ "$(dirname -- "$SHA_FILE")" == "$SCRIPT_DIR" ]] || fail "SHA256SUMS debe estar junto al instalador."

printf '========== VALIDAR SHA-256 ==========\n'
(cd -- "$SCRIPT_DIR" && sha256sum --check "$(basename -- "$SHA_FILE")")

printf '\n========== VALIDAR ZIP Y CONTENIDO ==========\n'
RELEASE_ROOT="$(python3.12 - "$ZIP_PATH" <<'PY'
from pathlib import PurePosixPath
from zipfile import ZipFile
import re
import stat
import sys

with ZipFile(sys.argv[1]) as archive:
    infos = archive.infolist()
    names = [item.filename for item in infos]
    roots = {PurePosixPath(name).parts[0] for name in names if name}
    if len(roots) != 1:
        raise SystemExit("El ZIP debe contener una única carpeta raíz.")
    root = next(iter(roots))
    if not re.fullmatch(r"gat-[0-9a-f]{12}", root):
        raise SystemExit("La raíz del ZIP no identifica un release válido.")
    if len(names) != len(set(names)):
        raise SystemExit("El ZIP contiene rutas duplicadas.")

    forbidden = []
    for info in infos:
        name = info.filename
        path = PurePosixPath(name)
        if name.startswith("/") or ".." in path.parts or "\\" in name:
            raise SystemExit("Ruta insegura en ZIP.")
        if path.parts[0] != root:
            raise SystemExit("Contenido fuera de la raíz.")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise SystemExit("No se permiten enlaces simbólicos en ZIP.")
        if name.endswith("/"):
            continue
        filename = path.name.lower()
        if filename == ".env" or (
            filename.startswith(".env.") and filename != ".env.example"
        ):
            forbidden.append(name)
        if any(part.startswith(".venv") for part in path.parts):
            forbidden.append(name)
        if filename.endswith((".pem", ".key", ".p12", ".pfx", ".sqlite", ".db")):
            forbidden.append(name)
        if len(path.parts) > 1 and path.parts[1] == "data" and filename != ".gitkeep":
            forbidden.append(name)

    required = {
        f"{root}/main.py",
        f"{root}/requirements.txt",
        f"{root}/config/settings.py",
        f"{root}/agents/listener.py",
        f"{root}/agents/bi_listener_incubator.py",
        f"{root}/ops/bi_listener_incubator_service.py",
        f"{root}/ops/install_oracle_data_collection_release.sh",
        f"{root}/ops/systemd/gat-data-collection@.service",
    }
    missing = sorted(required.difference(names))
    if forbidden:
        raise SystemExit("Contenido privado/prohibido: " + ", ".join(sorted(set(forbidden))))
    if missing:
        raise SystemExit("Archivos obligatorios ausentes: " + ", ".join(missing))

    print(f"ARCHIVE_ROOT: {root}", file=sys.stderr)
    print(f"ARCHIVE_FILES: {len(names)}", file=sys.stderr)
    print("PRIVATE_CONTENT: NONE", file=sys.stderr)
    print("REQUIRED_FILES: OK", file=sys.stderr)
    print(root)
PY
)" || fail "La validación estructural del ZIP falló."

RELEASE_ID="${RELEASE_ROOT#gat-}"
[[ "$RELEASE_ID" =~ ^[0-9a-f]{12}$ ]] || fail "ID de release inválido."
RELEASE_PATH="$RELEASE_BASE/$RELEASE_ID"
[[ ! -e "$RELEASE_PATH" && ! -L "$RELEASE_PATH" ]] || fail "El release $RELEASE_ID ya existe; no se sobrescribirá."

mkdir -p "$RELEASE_BASE" "$BACKUP_DIR"
[[ -w "$RELEASE_BASE" && -w "$BACKUP_DIR" ]] || fail "No se puede escribir en releases/backups."

printf '\n========== RESPALDAR DATOS EXISTENTES ==========\n'
BACKUP_FILE="$(mktemp "$BACKUP_DIR/gat-data-before-$RELEASE_ID.XXXXXXXX.tar.gz")"
tar -czf "$BACKUP_FILE" -C "$(dirname -- "$DATA_SOURCE")" "$(basename -- "$DATA_SOURCE")"
chmod 600 "$BACKUP_FILE"
printf 'DATA_BACKUP: %s\n' "$BACKUP_FILE"

STAGING="$(mktemp -d "$RELEASE_BASE/.staging-$RELEASE_ID.XXXXXX")"
RELEASE_CREATED=0
cleanup() {
    if [[ -n "${STAGING:-}" && -d "$STAGING" ]]; then rm -rf -- "$STAGING"; fi
    if [[ "$RELEASE_CREATED" == "1" && -d "$RELEASE_PATH" ]]; then rm -rf -- "$RELEASE_PATH"; fi
}
trap cleanup EXIT

printf '\n========== EXTRAER RELEASE AISLADO ==========\n'
unzip -q "$ZIP_PATH" -d "$STAGING"
[[ -d "$STAGING/$RELEASE_ROOT" ]] || fail "No se encontró la raíz extraída."
mv -- "$STAGING/$RELEASE_ROOT" "$RELEASE_PATH"
RELEASE_CREATED=1
rmdir -- "$STAGING"
STAGING=""

# Do not copy secrets or production data into the test environment.
chown -R ubuntu:ubuntu "$RELEASE_PATH"

printf '\n========== CREAR ENTORNO PYTHON ==========\n'
cd "$RELEASE_PATH"
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --no-input -r requirements.txt
python -m pip check
python -m compileall -q agents config main.py ops

# Match CI's safe environment. No .env secrets or user data are present during tests.
export LIVE_TRADING_ENABLED=false
export GAT_LIVE_TRADING_ENABLED=false
export PAPER_TRADING_ENABLED=false
export GAT_PAPER_TRADING_ENABLED=false
export GAT_LISTENER_ENABLED=false
export GAT_GROK_SCOUT_ENABLED=false
export GAT_LLM_ENABLED=false
export GAT_WALLET_INTELLIGENCE_ENABLED=false

printf '\n========== PRUEBAS COMPLETAS (SIN .ENV NI DATOS REALES) ==========\n'
python -m pytest -q

# Clean test artifacts, then stage the private runtime configuration and user data.
rm -rf -- "$RELEASE_PATH/data"
mkdir -p "$RELEASE_PATH/data"
install -m 600 -- "$ENV_SOURCE" "$RELEASE_PATH/.env"
cp -R -- "$DATA_SOURCE"/. "$RELEASE_PATH/data"/
find "$RELEASE_PATH/data" -type d -exec chmod 700 {} +
find "$RELEASE_PATH/data" -type f -exec chmod 600 {} +
chmod 700 "$RELEASE_PATH/data"
chown -R ubuntu:ubuntu "$RELEASE_PATH/data"

# Runtime profile: periodic pipeline cycles, observation-only Listener and BI collectors.
export GAT_LISTENER_ENABLED=true
export GAT_BI_LISTENER_INCUBATOR_ENABLED=true
export GAT_LISTENER_FEEDS_PIPELINE=false
export GAT_CYCLE_INTERVAL_SECONDS=300
export GAT_BI_LISTENER_INCUBATOR_INTERVAL_SECONDS=60
export GAT_BI_MARKET_DATA_INTERVAL_SECONDS=300
export LIVE_TRADING_ENABLED=false
export GAT_LIVE_TRADING_ENABLED=false
export PAPER_TRADING_ENABLED=false
export GAT_PAPER_TRADING_ENABLED=false
export GAT_LLM_ENABLED=false
export GAT_LLM_TOOLS_ENABLED=false
export GAT_GROK_DIRECTOR_ENABLED=false
export GAT_GROK_SCOUT_ENABLED=false
export GAT_WALLET_INTELLIGENCE_ENABLED=false
export GAT_BI_MARKET_DATA_ENABLED=true
export GAT_BI_OUTCOME_LABELS_ENABLED=true
export GAT_BI_MODEL_TRAINING_ENABLED=false
export GAT_BI_DISCOVERY_REWEIGHTING_ENABLED=false

printf '\n========== VALIDAR CONFIGURACIÓN READ-ONLY ==========\n'
python - <<'PY'
import hashlib
from urllib.parse import parse_qs, urlsplit

from dotenv import dotenv_values
from config import settings
from agents import executor
from agents.listener import resolve_websocket_endpoint
from ops.bi_listener_incubator_service import _validate_configuration

_validate_configuration(settings)
env_values = dotenv_values(".env")
helius_key = env_values.get("HELIUS_API_KEY")
if not isinstance(helius_key, str) or not helius_key.strip():
    raise SystemExit("HELIUS_API_KEY: MISSING")
if hashlib.sha256(helius_key.strip().encode()).hexdigest()[:12] != "39e57aa038b5":
    raise SystemExit("HELIUS_KEY_FINGERPRINT: MISMATCH")
rpc = urlsplit(settings.SOLANA_RPC_URL)
if rpc.scheme != "https" or rpc.hostname != "mainnet.global.z2.helius-rpc.com":
    raise SystemExit("SOLANA_RPC_ENDPOINT: NOT_Z2_HELIUS")
if parse_qs(rpc.query, keep_blank_values=True).get("api-key") != [helius_key.strip()]:
    raise SystemExit("SOLANA_RPC_API_KEY: MISMATCH")

checks = {
    "GAT_LISTENER_ENABLED": settings.GAT_LISTENER_ENABLED is True,
    "GAT_LISTENER_FEEDS_PIPELINE": settings.GAT_LISTENER_FEEDS_PIPELINE is False,
    "GAT_BI_LISTENER_INCUBATOR_ENABLED": settings.BI_LISTENER_INCUBATOR_ENABLED is True,
    "GAT_BI_MARKET_DATA_ENABLED": settings.BI_MARKET_DATA_ENABLED is True,
    "GAT_BI_OUTCOME_LABELS_ENABLED": settings.BI_OUTCOME_LABELS_ENABLED is True,
    "GAT_BI_MODEL_TRAINING_ENABLED": settings.BI_MODEL_TRAINING_ENABLED is False,
    "GAT_BI_DISCOVERY_REWEIGHTING_ENABLED": settings.BI_DISCOVERY_REWEIGHTING_ENABLED is False,
    "GAT_LLM_ENABLED": settings.GAT_LLM_ENABLED is False,
    "GAT_GROK_DIRECTOR_ENABLED": settings.GAT_GROK_DIRECTOR_ENABLED is False,
    "GAT_GROK_SCOUT_ENABLED": settings.GAT_GROK_SCOUT_ENABLED is False,
    "GAT_WALLET_INTELLIGENCE_ENABLED": settings.GAT_WALLET_INTELLIGENCE_ENABLED is False,
    "PAPER_TRADING_ENABLED": settings.PAPER_TRADING_ENABLED is False,
    "LIVE_TRADING_ENABLED": executor.LIVE_TRADING_ENABLED is False,
}
for name, passed in checks.items():
    print(f"{name}: {'PASS' if passed else 'FAIL'}")
if not all(checks.values()):
    raise SystemExit("READ_ONLY_CONFIGURATION: FAILED")

ws = resolve_websocket_endpoint(
    rpc_url=settings.SOLANA_RPC_URL,
    ws_url=settings.SOLANA_WS_URL or None,
)
if urlsplit(ws).scheme != "wss":
    raise SystemExit("SOLANA_WS_ENDPOINT: INVALID")
print("HELIUS_KEY_FINGERPRINT: MATCH")
print("SOLANA_RPC_ENDPOINT: Z2")
print("SOLANA_WS_ENDPOINT: VALID_WSS")
PY

printf '\n========== PREFLIGHT HELIUS READ-ONLY ==========\n'
python -m ops.helius_rpc_preflight
python -m ops.helius_rpc_preflight --check-network

printf '\n========== RELEASE PREPARADO; SERVICIO SIN ACTIVAR ==========\n'
printf 'ORACLE_RELEASE_ID=%s\n' "$RELEASE_ID"
printf 'ORACLE_RELEASE_PATH=%s\n' "$RELEASE_PATH"
printf 'SYSTEMD_TEMPLATE=%s\n' "$RELEASE_PATH/ops/systemd/gat-data-collection@.service"
printf 'DATA_BACKUP=%s\n' "$BACKUP_FILE"
printf 'SYSTEMD_UNITS: UNCHANGED\n'
printf 'SERVICE_ENABLED: NO\n'
printf 'SERVICE_STARTED: NO\n'
printf 'PAPER: DISABLED\n'
printf 'GROK: DISABLED\n'
printf 'LIVE: DISABLED\n'

RELEASE_CREATED=0
trap - EXIT
