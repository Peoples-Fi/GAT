import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

FILES = {
    "SCOUT": DATA_DIR / "scout_candidates.json",
    "FILTER": DATA_DIR / "filter_results.json",
    "ANALYST": DATA_DIR / "analyst_results.json",
    "RISK": DATA_DIR / "risk_results.json",
    "EXECUTOR": DATA_DIR / "execution_results.json",
}

HISTORY_FILE = DATA_DIR / "gat_history.jsonl"


st.set_page_config(
    page_title="GAT Dashboard",
    page_icon="📊",
    layout="wide",
)


def load_json(path):
    if not path.exists():
        return None

    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except (json.JSONDecodeError, OSError):
        return None


def load_history():
    if not HISTORY_FILE.exists():
        return []

    records = []

    try:
        with HISTORY_FILE.open("r", encoding="utf-8") as file:
            for line in file:
                if line.strip():
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except OSError:
        return []

    return records


def record_count(data):
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        return 1
    return 0


def format_timestamp(value):
    if not value:
        return "No disponible"

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.strftime("%Y-%m-%d %H:%M:%S %Z")
    except (ValueError, TypeError):
        return str(value)


st.title("GAT — Grok Autonomous Trader")
st.caption("Panel de monitoreo del análisis de tokens Solana")

st.warning(
    "MODO DE SEGURIDAD: SECURITY ANALYSIS ONLY — "
    "Trading execution: DISABLED. "
    "Este dashboard es exclusivamente de lectura."
)

st.divider()

# Cargar resultados
data = {name: load_json(path) for name, path in FILES.items()}
history = load_history()

# Última ejecución registrada
latest_run = history[-1] if history else {}

st.subheader("Resumen de la última ejecución")

if latest_run:
    st.write(
        "**Fecha:**",
        format_timestamp(latest_run.get("timestamp")),
    )
    st.write(
        "**Pipeline:**",
        latest_run.get("pipeline", "No disponible"),
    )
else:
    st.info("Todavía no hay ejecuciones registradas en el historial.")

columns = st.columns(5)

for column, name in zip(columns, FILES):
    with column:
        st.metric(
            label=name,
            value=record_count(data[name]),
        )

st.divider()

# Seguridad de ejecución
st.subheader("Estado de seguridad")

security_columns = st.columns(3)

with security_columns[0]:
    st.metric("Trading real", "DESHABILITADO")

with security_columns[1]:
    st.metric(
        "Órdenes enviadas",
        latest_run.get("orders_submitted", 0),
    )

with security_columns[2]:
    live_enabled = latest_run.get("live_trading_enabled", False)
    st.metric(
        "Live trading",
        "ACTIVO" if live_enabled else "INACTIVO",
    )

if live_enabled:
    st.error("El historial indica que live trading estaba habilitado.")
else:
    st.success("El historial confirma que no se habilitó el trading real.")

st.divider()

# Estado de archivos
st.subheader("Estado de los archivos")

status_rows = []

for name, path in FILES.items():
    exists = path.exists()
    modified = (
        datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if exists
        else None
    )

    status_rows.append({
        "Agente": name,
        "Archivo": path.name,
        "Existe": "Sí" if exists else "No",
        "Registros": record_count(data[name]),
        "Última modificación UTC": (
            modified.strftime("%Y-%m-%d %H:%M:%S")
            if modified else "No disponible"
        ),
        "Estado": (
            "JSON inválido"
            if exists and data[name] is None
            else "OK" if exists else "FALTA"
        ),
    })

st.dataframe(
    pd.DataFrame(status_rows),
    use_container_width=True,
    hide_index=True,
)

# Historial de agentes
st.subheader("Último estado por agente")

agents = latest_run.get("agents", [])

if agents:
    st.dataframe(
        pd.DataFrame(agents),
        use_container_width=True,
        hide_index=True,
    )
else:
    st.info("No hay estados de agentes en el último registro.")

st.divider()

# Resultados individuales
st.subheader("Resultados de los agentes")

for name, result in data.items():
    with st.expander(f"{name} — {record_count(result)} registros"):
        if result is None:
            st.error("Archivo ausente o JSON inválido.")
        elif isinstance(result, list) and result:
            st.dataframe(
                pd.json_normalize(result),
                use_container_width=True,
                hide_index=True,
            )
            st.json(result)
        elif result:
            st.json(result)
        else:
            st.info("No hay registros disponibles.")

# Historial completo
with st.expander("Historial de ejecuciones"):
    if history:
        st.dataframe(
            pd.DataFrame(history),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No hay historial disponible.")

st.caption(
    "GAT Dashboard v1.0 | Solo lectura | "
    "No envía órdenes ni ejecuta operaciones."
)
