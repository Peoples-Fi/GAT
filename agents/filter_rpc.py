class SolanaRPCRequestError(RuntimeError):
    """Error HTTP de Solana RPC con clasificación de reintento."""

    def __init__(
        self,
        message,
        *,
        retryable=False,
        status_code=None,
        retry_after=None,
    ):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after = retry_after


def request_json(method, url, payload=None):
    global _rpc_http_requests
    global _rpc_budget_exhausted
    global _last_rpc_request_time

    is_solana_rpc = (
        isinstance(url, str)
        and bool(SOLANA_RPC)
        and url.rstrip("/") == SOLANA_RPC.rstrip("/")
    )

    if is_solana_rpc:
        if _rpc_http_requests >= RPC_MAX_HTTP_REQUESTS:
            _rpc_budget_exhausted = True
            print(
                "[RPC BUDGET] HTTP request limit reached: "
                f"{_rpc_http_requests}/{RPC_MAX_HTTP_REQUESTS}"
            )
            return None

        _rpc_http_requests += 1

        try:
            from agents.solana_rpc import (
                HeliusMonthlyBudgetError,
                request_with_shared_limit,
            )

            response = request_with_shared_limit(
                requests.request,
                method,
                url,
                json=payload,
                headers={"Accept": "application/json"},
                timeout=TIMEOUT,
                module="filter",
                min_interval_seconds=RPC_MIN_INTERVAL_SECONDS,
            )
        except HeliusMonthlyBudgetError:
            raise SolanaRPCRequestError(
                "Helius monthly credit budget blocked the request",
                retryable=False,
            ) from None
        except requests.RequestException as exc:
            # No incluir exc: puede contener la URL y credenciales.
            raise SolanaRPCRequestError(
                "Solana RPC transport failure",
                retryable=True,
            ) from exc

        status = response.status_code
        if status >= 400:
            from agents.solana_rpc import get_retry_after_seconds

            retry_after = get_retry_after_seconds(response)

            raise SolanaRPCRequestError(
                f"Solana RPC HTTP status {status}",
                retryable=status in {408, 429, 500, 502, 503, 504},
                status_code=status,
                retry_after=retry_after,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise SolanaRPCRequestError(
                "Solana RPC returned invalid JSON",
                retryable=False,
            ) from exc

        if not isinstance(data, dict):
            raise SolanaRPCRequestError(
                "Solana RPC returned a non-object JSON response",
                retryable=False,
            )

        return data

    # RugCheck conserva su política HTTP independiente.
    max_attempts = 4
    retry_status_codes = {429, 500, 502, 503, 504}

    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.request(
                method,
                url,
                json=payload,
                headers={"Accept": "application/json"},
                timeout=TIMEOUT,
            )

            if response.status_code in retry_status_codes:
                if attempt < max_attempts:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        wait_seconds = float(retry_after)
                    except (TypeError, ValueError):
                        wait_seconds = 2 ** attempt

                    wait_seconds = max(0, min(wait_seconds, 30))
                    print(
                        f"[FILTER RETRY] HTTP {response.status_code}. "
                        f"Intento {attempt}/{max_attempts}. "
                        f"Esperando {wait_seconds}s..."
                    )
                    time.sleep(wait_seconds)
                    continue

            response.raise_for_status()
            return response.json()

        except requests.RequestException as exc:
            if attempt < max_attempts:
                wait_seconds = min(2 ** attempt, 30)
                print(
                    "[FILTER RETRY] Error temporal en API externa. "
                    f"Intento {attempt}/{max_attempts}: {exc}"
                )
                time.sleep(wait_seconds)
                continue

            print("[FILTER API ERROR] API externa no disponible.")

        except ValueError:
            print("[FILTER API ERROR] Invalid JSON from external API.")
            return None

    return None


# ============================================================
# RUGCHECK API
# ============================================================

def get_rugcheck_report(mint):

    url = f"{RUGCHECK_URL}/{mint}/report"
    return request_json("GET", url)

def get_rugcheck_insider_graph(mint):

    if not isinstance(mint, str) or not mint.strip():
        return None

    url = (
        f"{RUGCHECK_URL}/{mint.strip()}"
        "/insiders/graph"
    )

    return request_json("GET", url)

# ============================================================
# SOLANA RPC
# ============================================================

def rpc_call(method, params):
    global _last_rpc_errors

    _last_rpc_errors[method] = None

    if not SOLANA_RPC:
        reason = "SOLANA_RPC_URL is not configured in .env"
        _last_rpc_errors[method] = reason
        print(f"[RPC ERROR] {reason}")
        return None

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }

    retryable_messages = (
        "request deprioritized",
        "too many requests",
        "rate limit",
        "rate limited",
        "too many accounts",
        "node is behind",
        "service unavailable",
        "temporarily unavailable",
        "overloaded",
    )

    for attempt in range(1, RPC_MAX_ATTEMPTS + 1):
        try:
            data = request_json(
                "POST",
                SOLANA_RPC,
                payload,
            )

        except SolanaRPCRequestError as exc:
            reason = str(exc)
            _last_rpc_errors[method] = reason

            if exc.retryable and attempt < RPC_MAX_ATTEMPTS:
                if exc.retry_after is not None:
                    wait_seconds = min(exc.retry_after, 30)
                else:
                    wait_seconds = min(
                        2 ** attempt,
                        RPC_MAX_RETRY_WAIT,
                    )

                print(
                    f"[RPC RETRY] {method}: {reason}. "
                    f"Intento {attempt}/{RPC_MAX_ATTEMPTS}. "
                    f"Esperando {wait_seconds}s..."
                )
                time.sleep(wait_seconds)
                continue

            print(f"[RPC ERROR] {method}: {reason}")
            return None

        if _rpc_budget_exhausted:
            reason = (
                "Solana RPC HTTP request budget exhausted: "
                f"{_rpc_http_requests}/{RPC_MAX_HTTP_REQUESTS}"
            )
            _last_rpc_errors[method] = reason
            print(f"[RPC ERROR] {method}: {reason}")
            return None

        if not isinstance(data, dict):
            reason = "No valid JSON-RPC response received"
            _last_rpc_errors[method] = reason
            print(f"[RPC ERROR] {method}: {reason}")
            return None

        error = data.get("error")
        if error:
            if isinstance(error, dict):
                error_code = error.get("code")
                error_message = str(error.get("message", ""))
            else:
                error_code = None
                error_message = str(error)

            reason = (
                f"JSON-RPC error "
                f"(code={error_code}): {error_message}"
            )
            _last_rpc_errors[method] = reason

            normalized_message = error_message.lower()
            retryable = any(
                message in normalized_message
                for message in retryable_messages
            )

            if retryable and attempt < RPC_MAX_ATTEMPTS:
                wait_seconds = min(
                    2 ** attempt,
                    RPC_MAX_RETRY_WAIT,
                )
                print(
                    f"[RPC RETRY] {method}: {reason}. "
                    f"Intento {attempt}/{RPC_MAX_ATTEMPTS}. "
                    f"Esperando {wait_seconds}s..."
                )
                time.sleep(wait_seconds)
                continue

            print(f"[RPC ERROR] {method}: {reason}")
            return None

        if "result" not in data:
            reason = "JSON-RPC response does not contain result"
            _last_rpc_errors[method] = reason
            print(f"[RPC ERROR] {method}: {reason}")
            return None

        _last_rpc_errors[method] = None
        return data["result"]

    reason = "Maximum RPC attempts exceeded"
    _last_rpc_errors[method] = reason
    return None


