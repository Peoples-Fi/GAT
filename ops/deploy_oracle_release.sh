#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

fail() {
    printf 'ORACLE RELEASE REJECTED | %s\n' "$1" >&2
    exit 1
}

SOURCE_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || fail "Ejecutar dentro del clon Git existente."
SOURCE_ROOT="$(cd "$SOURCE_ROOT" && pwd -P)"
[[ "$SOURCE_ROOT" == "/opt/gat/app" ]] || fail "El origen debe ser exactamente /opt/gat/app."
[[ -f "$SOURCE_ROOT/.env" && ! -L "$SOURCE_ROOT/.env" ]] || fail "No existe .env privado en la instalación anterior."
[[ "$(stat -c '%a' "$SOURCE_ROOT/.env")" == "600" ]] || fail "El .env anterior debe tener permisos 600."
[[ "$(stat -c '%U' "$SOURCE_ROOT/.env")" == "$(id -un)" ]] || fail "Ejecutar como propietario del .env anterior."

RELEASES="/opt/gat/releases"
[[ -d "$RELEASES" && ! -L "$RELEASES" && -w "$RELEASES" ]] || fail "Crear /opt/gat/releases con propiedad del usuario del servicio."

git -C "$SOURCE_ROOT" fetch --no-tags origin pull/2/merge
MERGE_SHA="$(git -C "$SOURCE_ROOT" rev-parse --verify 'FETCH_HEAD^{commit}')"
[[ "$MERGE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "No se obtuvo un merge commit válido del PR #2."

RELEASE_ID="${MERGE_SHA:0:12}"
DEST="$RELEASES/$RELEASE_ID"
[[ ! -e "$DEST" && ! -L "$DEST" ]] || fail "El release $RELEASE_ID ya existe; no se sobrescribirá."

TMP="$(mktemp -d "$RELEASES/.gat-release.XXXXXXXX")"
cleanup() {
    if [[ -n "${TMP:-}" && -d "$TMP" ]]; then
        rm -rf -- "$TMP"
    fi
}
trap cleanup EXIT

git -C "$SOURCE_ROOT" archive "$MERGE_SHA" | tar -x -C "$TMP"
cp -- "$SOURCE_ROOT/.env" "$TMP/.env"
chmod 600 "$TMP/.env"
[[ "$(stat -c '%a' "$TMP/.env")" == "600" ]] || fail "No se pudo preservar el modo privado de .env."

mv -- "$TMP" "$DEST"
TMP=""

printf 'ORACLE_RELEASE_ID=%s\n' "$RELEASE_ID"
printf 'ORACLE_MERGE_COMMIT=%s\n' "$MERGE_SHA"
printf 'ORACLE_RELEASE_PATH=%s\n' "$DEST"
printf 'PREVIOUS_WORKTREE_AND_DATA=/opt/gat/app (sin alterar; fetch solo actualiza .git)\n'

bash "$DEST/ops/oracle_paper_smoke.sh"
