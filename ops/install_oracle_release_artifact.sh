#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

fail() {
    printf 'ORACLE ARTIFACT INSTALL REJECTED | %s\n' "$1" >&2
    exit 1
}

ARTIFACT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
ARCHIVE="$ARTIFACT_DIR/gat-oracle-release.tar.gz"
SOURCE_ROOT="/opt/gat/app"
RELEASES="/opt/gat/releases"

[[ "$(id -un)" == "ubuntu" ]] || fail "Ejecutar como usuario ubuntu."
[[ -d "$SOURCE_ROOT" && ! -L "$SOURCE_ROOT" ]] || fail "No existe /opt/gat/app como directorio regular."
[[ -f "$SOURCE_ROOT/.env" && ! -L "$SOURCE_ROOT/.env" ]] || fail "Falta .env regular en /opt/gat/app."
[[ "$(stat -c '%U' "$SOURCE_ROOT/.env")" == "ubuntu" ]] || fail ".env debe pertenecer a ubuntu."
[[ "$(stat -c '%a' "$SOURCE_ROOT/.env")" == "600" ]] || fail ".env debe tener permisos 600."
[[ -f "$ARCHIVE" && ! -L "$ARCHIVE" ]] || fail "Falta gat-oracle-release.tar.gz junto al instalador."
command -v python3.12 >/dev/null 2>&1 || fail "No se encontró Python 3.12."
command -v tar >/dev/null 2>&1 || fail "No se encontró tar."

# Validate archive paths, member types, size and embedded commit before extraction.
RELEASE_SHA="$(python3.12 - "$ARCHIVE" <<'PY'
import re
import sys
import tarfile
from pathlib import PurePosixPath

archive = sys.argv[1]
required = {"RELEASE_SHA", "ops/oracle_paper_smoke.sh", "requirements.txt"}
seen = set()
total_size = 0

try:
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle.getmembers():
            raw = member.name
            if not isinstance(raw, str) or "\\" in raw:
                raise ValueError("ruta de archivo inválida")
            normalized = raw.removeprefix("./")
            if normalized in ("", "."):
                if member.isdir():
                    continue
                raise ValueError("entrada raíz no válida en el archivo")
            path = PurePosixPath(normalized)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("ruta insegura en el archivo")
            if normalized in seen:
                raise ValueError("ruta duplicada en el archivo")
            seen.add(normalized)
            if not (member.isfile() or member.isdir()):
                raise ValueError("el archivo contiene enlaces o tipos especiales")
            if member.isfile():
                total_size += member.size
                if member.size < 0 or total_size > 300 * 1024 * 1024:
                    raise ValueError("el paquete supera el límite de 300 MiB")

        if not required.issubset(seen):
            raise ValueError("faltan componentes requeridos en el paquete")
        sha_member = next(
            (m for m in bundle.getmembers()
             if m.name.removeprefix("./") == "RELEASE_SHA"),
            None,
        )
        if sha_member is None or not sha_member.isfile():
            raise ValueError("falta RELEASE_SHA")
        raw_sha = bundle.extractfile(sha_member).read(128).decode("ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{40}", raw_sha):
            raise ValueError("RELEASE_SHA inválido")
        print(raw_sha)
except Exception as exc:
    raise SystemExit(f"PACKAGE VALIDATION FAILED: {type(exc).__name__}: {exc}")
PY
)" || fail "No se pudo validar el paquete."
[[ "$RELEASE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "SHA de release inválido."

[[ "$(uname -m)" == "aarch64" ]] || fail "La arquitectura Oracle debe ser aarch64."
mkdir -p "$RELEASES"
[[ ! -L "$RELEASES" && -d "$RELEASES" && -w "$RELEASES" ]] || fail "/opt/gat/releases no es un directorio escribible seguro."

RELEASE_ID="${RELEASE_SHA:0:12}"
DEST="$RELEASES/$RELEASE_ID"
[[ ! -e "$DEST" && ! -L "$DEST" ]] || fail "El release $RELEASE_ID ya existe; no se sobrescribirá."

TMP="$(mktemp -d "$RELEASES/.gat-release.XXXXXXXX")"
cleanup() {
    if [[ -n "${TMP:-}" && -d "$TMP" ]]; then
        rm -rf -- "$TMP"
    fi
}
trap cleanup EXIT

tar --no-same-owner -xzf "$ARCHIVE" -C "$TMP"
[[ "$(cat "$TMP/RELEASE_SHA")" == "$RELEASE_SHA" ]] || fail "SHA extraído no coincide."
cp -- "$SOURCE_ROOT/.env" "$TMP/.env"
chmod 600 "$TMP/.env"
[[ "$(stat -c '%a' "$TMP/.env")" == "600" ]] || fail "No se preservó el modo privado de .env."

mv -- "$TMP" "$DEST"
TMP=""

printf 'ORACLE_RELEASE_ID=%s\n' "$RELEASE_ID"
printf 'ORACLE_RELEASE_SHA=%s\n' "$RELEASE_SHA"
printf 'ORACLE_RELEASE_PATH=%s\n' "$DEST"
printf 'PREVIOUS_WORKTREE_AND_DATA=/opt/gat/app (sin alterar)\n'

bash "$DEST/ops/oracle_paper_smoke.sh"
