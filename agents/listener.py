"""WebSocket endpoint resolution for the Solana on-chain listener."""

from urllib.parse import urlsplit

from config import settings


class TransientRPCError(RuntimeError):
    """Fallo temporal de transporte o disponibilidad del RPC."""


def _validate_endpoint(url, allowed_schemes, variable_name):
    """Validate an endpoint without exposing its credentials."""
    if not isinstance(url, str) or not url:
        raise ValueError(f"{variable_name} no está configurada.")

    if url != url.strip() or any(ord(char) < 32 for char in url):
        raise ValueError(f"{variable_name} contiene caracteres inválidos.")

    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ValueError(
            f"{variable_name} tiene un formato inválido."
        ) from None

    if parsed.scheme.lower() not in allowed_schemes:
        raise ValueError(
            f"{variable_name} debe utilizar un esquema válido."
        )

    if not hostname:
        raise ValueError(
            f"{variable_name} debe incluir un hostname."
        )

    if port is not None and not 1 <= port <= 65535:
        raise ValueError(
            f"{variable_name} contiene un puerto inválido."
        )

    if parsed.fragment:
        raise ValueError(
            f"{variable_name} no debe contener fragmentos URL."
        )

    return url


def resolve_websocket_endpoint(rpc_url=None, ws_url=None):
    """Return a validated WebSocket URL.

    An explicit SOLANA_WS_URL takes precedence. If it is empty,
    derive the WebSocket scheme from the HTTP RPC endpoint.
    Credentials and query parameters are preserved but never logged.
    """
    configured_ws = (
        settings.SOLANA_WS_URL if ws_url is None else ws_url
    )
    configured_rpc = (
        settings.SOLANA_RPC_URL if rpc_url is None else rpc_url
    )

    if not isinstance(configured_ws, str):
        raise ValueError("SOLANA_WS_URL debe ser texto.")

    configured_ws = configured_ws.strip()

    if configured_ws:
        return _validate_endpoint(
            configured_ws,
            {"ws", "wss"},
            "SOLANA_WS_URL",
        )

    if not isinstance(configured_rpc, str):
        raise ValueError("SOLANA_RPC_URL debe ser texto.")

    configured_rpc = configured_rpc.strip()

    if not configured_rpc:
        raise ValueError(
            "Configura SOLANA_WS_URL o SOLANA_RPC_URL."
        )

    _validate_endpoint(
        configured_rpc,
        {"http", "https"},
        "SOLANA_RPC_URL",
    )

    parsed = urlsplit(configured_rpc)
    websocket_scheme = (
        "wss" if parsed.scheme.lower() == "https" else "ws"
    )
    derived = parsed._replace(scheme=websocket_scheme).geturl()

    return _validate_endpoint(
        derived,
        {"ws", "wss"},
        "SOLANA_WS_URL derivada",
    )


# Solana programs monitored by the on-chain listener.
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
TOKEN_PROGRAMS = (TOKEN_PROGRAM, TOKEN_2022_PROGRAM)


def build_logs_subscribe_request(program_id, request_id, commitment="processed"):
    """Build a logsSubscribe request for exactly one program ID."""
    if program_id not in TOKEN_PROGRAMS:
        raise ValueError("Programa Solana no admitido.")

    if not isinstance(request_id, int) or isinstance(request_id, bool) or request_id < 1:
        raise ValueError("request_id debe ser un entero positivo.")

    if commitment not in {"processed", "confirmed", "finalized"}:
        raise ValueError("Commitment no válido.")

    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "logsSubscribe",
        "params": [
            {"mentions": [program_id]},
            {"commitment": commitment},
        ],
    }


async def iter_log_notifications(
    rpc_url=None,
    ws_url=None,
    commitment="processed",
    open_timeout=10,
):
    """Connect, subscribe to both token programs and yield mint-init events."""
    import json

    from websockets.asyncio.client import connect

    endpoint = resolve_websocket_endpoint(
        rpc_url=rpc_url,
        ws_url=ws_url,
    )

    if commitment not in {"processed", "confirmed", "finalized"}:
        raise ValueError("Commitment no válido.")

    if (
        not isinstance(open_timeout, (int, float))
        or isinstance(open_timeout, bool)
        or open_timeout <= 0
    ):
        raise ValueError("open_timeout debe ser positivo.")

    async with connect(
        endpoint,
        open_timeout=open_timeout,
        ping_interval=20,
        ping_timeout=20,
        max_size=1_048_576,
    ) as websocket:
        for request_id, program_id in enumerate(TOKEN_PROGRAMS, start=1):
            request = build_logs_subscribe_request(
                program_id,
                request_id,
                commitment,
            )
            await websocket.send(json.dumps(request))

        subscription_programs = {}
        pending_notifications = []

        while len(subscription_programs) < len(TOKEN_PROGRAMS):
            raw_message = await websocket.recv()

            try:
                message = json.loads(raw_message)
            except (TypeError, ValueError):
                raise ValueError(
                    "El nodo RPC envió un mensaje JSON inválido."
                ) from None

            if not isinstance(message, dict):
                raise ValueError("El nodo RPC envió un mensaje inesperado.")

            if "id" in message:
                request_id = message["id"]

                if (
                    not isinstance(request_id, int)
                    or isinstance(request_id, bool)
                    or request_id not in (1, 2)
                ):
                    continue

                if "error" in message:
                    raise RuntimeError(
                        f"El nodo RPC rechazó la suscripción {request_id}."
                    )

                if "result" not in message:
                    raise RuntimeError(
                        f"Respuesta incompleta para la suscripción {request_id}."
                    )

                subscription_id = message["result"]
                if (
                    not isinstance(subscription_id, int)
                    or isinstance(subscription_id, bool)
                    or subscription_id < 0
                ):
                    raise RuntimeError(
                        "El nodo RPC devolvió un identificador de suscripción inválido."
                    )

                if subscription_id in subscription_programs:
                    raise RuntimeError(
                        "El nodo RPC reutilizó un identificador de suscripción."
                    )

                subscription_programs[subscription_id] = (
                    TOKEN_PROGRAMS[request_id - 1]
                )
                continue

            if message.get("method") == "logsNotification":
                if len(pending_notifications) >= 100:
                    raise RuntimeError(
                        "Demasiadas notificaciones antes de confirmar las suscripciones."
                    )
                pending_notifications.append(message)

        for message in pending_notifications:
            event = parse_mint_initialization_notification(
                message,
                subscription_programs,
            )
            if event is not None:
                yield event

        while True:
            raw_message = await websocket.recv()

            try:
                message = json.loads(raw_message)
            except (TypeError, ValueError):
                raise ValueError(
                    "El nodo RPC envió un mensaje JSON inválido."
                ) from None

            if not isinstance(message, dict):
                continue

            if message.get("method") == "logsNotification":
                event = parse_mint_initialization_notification(
                    message,
                    subscription_programs,
                )
                if event is not None:
                    yield event


def parse_mint_initialization_notification(message, subscription_programs):
    """Extract a mint initialization event from a logsNotification.

    The instruction must be emitted while the subscribed token program
    is the active program in the invocation stack.
    """
    if not isinstance(message, dict):
        return None

    if message.get("method") != "logsNotification":
        return None

    if not isinstance(subscription_programs, dict):
        return None

    params = message.get("params")
    if not isinstance(params, dict):
        return None

    subscription_id = params.get("subscription")
    program_id = subscription_programs.get(subscription_id)

    if program_id not in TOKEN_PROGRAMS:
        return None

    result = params.get("result")
    if not isinstance(result, dict):
        return None

    context = result.get("context")
    value = result.get("value")

    if not isinstance(context, dict) or not isinstance(value, dict):
        return None

    slot = context.get("slot")
    signature = value.get("signature")
    logs = value.get("logs")

    if (
        not isinstance(slot, int)
        or isinstance(slot, bool)
        or slot < 0
        or not isinstance(signature, str)
        or not signature.strip()
        or not isinstance(logs, list)
        or not all(isinstance(line, str) for line in logs)
    ):
        return None

    if value.get("err") is not None:
        return None

    invocation_stack = []
    detected_instructions = []
    known_launchpads = set(settings.GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS)
    launchpad_create_programs = set()
    event_launchpad_programs = set()

    for line in logs:
        if line.startswith("Program ") and " invoke [" in line:
            invoked_program = line.split(" ", 2)[1]
            invocation_stack.append(invoked_program)
            continue

        if line.startswith("Program ") and (
            line.endswith(" success") or " failed:" in line
        ):
            finished_program = line.split(" ", 2)[1]
            if invocation_stack and invocation_stack[-1] == finished_program:
                invocation_stack.pop()
            continue

        prefix = "Program log: Instruction: "
        if not line.startswith(prefix):
            continue

        if not invocation_stack:
            continue

        instruction = line[len(prefix):].strip()
        active_program = invocation_stack[-1]
        if (
            active_program in known_launchpads
            and instruction in {"Create", "CreateV2"}
        ):
            launchpad_create_programs.add(active_program)

        # Subscribe only to Token Program InitializeMint notifications, but
        # retain verified launchpad Create instructions from parent invocations.
        if active_program != program_id:
            continue

        if instruction in {"InitializeMint", "InitializeMint2"}:
            if instruction not in detected_instructions:
                detected_instructions.append(instruction)
            associated_launchpads = (
                set(invocation_stack) & launchpad_create_programs
            )
            event_launchpad_programs.update(associated_launchpads)

    if not detected_instructions:
        return None

    launchpad_program_id = (
        next(iter(event_launchpad_programs))
        if len(event_launchpad_programs) == 1
        else None
    )
    return {
        "event_type": "MINT_INITIALIZATION",
        "program_id": program_id,
        "signature": signature,
        "slot": slot,
        "instructions": tuple(detected_instructions),
        "launchpad_program_id": launchpad_program_id,
        "launchpad_verified": launchpad_program_id in known_launchpads,
    }


def extract_mint_initializations(event, transaction_result):
    """Extract verified mint addresses from a parsed getTransaction result.

    Returns one event per initialized mint. Returns an empty list when
    the transaction does not match the notification.
    """
    if not isinstance(event, dict) or not isinstance(transaction_result, dict):
        return []

    signature = event.get("signature")
    program_id = event.get("program_id")

    if (
        not isinstance(signature, str)
        or not signature.strip()
        or program_id not in TOKEN_PROGRAMS
    ):
        return []

    transaction = transaction_result.get("transaction")
    meta = transaction_result.get("meta")

    if not isinstance(transaction, dict) or not isinstance(meta, dict):
        return []

    if meta.get("err") is not None:
        return []

    signatures = transaction.get("signatures")
    message = transaction.get("message")

    if (
        not isinstance(signatures, list)
        or signature not in signatures
        or not isinstance(message, dict)
    ):
        return []

    instructions = message.get("instructions")
    if not isinstance(instructions, list):
        return []

    all_instructions = list(instructions)

    inner_groups = meta.get("innerInstructions", [])
    if inner_groups is not None:
        if not isinstance(inner_groups, list):
            return []

        for group in inner_groups:
            if not isinstance(group, dict):
                continue

            inner = group.get("instructions", [])
            if isinstance(inner, list):
                all_instructions.extend(inner)

    results = []
    seen = set()

    for instruction in all_instructions:
        if not isinstance(instruction, dict):
            continue

        if instruction.get("programId") != program_id:
            continue

        parsed = instruction.get("parsed")
        if not isinstance(parsed, dict):
            continue

        instruction_type = parsed.get("type")
        if instruction_type not in {"initializeMint", "initializeMint2"}:
            continue

        info = parsed.get("info")
        if not isinstance(info, dict):
            continue

        mint = info.get("mint")
        if not isinstance(mint, str) or not mint.strip():
            continue

        key = (mint, instruction_type)
        if key in seen:
            continue
        seen.add(key)

        launchpad_program_id = event.get("launchpad_program_id")
        if launchpad_program_id not in settings.GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS:
            launchpad_program_id = None

        creator_address = None
        if launchpad_program_id:
            for launch_instruction in all_instructions:
                if not isinstance(launch_instruction, dict):
                    continue
                if launch_instruction.get("programId") != launchpad_program_id:
                    continue
                launch_parsed = launch_instruction.get("parsed")
                launch_info = (
                    launch_parsed.get("info")
                    if isinstance(launch_parsed, dict)
                    else None
                )
                if not isinstance(launch_info, dict):
                    continue
                if launch_info.get("mint") != mint:
                    continue
                creator = launch_info.get("creator")
                if isinstance(creator, str) and creator.strip():
                    creator_address = creator.strip()
                    break

        results.append({
            "event_type": "MINT_INITIALIZATION",
            "program_id": program_id,
            "launchpad_program_id": launchpad_program_id,
            "launchpad_verified": launchpad_program_id is not None,
            "creator_address": creator_address,
            "signature": signature,
            "slot": transaction_result.get("slot", event.get("slot")),
            "mint": mint,
            "instruction": instruction_type,
            "decimals": info.get("decimals"),
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "commitment": "confirmed",
        })

    return results


def fetch_mint_initializations(event, rpc_url=None, timeout=10):
    """Fetch and decode a mint initialization transaction over HTTP RPC.

    Returns None when the RPC has not indexed the transaction yet.
    Raises a sanitized RuntimeError for transport or RPC failures.
    """
    import requests

    from config import settings

    if not isinstance(event, dict):
        raise ValueError("El evento debe ser un diccionario.")

    signature = event.get("signature")
    program_id = event.get("program_id")

    if not isinstance(signature, str) or not signature.strip():
        raise ValueError("El evento no contiene una firma válida.")

    if program_id not in TOKEN_PROGRAMS:
        raise ValueError("El evento contiene un programa no admitido.")

    endpoint = settings.SOLANA_RPC_URL if rpc_url is None else rpc_url
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ValueError("SOLANA_RPC_URL no está configurada.")

    if (
        not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or timeout <= 0
    ):
        raise ValueError("timeout debe ser positivo.")

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getTransaction",
        "params": [
            signature,
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed",
                "maxSupportedTransactionVersion": 1,
            },
        ],
    }

    try:
        from agents.solana_rpc import request_with_shared_limit

        response = request_with_shared_limit(
            requests.post,
            endpoint.strip(),
            json=payload,
            timeout=timeout,
            module="listener",
            min_interval_seconds=settings.RPC_MIN_INTERVAL_SECONDS,
        )
        response.raise_for_status()
        body = response.json()
    except requests.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in {408, 429} or (
            isinstance(status, int) and 500 <= status <= 599
        ):
            raise TransientRPCError(
                "El servicio RPC está temporalmente no disponible."
            ) from None
        raise RuntimeError(
            "El RPC rechazó la consulta HTTP."
        ) from None
    except (requests.Timeout, requests.ConnectionError):
        raise TransientRPCError(
            "No se pudo establecer comunicación temporal con el RPC."
        ) from None
    except requests.RequestException:
        raise TransientRPCError(
            "Fallo temporal o no clasificado durante la consulta RPC."
        ) from None
    except ValueError:
        raise RuntimeError(
            "El RPC devolvió una respuesta JSON inválida."
        ) from None

    if not isinstance(body, dict):
        raise RuntimeError("El RPC devolvió una respuesta inesperada.")

    if body.get("error") is not None:
        raise RuntimeError("El RPC rechazó la consulta getTransaction.")

    if "result" not in body:
        raise RuntimeError("La respuesta RPC no contiene result.")

    transaction_result = body["result"]

    if transaction_result is None:
        return None

    if not isinstance(transaction_result, dict):
        raise RuntimeError("El RPC devolvió una transacción malformada.")

    return extract_mint_initializations(event, transaction_result)


class MintEventDeduplicator:
    """Bounded in-memory deduplication by transaction signature and program."""

    def __init__(self, max_entries=10000):
        from collections import OrderedDict

        if (
            not isinstance(max_entries, int)
            or isinstance(max_entries, bool)
            or max_entries < 1
        ):
            raise ValueError("max_entries debe ser un entero positivo.")

        self.max_entries = max_entries
        self._seen = OrderedDict()

    def add(self, event):
        """Return True for a new valid event, False for duplicates/invalid data."""
        if not isinstance(event, dict):
            return False

        signature = event.get("signature")
        program_id = event.get("program_id")

        if (
            not isinstance(signature, str)
            or not signature.strip()
            or program_id not in TOKEN_PROGRAMS
        ):
            return False

        key = (signature, program_id)

        if key in self._seen:
            self._seen.move_to_end(key)
            return False

        self._seen[key] = None

        while len(self._seen) > self.max_entries:
            self._seen.popitem(last=False)

        return True

    def __len__(self):
        return len(self._seen)


async def fetch_mint_initializations_with_retry(
    event,
    rpc_url=None,
    timeout=10,
    max_attempts=3,
    initial_delay=0.5,
    fetcher=None,
):
    """Retry temporarily unavailable transactions without blocking the event loop.

    Only a None result is retried. Transport, HTTP and RPC errors propagate.
    Returns None after exhausting attempts.
    """
    import asyncio
    import math

    if (
        not isinstance(max_attempts, int)
        or isinstance(max_attempts, bool)
        or not 1 <= max_attempts <= 10
    ):
        raise ValueError("max_attempts debe estar entre 1 y 10.")

    if (
        not isinstance(initial_delay, (int, float))
        or isinstance(initial_delay, bool)
        or not math.isfinite(initial_delay)
        or initial_delay < 0
    ):
        raise ValueError("initial_delay debe ser un número finito no negativo.")

    operation = fetch_mint_initializations if fetcher is None else fetcher

    if not callable(operation):
        raise ValueError("fetcher debe ser invocable.")

    for attempt in range(max_attempts):
        try:
            result = await asyncio.to_thread(
                operation,
                event,
                rpc_url=rpc_url,
                timeout=timeout,
            )
        except TransientRPCError:
            if attempt + 1 >= max_attempts:
                raise
            await asyncio.sleep(initial_delay * (2 ** attempt))
            continue

        if result is not None:
            return result

        if attempt + 1 < max_attempts:
            await asyncio.sleep(initial_delay * (2 ** attempt))

    return None




async def iter_reconnecting_log_notifications(
    rpc_url=None,
    ws_url=None,
    commitment="processed",
    initial_delay=1.0,
    max_delay=30.0,
    max_attempts=0,
    sleep_func=None,
):
    """Yield mint notifications and reconnect after network disconnections.

    max_attempts=0 means unlimited retries.
    Network errors and normal connection closures trigger reconnection.
    Unexpected programming/data errors are not swallowed.
    """
    import asyncio
    import math
    from websockets.exceptions import WebSocketException

    if (
        isinstance(initial_delay, bool)
        or not isinstance(initial_delay, (int, float))
        or not math.isfinite(initial_delay)
        or initial_delay <= 0
    ):
        raise ValueError("initial_delay debe ser un número positivo.")

    if (
        isinstance(max_delay, bool)
        or not isinstance(max_delay, (int, float))
        or not math.isfinite(max_delay)
        or max_delay < initial_delay
    ):
        raise ValueError("max_delay debe ser >= initial_delay.")

    if (
        not isinstance(max_attempts, int)
        or isinstance(max_attempts, bool)
        or max_attempts < 0
    ):
        raise ValueError("max_attempts debe ser un entero >= 0.")

    if sleep_func is None:
        sleep_func = asyncio.sleep

    if not callable(sleep_func):
        raise ValueError("sleep_func debe ser invocable.")

    consecutive_failures = 0

    while True:
        try:
            async for event in iter_log_notifications(
                rpc_url=rpc_url,
                ws_url=ws_url,
                commitment=commitment,
            ):
                consecutive_failures = 0
                yield event

            # A clean WebSocket closure is still a disconnection.
            # ConnectionError inherits from OSError and uses the same
            # retry counter, exponential backoff and attempt limit.
            raise ConnectionError(
                "El WebSocket cerró la conexión; se intentará reconectar."
            )

        except (WebSocketException, OSError, asyncio.TimeoutError):
            consecutive_failures += 1

            if (
                max_attempts
                and consecutive_failures > max_attempts
            ):
                raise

            # Cap the exponent before evaluating it. Applying min() after
            # exponentiation is unsafe: repeated 429s can overflow first.
            exponent = consecutive_failures - 1
            max_exponent = math.ceil(
                math.log2(max_delay) - math.log2(initial_delay)
            )
            if exponent >= max_exponent:
                delay = max_delay
            else:
                delay = initial_delay * (2 ** exponent)

            await sleep_func(delay)


async def run_listener(
    on_mint,
    rpc_url=None,
    ws_url=None,
    commitment="processed",
    queue_size=500,
    worker_count=4,
    max_attempts=3,
    retry_delay=0.5,
    timeout=10,
    deduplicator=None,
    reconnect_initial_delay=1.0,
    reconnect_max_delay=30.0,
    max_reconnect_attempts=0,
):
    """Run the listener producer and bounded asynchronous RPC workers.

    The WebSocket producer only validates/deduplicates events and places
    them into a bounded queue. Workers independently resolve mint details.
    The callback receives each resolved mint record.

    Queue backpressure is intentional: events are not silently discarded
    when workers temporarily fall behind.
    """
    import asyncio
    import inspect

    if not callable(on_mint):
        raise ValueError("on_mint debe ser una función.")

    if (
        not isinstance(queue_size, int)
        or isinstance(queue_size, bool)
        or queue_size < 1
    ):
        raise ValueError("queue_size debe ser un entero positivo.")

    if (
        not isinstance(worker_count, int)
        or isinstance(worker_count, bool)
        or not 1 <= worker_count <= 32
    ):
        raise ValueError("worker_count debe estar entre 1 y 32.")

    if deduplicator is None:
        deduplicator = MintEventDeduplicator()

    if not isinstance(deduplicator, MintEventDeduplicator):
        raise ValueError("deduplicator debe ser MintEventDeduplicator.")

    queue = asyncio.Queue(maxsize=queue_size)
    sentinel = object()

    stats = {
        "received": 0,
        "queued": 0,
        "duplicates": 0,
        "resolved": 0,
        "unavailable": 0,
        "mint_records": 0,
        "workers": worker_count,
    }

    async def producer():
        completed_normally = False

        try:
            async for event in iter_reconnecting_log_notifications(
                rpc_url=rpc_url,
                ws_url=ws_url,
                commitment=commitment,
                initial_delay=reconnect_initial_delay,
                max_delay=reconnect_max_delay,
                max_attempts=max_reconnect_attempts,
            ):
                stats["received"] += 1

                if not deduplicator.add(event):
                    stats["duplicates"] += 1
                    continue

                # Bounded backpressure: do not silently drop events.
                await queue.put(event)
                stats["queued"] += 1

            completed_normally = True

        finally:
            # Only normal exhaustion uses FIFO sentinels.
            # During cancellation or failure, TaskGroup stops the workers.
            if completed_normally:
                for _ in range(worker_count):
                    await queue.put(sentinel)

    async def worker():
        while True:
            event = await queue.get()

            try:
                if event is sentinel:
                    return

                try:
                    records = await fetch_mint_initializations_with_retry(
                        event,
                        rpc_url=rpc_url,
                        timeout=timeout,
                        max_attempts=max_attempts,
                        initial_delay=retry_delay,
                    )
                except TransientRPCError:
                    stats["unavailable"] += 1
                    continue

                if records is None:
                    stats["unavailable"] += 1
                    continue

                stats["resolved"] += 1

                for record in records:
                    result = on_mint(record)

                    if inspect.isawaitable(result):
                        await result

                    stats["mint_records"] += 1

            finally:
                queue.task_done()

    async with asyncio.TaskGroup() as group:
        group.create_task(producer(), name="gat-listener-producer")

        for index in range(worker_count):
            group.create_task(
                worker(),
                name=f"gat-listener-worker-{index + 1}",
            )

    return stats
