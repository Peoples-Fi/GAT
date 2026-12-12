#!/usr/bin/env bash
# Install a verified GAT source archive into a new, isolated Oracle release.
# This script never edits /opt/gat/app, existing releases, or systemd units.
set -Eeuo pipefail
umask 077

EXPECTED_HELIUS_KEY_FINGERPRINT="39e57aa038b5"
ENV_SOURCE="${GAT_ENV_SOURCE:-/opt/gat/releases/e0a085574db2/.env}"
DATA_SOURCE="${GAT_DATA_SOURCE:-/opt/gat/app/data}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

fail() {
    printf 'ABORT: %s\n' "$*" >&2
    exit 1
}

[[ "$(id -un)" == "ubuntu" ]] || fail "Ejecutar como usuario ubuntu."
[[ "$(uname -m)" == "aarch64" ]] || fail "Arquitectura Oracle esperada: aarch64."
command -v python3.12 >/dev/null 2>&1 || fail "Python 3.12 no está instalado."
command -v unzip >/dev/null 2>&1 || fail "unzip no está instalado."
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum no está disponible."

ZIP_PATH="${1:-}"
SHA_FILE="${2:-$SCRIPT_DIR/SHA256SUMS}"

if [[ -z "$ZIP_PATH" ]]; then
    shopt -s nullglob
    candidates=("$SCRIPT_DIR"/gat-oracle-source-*.zip)
    shopt -u nullglob
    [[ ${#candidates[@]} -eq 1 ]] || fail "Debe existir exactamente un gat-oracle-source-*.zip junto al instalador."
    ZIP_PATH="${candidates[0]}"
fi

ZIP_PATH="$(realpath -- "$ZIP_PATH")"
SHA_FILE="$(realpath -- "$SHA_FILE")"
[[ -f "$ZIP_PATH" && ! -L "$ZIP_PATH" ]] || fail "ZIP no válido."
[[ -f "$SHA_FILE" && ! -L "$SHA_FILE" ]] || fail "SHA256SUMS no está disponible."
[[ "$(dirname -- "$ZIP_PATH")" == "$SCRIPT_DIR" ]] || fail "El ZIP debe estar junto al instalador."
[[ "$(dirname -- "$SHA_FILE")" == "$SCRIPT_DIR" ]] || fail "SHA256SUMS debe estar junto al instalador."
[[ -f "$ENV_SOURCE" && ! -L "$ENV_SOURCE" ]] || fail "No existe el .env privado de origen esperado."
[[ "$(stat -c '%a' "$ENV_SOURCE")" == "600" ]] || fail "El .env de origen debe tener permisos 600."
[[ "$(stat -c '%U' "$ENV_SOURCE")" == "ubuntu" ]] || fail "El .env de origen debe pertenecer a ubuntu."

printf '========== VALIDAR ARTEFACTO ==========\n'
(cd -- "$(dirname -- "$ZIP_PATH")" && sha256sum --check "$(basename -- "$SHA_FILE")")
unzip -t "$ZIP_PATH" >/dev/null

RELEASE_ROOT="$(python3.12 - "$ZIP_PATH" <<'PY'
from pathlib import PurePosixPath
from zipfile import ZipFile
import re
import sys

with ZipFile(sys.argv[1]) as archive:
    names = archive.namelist()
    roots = {PurePosixPath(name).parts[0] for name in names if name}
    if len(roots) != 1:
        raise SystemExit("El ZIP debe contener una sola carpeta raíz.")
    root = next(iter(roots))
    if not re.fullmatch(r"gat-[0-9a-f]{12}", root):
        raise SystemExit("Nombre de raíz/release no reconocido.")
    for name in names:
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts:
            raise SystemExit("Ruta insegura detectada en el ZIP.")
        if parts[0] != root:
            raise SystemExit("Contenido fuera de la raíz esperada.")
    required = {
        f"{root}/main.py",
        f"{root}/requirements.txt",
        f"{root}/agents/listener.py",
        f"{root}/ops/paper_preflight.py",
        f"{root}/ops/helius_rpc_preflight.py",
        f"{root}/ops/grok_preflight.py",
    }
    missing = sorted(required.difference(names))
    if missing:
        raise SystemExit("Faltan archivos esenciales: " + ", ".join(missing))
    print(root)
PY
)" || fail "Validación estructural del ZIP falló."

RELEASE_ID="${RELEASE_ROOT#gat-}"
RELEASE_BASE="/opt/gat/releases"
RELEASE_PATH="$RELEASE_BASE/$RELEASE_ID"
[[ ! -e "$RELEASE_PATH" && ! -L "$RELEASE_PATH" ]] || fail "El release $RELEASE_ID ya existe; no se sobrescribirá."
mkdir -p "$RELEASE_BASE"
[[ -d "$RELEASE_BASE" && -w "$RELEASE_BASE" ]] || fail "No se puede escribir en $RELEASE_BASE."

printf '\n========== VALIDAR CREDENCIALES PRIVADAS ==========\n'
python3.12 - "$ENV_SOURCE" "$EXPECTED_HELIUS_KEY_FINGERPRINT" <<'PY'
import hashlib
import re
import sys
from urllib.parse import parse_qs, urlsplit

path, expected_fingerprint = sys.argv[1:]
values = {}
for raw_line in open(path, encoding="utf-8"):
    line = raw_line.strip()
    if not line or line.startswith("#"):
        continue
    match = re.match(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
    if not match:
        continue
    name, value = match.groups()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        value = value[1:-1]
    values.setdefault(name, []).append(value)

def one(name):
    items = values.get(name, [])
    if len(items) != 1:
        raise SystemExit(f"{name}: falta o está duplicada.")
    return items[0]

key = one("HELIUS_API_KEY").strip()
rpc_url = one("SOLANA_RPC_URL").strip()
xai_key = one("XAI_API_KEY").strip()
fingerprint = hashlib.sha256(key.encode()).hexdigest()[:12]
if not key or fingerprint != expected_fingerprint:
    raise SystemExit("HELIUS_KEY_FINGERPRINT: MISMATCH")
parsed = urlsplit(rpc_url)
if parsed.scheme != "https" or parsed.hostname != "mainnet.global.z2.helius-rpc.com":
    raise SystemExit("RPC_ENDPOINT: no corresponde al host HTTPS Z2 esperado.")
if parsed.username or parsed.password or parsed.fragment:
    raise SystemExit("RPC_ENDPOINT: URL contiene componentes no permitidos.")
query_keys = parse_qs(parsed.query, keep_blank_values=True).get("api-key", [])
if query_keys and (len(query_keys) != 1 or query_keys[0] != key):
    raise SystemExit("RPC_API_KEY_MATCH: NO")
if not xai_key:
    raise SystemExit("XAI_API_KEY: MISSING")
print("HELIUS_KEY_FINGERPRINT: MATCH")
print("RPC_ENDPOINT: HTTPS Z2")
print("RPC_API_KEY_MATCH: YES")
print("XAI_API_KEY: PRESENT (hidden)")
PY

printf '\n========== EXTRAER RELEASE AISLADO ==========\n'
STAGING="$(mktemp -d "$RELEASE_BASE/.staging-$RELEASE_ID.XXXXXX")"
cleanup() {
    [[ -n "${STAGING:-}" && -d "$STAGING" ]] && rm -rf -- "$STAGING"
}
trap cleanup EXIT
unzip -q "$ZIP_PATH" -d "$STAGING"
[[ -d "$STAGING/$RELEASE_ROOT" ]] || fail "No se encontró la carpeta raíz extraída."
mv -- "$STAGING/$RELEASE_ROOT" "$RELEASE_PATH"
rmdir -- "$STAGING"
STAGING=""
trap - EXIT

install -m 600 -- "$ENV_SOURCE" "$RELEASE_PATH/.env"
mkdir -p "$RELEASE_PATH/data"
chmod 700 "$RELEASE_PATH/data"
chown ubuntu:ubuntu "$RELEASE_PATH" "$RELEASE_PATH/.env" "$RELEASE_PATH/data"

printf '\n========== CREAR ENTORNO PYTHON ==========\n'
cd "$RELEASE_PATH"
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --no-input -r requirements.txt
python -m pip check
python -m compileall -q agents config main.py ops

printf '\n========== PRUEBAS COMPLETAS EN ORACLE ==========\n'
export LIVE_TRADING_ENABLED=false
export GAT_LIVE_TRADING_ENABLED=false
export PAPER_TRADING_ENABLED=false
export GAT_PAPER_TRADING_ENABLED=false
export GAT_LISTENER_ENABLED=false
export GAT_GROK_SCOUT_ENABLED=false
export GAT_LLM_ENABLED=false
export GAT_WALLET_INTELLIGENCE_ENABLED=false
export GAT_BI_MARKET_DATA_ENABLED=false
export GAT_BI_GMGN_ENABLED=false
python -m pytest -q

printf '\n========== RESPALDAR DATOS EXISTENTES ==========\n'
[[ -d "$DATA_SOURCE" && ! -L "$DATA_SOURCE" ]] || fail "No existe el directorio de datos anterior: $DATA_SOURCE"
[[ -z "$(find "$DATA_SOURCE" -type l -print -quit)" ]] || fail "Hay enlaces simbólicos en los datos anteriores; revisar antes de copiar."
BACKUP_DIR="/opt/gat/backups"
mkdir -p "$BACKUP_DIR"
BACKUP_FILE="$BACKUP_DIR/gat-data-before-$RELEASE_ID-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
tar -czf "$BACKUP_FILE" -C "$(dirname "$DATA_SOURCE")" "$(basename "$DATA_SOURCE")"
chmod 600 "$BACKUP_FILE"
printf 'DATA_BACKUP: %s\n' "$BACKUP_FILE"

printf '\n========== COPIAR DATOS A NUEVO RELEASE ==========\n'
cp -a "$DATA_SOURCE"/. "$RELEASE_PATH/data"/
find "$RELEASE_PATH/data" -type d -exec chmod 700 {} +
find "$RELEASE_PATH/data" -type f -exec chmod 600 {} +
chown -R ubuntu:ubuntu "$RELEASE_PATH/data"

printf '\n========== VALIDAR CONFIGURACIÓN H E L I U S ==========\n'
python -m ops.helius_rpc_preflight
python -m ops.helius_rpc_preflight --check-network

printf '\n========== VALIDAR CONECTIVIDAD GROK ==========\n'
python -m ops.grok_preflight

printf '\n========== PREFLIGHT DE CUENTA PAPER ==========\n'
export GAT_PAPER_TRADING_ENABLED=true
export LIVE_TRADING_ENABLED=false
export GAT_LIVE_TRADING_ENABLED=false
export GAT_LISTENER_ENABLED=false
export GAT_GROK_SCOUT_ENABLED=false
export GAT_LLM_ENABLED=false
export GAT_WALLET_INTELLIGENCE_ENABLED=false
export GAT_BI_MARKET_DATA_ENABLED=false
export GAT_BI_GMGN_ENABLED=false
python -m ops.paper_preflight

printf '\n========== SMOKE TEST PAPER DE UN CICLO ==========\n'
python - <<'PY'
import asyncio
from main import run_service

completed = asyncio.run(run_service(max_cycles=1))
if completed != 1:
    raise SystemExit(f"Se esperó exactamente 1 ciclo; resultado={completed}")
print("PAPER_SMOKE_CYCLES: 1")
print("LIVE_EXECUTION: DISABLED")
PY

printf '\n========== PREFLIGHT PAPER POST-SMOKE ==========\n'
python -m ops.paper_preflight

printf '\n========== INSTALACIÓN COMPLETADA ==========\n'
printf 'ORACLE_RELEASE_ID=%s\n' "$RELEASE_ID"
printf 'ORACLE_RELEASE_PATH=%s\n' "$RELEASE_PATH"
printf 'ORACLE_RELEASE_SHA256='
sha256sum "$ZIP_PATH" | awk '{print $1}'
printf 'LIVE_TRADING: DISABLED\n'
printf 'PAPER_168H_SERVICE: NOT_STARTED\n'
printf 'SYSTEMD_UNITS: UNCHANGED\n'
printf 'LEGACY_APP: UNTOUCHED\n'
printf 'DATA_BACKUP: %s\n' "$BACKUP_FILE"
