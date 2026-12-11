"""Descubrimiento de tokens con Grok X Search / Web Search.

No ejecuta operaciones, no verifica seguridad on-chain y no modifica políticas.
Una única petición por día UTC. Las búsquedas tienen coste variable.
"""

import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from solders.pubkey import Pubkey

from config import settings
from agents.llm.xai_client import (
    XAIResponsesClient,
    build_json_schema_format,
)


MAX_REQUESTS_PER_UTC_DAY = 1

X_SEARCH_POST_USD_PER_1000 = 5.0
X_SEARCH_PROFILE_USD_PER_1000 = 10.0
WEB_SEARCH_USD_PER_1000_CALLS = 5.0

SOURCE_TYPES = {
    "x_search": "GROK_X_SEARCH",
    "web_search": "GROK_WEB_SEARCH",
}

CANDIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "mint": {"type": "string"},
                    "symbol": {"type": "string", "maxLength": 20},
                    "name": {"type": "string", "maxLength": 80},
                    "summary": {"type": "string", "maxLength": 500},
                    "confidence": {
                        "type": "string",
                        "enum": ["low", "medium", "high"],
                    },
                    "evidence_urls": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 5,
                        "items": {"type": "string"},
                    },
                },
                "required": [
                    "mint",
                    "symbol",
                    "name",
                    "summary",
                    "confidence",
                    "evidence_urls",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["candidates"],
    "additionalProperties": False,
}

RESPONSE_FORMAT = build_json_schema_format(
    "gat_grok_scout_candidates",
    CANDIDATE_SCHEMA,
    strict=True,
)


class GrokScoutError(RuntimeError):
    pass


def _utc_now(value=None):
    if value is None:
        return datetime.now(timezone.utc)

    if not isinstance(value, datetime):
        raise ValueError("now debe ser datetime.")

    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc)


def _read_state(path):
    if not path.exists():
        return {"schema_version": 1, "days": {}}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise GrokScoutError(
            "El registro de presupuesto Grok no se puede leer."
        ) from None

    if (
        not isinstance(data, dict)
        or data.get("schema_version") != 1
        or not isinstance(data.get("days"), dict)
    ):
        raise GrokScoutError(
            "El registro de presupuesto Grok tiene un formato inválido."
        )

    return data


def _write_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            os.fchmod(handle.fileno(), 0o600)
            json.dump(
                state,
                handle,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temp_path, path)
        temp_path = None

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


@contextmanager
def _locked_state(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(
        lock_path,
        os.O_CREAT | os.O_RDWR,
        0o600,
    )

    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        state = _read_state(path)
        yield state
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _reserve_daily_request(path, day, source, timestamp):
    with _locked_state(path) as state:
        record = state["days"].get(day, {})
        if not isinstance(record, dict):
            raise GrokScoutError(
                "El registro diario de Grok es inválido."
            )

        count = record.get("requests", 0)
        if (
            not isinstance(count, int)
            or isinstance(count, bool)
            or count < 0
        ):
            raise GrokScoutError(
                "El contador diario de Grok es inválido."
            )

        if count >= MAX_REQUESTS_PER_UTC_DAY:
            return False

        record.update({
            "requests": count + 1,
            "last_source": source,
            "last_attempt_at": timestamp,
            "last_status": "REQUEST_RESERVED",
        })
        state["days"][day] = record

        # Retener solo los últimos 30 días.
        keep_days = sorted(state["days"])[-30:]
        state["days"] = {
            key: state["days"][key]
            for key in keep_days
        }

        _write_state(path, state)

    return True


def _record_outcome(path, day, status, usage=None, cost=None, candidates=0):
    with _locked_state(path) as state:
        record = state["days"].get(day)
        if not isinstance(record, dict):
            raise GrokScoutError(
                "No existe una reserva diaria para registrar el resultado."
            )

        record["last_status"] = status
        record["last_usage"] = usage
        record["last_tool_cost_estimate_usd"] = cost
        record["last_candidates_count"] = candidates
        state["days"][day] = record
        _write_state(path, state)


def _safe_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None

    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return None

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or any(char.isspace() for char in value)
    ):
        return None

    return value.strip()


def _extract_citations(raw):
    citations = set()

    if not isinstance(raw, dict):
        return citations

    raw_citations = raw.get("citations", [])
    if isinstance(raw_citations, list):
        for item in raw_citations:
            url = item if isinstance(item, str) else (
                item.get("url") if isinstance(item, dict) else None
            )
            safe = _safe_url(url)
            if safe:
                citations.add(safe)

    output = raw.get("output", [])
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue

            contents = item.get("content", [])
            if not isinstance(contents, list):
                continue

            for content in contents:
                if not isinstance(content, dict):
                    continue

                annotations = content.get("annotations", [])
                if not isinstance(annotations, list):
                    continue

                for annotation in annotations:
                    if not isinstance(annotation, dict):
                        continue

                    url = annotation.get("url")
                    nested = annotation.get("url_citation")
                    if not url and isinstance(nested, dict):
                        url = nested.get("url")

                    safe = _safe_url(url)
                    if safe:
                        citations.add(safe)

    return citations


def _parse_usage(usage, source):
    if not isinstance(usage, dict):
        return None

    details = usage.get("server_side_tool_usage_details")
    if not isinstance(details, dict):
        return None

    fields = (
        ("x_search_calls", "x_posts_fetched", "x_users_fetched")
        if source == "x_search"
        else ("web_search_calls",)
    )

    parsed = {}

    for field in fields:
        value = details.get(field)
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < 0
        ):
            return None
        parsed[field] = value

    for field in ("input_tokens", "output_tokens", "reasoning_tokens"):
        value = usage.get(field)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            parsed[field] = value

    if source == "x_search":
        cost = (
            parsed["x_posts_fetched"] * X_SEARCH_POST_USD_PER_1000 / 1000
            + parsed["x_users_fetched"] * X_SEARCH_PROFILE_USD_PER_1000 / 1000
        )
    else:
        cost = (
            parsed["web_search_calls"] * WEB_SEARCH_USD_PER_1000_CALLS / 1000
        )

    parsed["tool_cost_estimate_usd"] = round(cost, 6)
    parsed["tool_cost_estimate_excludes_model_tokens"] = True

    return parsed


def _validate_candidates(text, citations, source):
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return []

    if not isinstance(payload, dict):
        return []

    raw_candidates = payload.get("candidates")
    if not isinstance(raw_candidates, list):
        return []

    accepted = {}

    for item in raw_candidates[:10]:
        if not isinstance(item, dict):
            continue

        mint = item.get("mint")
        try:
            if not isinstance(mint, str):
                continue
            mint = mint.strip()
            parsed_mint = Pubkey.from_string(mint)
            if str(parsed_mint) != mint:
                continue
        except (ValueError, TypeError):
            continue

        symbol = item.get("symbol")
        name = item.get("name")
        summary = item.get("summary")
        confidence = item.get("confidence")
        evidence_urls = item.get("evidence_urls")

        if (
            not isinstance(symbol, str)
            or not 1 <= len(symbol.strip()) <= 20
            or not re.fullmatch(r"[A-Za-z0-9.$_-]+", symbol.strip())
            or not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 80
            or not isinstance(summary, str)
            or len(summary.strip()) > 500
            or confidence not in {"low", "medium", "high"}
            or not isinstance(evidence_urls, list)
        ):
            continue

        verified_urls = []
        for url in evidence_urls[:5]:
            safe = _safe_url(url)
            if not safe or safe not in citations:
                continue

            host = urlsplit(safe).hostname.lower()
            if source == "x_search" and not (
                host == "x.com"
                or host.endswith(".x.com")
                or host == "twitter.com"
                or host.endswith(".twitter.com")
            ):
                continue

            if safe not in verified_urls:
                verified_urls.append(safe)

        if not verified_urls:
            continue

        candidate = {
            "mint": mint,
            "symbol": symbol.strip(),
            "name": name.strip(),
            "summary": summary.strip(),
            "confidence": confidence,
            "sources": [SOURCE_TYPES[source]],
            "evidence_urls": verified_urls,
        }

        if mint not in accepted:
            accepted[mint] = candidate
        else:
            existing = accepted[mint]
            existing["evidence_urls"] = sorted(
                set(existing["evidence_urls"] + verified_urls)
            )

    return list(accepted.values())


def _search_prompt(source, utc_day):
    date_text = utc_day.isoformat()

    if source == "x_search":
        source_instruction = (
            "Usa exclusivamente publicaciones de X. "
            "No busques perfiles de usuarios. "
            "No uses imágenes, vídeos ni threads completos."
        )
    else:
        source_instruction = (
            "Usa exclusivamente búsqueda web. "
            "Prioriza fuentes primarias, anuncios de launchpads "
            "y páginas públicas de proyectos."
        )

    return (
        "Eres el agente de descubrimiento de GAT, un sistema de análisis "
        "de tokens Solana. No autorizas operaciones ni verificas seguridad. "
        "Identifica como máximo cinco tokens nuevos o emergentes de Solana "
        "con señales de lanzamiento, actividad o interés recientes. "
        f"Fecha UTC de referencia: {date_text}. "
        f"{source_instruction} "
        "Devuelve únicamente tokens cuya dirección mint aparezca "
        "explícitamente en una fuente citada. No inventes direcciones, "
        "símbolos, fechas, métricas ni enlaces. No confundas direcciones "
        "de pares, wallets o programas con mint addresses. "
        "No recomiendes comprar. Si no hay evidencia suficiente, "
        "devuelve candidates vacío. Incluye las URLs exactas de las citas "
        "que respaldan cada mint. La verificación on-chain posterior "
        "corresponde exclusivamente a FILTER."
    )


class GrokScout:
    def __init__(
        self,
        *,
        client=None,
        enabled=None,
        source=None,
        usage_path=None,
    ):
        self.enabled = (
            settings.GAT_GROK_SCOUT_ENABLED
            if enabled is None
            else enabled
        )
        self.source = (
            settings.GAT_GROK_SCOUT_SOURCE
            if source is None
            else source
        )

        if not isinstance(self.enabled, bool):
            raise ValueError("enabled debe ser booleano.")

        if self.source not in SOURCE_TYPES:
            raise ValueError("source debe ser x_search o web_search.")

        self.client = client
        self.usage_path = Path(
            usage_path
            if usage_path is not None
            else Path(settings.DATA_DIR) / "grok_scout_usage.json"
        )

    def discover(self, *, now=None):
        if not self.enabled:
            return {
                "status": "DISABLED",
                "candidates": [],
                "usage": None,
            }

        if not settings.GAT_LLM_ENABLED or not settings.XAI_API_KEY:
            return {
                "status": "XAI_NOT_CONFIGURED",
                "candidates": [],
                "usage": None,
            }

        current = _utc_now(now)
        day = current.date().isoformat()
        source = self.source

        if self.client is None:
            client = XAIResponsesClient(
                enabled=True,
                api_key=settings.XAI_API_KEY,
                tools_enabled=True,
                store_responses=False,
            )
        else:
            client = self.client

        reserved = _reserve_daily_request(
            self.usage_path,
            day,
            source,
            current.isoformat(),
        )

        if not reserved:
            return {
                "status": "DAILY_BUDGET_EXHAUSTED",
                "candidates": [],
                "usage": None,
            }

        tomorrow = current.date() + timedelta(days=1)
        yesterday = current.date() - timedelta(days=1)

        if source == "x_search":
            tools = [{
                "type": "x_search",
                "from_date": yesterday.isoformat(),
                "to_date": tomorrow.isoformat(),
                "enable_image_understanding": False,
                "enable_video_understanding": False,
            }]
        else:
            tools = [{"type": "web_search"}]

        try:
            response = client.create_response(
                input=_search_prompt(source, current.date()),
                instructions=(
                    "Cumple las instrucciones de descubrimiento. "
                    "No ejecutes acciones externas ni funciones locales."
                ),
                tools=tools,
                max_turns=1,
                parallel_tool_calls=False,
                response_format=RESPONSE_FORMAT,
                store=False,
            )
        except Exception as exc:
            _record_outcome(
                self.usage_path,
                day,
                "REQUEST_ERROR",
                usage={"error_type": type(exc).__name__},
            )
            return {
                "status": "REQUEST_ERROR",
                "candidates": [],
                "usage": None,
                "error_type": type(exc).__name__,
            }

        if not isinstance(response, dict):
            _record_outcome(
                self.usage_path, day, "INVALID_RESPONSE"
            )
            return {
                "status": "INVALID_RESPONSE",
                "candidates": [],
                "usage": None,
            }

        if response.get("function_calls"):
            _record_outcome(
                self.usage_path, day, "UNEXPECTED_FUNCTION_CALL"
            )
            return {
                "status": "UNEXPECTED_FUNCTION_CALL",
                "candidates": [],
                "usage": None,
            }

        usage = _parse_usage(response.get("usage"), source)
        if usage is None:
            _record_outcome(
                self.usage_path, day, "USAGE_UNAVAILABLE"
            )
            return {
                "status": "USAGE_UNAVAILABLE",
                "candidates": [],
                "usage": None,
            }

        calls_key = (
            "x_search_calls" if source == "x_search"
            else "web_search_calls"
        )
        if usage.get(calls_key, 0) < 1:
            _record_outcome(
                self.usage_path,
                day,
                "NO_SEARCH_EXECUTED",
                usage=usage,
                cost=usage["tool_cost_estimate_usd"],
            )
            return {
                "status": "NO_SEARCH_EXECUTED",
                "candidates": [],
                "usage": usage,
            }

        raw = response.get("raw")
        citations = _extract_citations(raw)
        candidates = _validate_candidates(
            response.get("text"),
            citations,
            source,
        )

        _record_outcome(
            self.usage_path,
            day,
            "COMPLETED",
            usage=usage,
            cost=usage["tool_cost_estimate_usd"],
            candidates=len(candidates),
        )

        return {
            "status": "COMPLETED",
            "source": SOURCE_TYPES[source],
            "candidates": candidates,
            "citations": sorted(citations),
            "usage": usage,
        }
