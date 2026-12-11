import html
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st


# ============================================================
# GAT DASHBOARD — PASTEL EDITION
# Solo lectura. No ejecuta operaciones ni modifica el estado.
# ============================================================

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SERVICE = "gat-paper-7days.service"

FILES = {
    "SCOUT": DATA / "scout_candidates.json",
    "FILTER": DATA / "filter_results.json",
    "ANALYST": DATA / "analyst_results.json",
    "RISK": DATA / "risk_results.json",
    "EXECUTOR": DATA / "execution_results.json",
    "PAPER_STATE": DATA / "paper_trading_state.json",
    "PAPER_RESULTS": DATA / "paper_trading_results.json",
    "SESSION": DATA / "paper_session_progress.json",
}

HISTORY = DATA / "gat_history.jsonl"

AGENT_ORDER = [
    "SCOUT", "FILTER", "ANALYST", "RISK",
    "EXECUTOR", "PAPER_TRADER", "LOGGER",
]


st.set_page_config(
    page_title="GAT | Control Center",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ============================================================
# VISUAL SYSTEM
# ============================================================

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@400;500;600;700;800&display=swap');

:root {
    --gat-bg: #F5F4F0;
    --gat-surface: #FFFFFF;
    --gat-surface-blue: #EDF3F7;
    --gat-blue: #DCE8F0;
    --gat-blue-strong: #A9C2D2;
    --gat-celeste: #D8EAF0;
    --gat-beige: #EAE3D8;
    --gat-line: #E5E8E8;
    --gat-text: #344B5C;
    --gat-muted: #8796A1;
    --gat-green: #779989;
    --gat-red: #C68D88;
    --gat-amber: #C5A978;
}

html, body, [class*="css"] {
    font-family: 'DM Sans', sans-serif;
}

.stApp {
    background:
        radial-gradient(ellipse at 10% 0%, #E8F0F5 0%, transparent 34%),
        linear-gradient(135deg, #F5F4F0 0%, #F3F4F2 55%, #F0F3F3 100%);
    color: var(--gat-text);
}

[data-testid="stHeader"] {
    background: rgba(245, 244, 240, 0.84);
}

[data-testid="stMainBlockContainer"] {
    padding-top: 1.7rem;
    padding-bottom: 3rem;
    max-width: 1580px;
}

[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #EAF0F4 0%, #EEF1F1 62%, #F0ECE5 100%);
    border-right: 1px solid #DDE5E9;
}

[data-testid="stSidebar"] > div:first-child {
    padding-top: 1.4rem;
}

[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p {
    color: #627687;
}

[data-testid="stSidebar"] label {
    color: #536B7D !important;
    font-weight: 600 !important;
}

[data-testid="stSidebar"] [role="radiogroup"] {
    gap: 0.35rem;
}

[data-testid="stSidebar"] [role="radio"] {
    border-radius: 11px;
    padding: 0.55rem 0.65rem;
}

[data-testid="stSidebar"] [role="radio"]:hover {
    background: rgba(255,255,255,0.60);
}

h1, h2, h3 {
    color: #344B5C !important;
    font-family: 'Manrope', sans-serif !important;
    letter-spacing: -0.035em;
}

h1 { font-weight: 800 !important; }
h2, h3 { font-weight: 700 !important; }

p, label, span {
    color: inherit;
}

.gat-brand {
    display: flex;
    align-items: center;
    gap: 12px;
    margin: 0 0 1.5rem 0;
}

.gat-symbol {
    width: 43px;
    height: 43px;
    display: flex;
    align-items: center;
    justify-content: center;
    border-radius: 14px;
    background: linear-gradient(145deg, #D6E5EE, #EDF1F2);
    color: #58758B;
    border: 1px solid #D2E0E7;
    font-size: 23px;
    font-weight: 800;
}

.gat-brand-name {
    color: #344B5C;
    font-family: 'Manrope', sans-serif;
    font-size: 20px;
    font-weight: 800;
    line-height: 1.1;
}

.gat-brand-caption {
    color: #8A9AA5;
    font-size: 10px;
    letter-spacing: 0.16em;
    margin-top: 4px;
}

.gat-hero {
    background: linear-gradient(112deg, #E5EDF3 0%, #EDF1EF 58%, #F0EAE0 100%);
    border: 1px solid #DCE5E8;
    border-radius: 22px;
    padding: 25px 28px;
    margin: 0 0 20px 0;
    position: relative;
    overflow: hidden;
    animation: fadeUp .55s ease both;
}

.gat-hero:after {
    content: "";
    position: absolute;
    right: -55px;
    top: -105px;
    width: 270px;
    height: 270px;
    border-radius: 50%;
    border: 1px solid rgba(123,156,174,0.18);
    box-shadow:
        0 0 0 24px rgba(123,156,174,0.045),
        0 0 0 50px rgba(123,156,174,0.035);
}

.gat-eyebrow {
    color: #8195A3;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.18em;
    text-transform: uppercase;
}

.gat-hero-title {
    font-family: 'Manrope', sans-serif;
    color: #344B5C;
    font-size: clamp(25px, 3vw, 36px);
    font-weight: 800;
    letter-spacing: -0.055em;
    margin: 5px 0;
}

.gat-hero-sub {
    font-size: 13px;
    color: #718493;
}

.gat-pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    border-radius: 50px;
    padding: 7px 12px;
    background: rgba(255,255,255,.68);
    border: 1px solid rgba(143,169,183,.27);
    color: #58758B;
    font-size: 11px;
    font-weight: 700;
    white-space: nowrap;
}

.gat-dot {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #81A997;
}

.gat-dot.running {
    animation: softPulse 1.8s ease-in-out infinite;
}

.gat-card {
    background: rgba(255,255,255,.88);
    border: 1px solid #E6E9E8;
    border-radius: 17px;
    padding: 17px 18px;
    min-height: 112px;
    box-shadow: 0 5px 18px rgba(56,77,91,.035);
    animation: fadeUp .45s ease both;
    transition: transform .22s ease, box-shadow .22s ease;
}

.gat-card:hover {
    transform: translateY(-2px);
    box-shadow: 0 10px 25px rgba(56,77,91,.075);
}

.gat-card-label {
    color: #8A99A3;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: .12em;
    text-transform: uppercase;
}

.gat-card-value {
    font-family: 'Manrope', sans-serif;
    color: #385366;
    font-size: clamp(23px, 2.2vw, 29px);
    line-height: 1.35;
    font-weight: 800;
    letter-spacing: -.045em;
    margin-top: 8px;
}

.gat-card-sub {
    color: #9AA6AD;
    font-size: 11px;
    margin-top: 3px;
}

.gat-section {
    color: #60798B;
    font-family: 'Manrope', sans-serif;
    font-size: 16px;
    font-weight: 800;
    margin: 23px 0 11px 0;
}

.gat-panel {
    background: rgba(255,255,255,.84);
    border: 1px solid #E4E9E9;
    border-radius: 18px;
    padding: 17px 19px;
    box-shadow: 0 5px 18px rgba(56,77,91,.025);
}

.gat-panel-title {
    color: #536D80;
    font-size: 13px;
    font-weight: 700;
    margin-bottom: 4px;
}

.gat-panel-sub {
    color: #99A5AC;
    font-size: 11px;
}

.gat-agent-flow {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-top: 17px;
}

.gat-agent {
    flex: 1 1 95px;
    min-width: 85px;
    background: #F6F8F8;
    border: 1px solid #E6EBEB;
    border-radius: 13px;
    padding: 12px 8px;
    text-align: center;
    transition: all .25s ease;
}

.gat-agent:hover {
    background: #EDF3F6;
    border-color: #D2E0E8;
    transform: translateY(-2px);
}

.gat-agent.done {
    background: #EEF4F1;
    border-color: #D8E6DE;
}

.gat-agent.running {
    background: #EAF2F6;
    border-color: #C7DCE8;
    animation: agentPulse 2.4s ease-in-out infinite;
}

.gat-agent.error {
    background: #F8EFED;
    border-color: #EAD7D3;
}

.gat-agent-name {
    color: #587184;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: .045em;
}

.gat-agent-state {
    color: #97A4AA;
    font-size: 9px;
    margin-top: 5px;
}

.gat-flow-arrow {
    color: #B2C3CC;
    font-size: 14px;
}

.gat-security {
    background: #EEF3F5;
    border: 1px solid #D9E4E9;
    border-radius: 13px;
    padding: 12px 15px;
    color: #60798B;
    font-size: 12px;
}

.gat-warning {
    background: #F5F0E8;
    border: 1px solid #E7DDCD;
    border-radius: 13px;
    padding: 12px 15px;
    color: #927C5E;
    font-size: 12px;
}

.gat-danger {
    background: #F7EEEC;
    border: 1px solid #EAD9D5;
    border-radius: 13px;
    padding: 12px 15px;
    color: #A77772;
    font-size: 12px;
}

.gat-footer {
    color: #A3ADB1;
    font-size: 10px;
    text-align: center;
    padding: 25px 0 4px 0;
}

[data-testid="stMetric"] {
    background: #FFFFFF;
    border: 1px solid #E5E9E8;
    border-radius: 15px;
    padding: 14px 17px;
}

[data-testid="stMetricLabel"] {
    color: #8295A1;
}

[data-testid="stMetricValue"] {
    color: #405D70;
    font-family: 'Manrope', sans-serif;
}

[data-testid="stDataFrame"] {
    border: 1px solid #E5E9E8;
    border-radius: 13px;
    overflow: hidden;
}

.stTabs [data-baseweb="tab-list"] {
    background: #EAF0F3;
    border-radius: 12px;
    gap: 5px;
    padding: 5px;
}

.stTabs [data-baseweb="tab"] {
    color: #718694;
    border-radius: 9px;
}

.stTabs [aria-selected="true"] {
    background: #FFFFFF !important;
    color: #405D70 !important;
}

div[data-testid="stExpander"] {
    background: rgba(255,255,255,.72);
    border: 1px solid #E4E9E8;
    border-radius: 13px;
}

hr {
    border-color: #E4E8E8 !important;
}

@keyframes fadeUp {
    from { opacity: 0; transform: translateY(8px); }
    to   { opacity: 1; transform: translateY(0); }
}

@keyframes softPulse {
    0%, 100% { opacity: 1; box-shadow: 0 0 0 0 rgba(129,169,151,.25); }
    50% { opacity: .68; box-shadow: 0 0 0 5px rgba(129,169,151,0); }
}

@keyframes agentPulse {
    0%, 100% { box-shadow: 0 0 0 0 rgba(139,172,190,.12); }
    50% { box-shadow: 0 0 0 5px rgba(139,172,190,0); }
}

@media (prefers-reduced-motion: reduce) {
    *, *:before, *:after {
        animation-duration: .01ms !important;
        transition-duration: .01ms !important;
    }
}

@media (max-width: 700px) {
    [data-testid="stMainBlockContainer"] {
        padding-left: 1rem;
        padding-right: 1rem;
    }
    .gat-hero { padding: 19px; }
}
</style>
""", unsafe_allow_html=True)


# ============================================================
# DATA ACCESS — READ ONLY
# ============================================================

def read_json(path):
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None


def read_history():
    records = []
    if not HISTORY.exists():
        return records

    try:
        with HISTORY.open("r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        records.append(item)
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []

    return records


def load_all():
    return {name: read_json(path) for name, path in FILES.items()}


def as_list(value):
    return value if isinstance(value, list) else []


def as_dict(value):
    return value if isinstance(value, dict) else {}


def num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def money(value):
    return f"${num(value):,.2f}"


def compact_money(value):
    value = num(value)
    if abs(value) >= 1_000_000:
        return f"${value / 1_000_000:.2f}M"
    if abs(value) >= 1_000:
        return f"${value / 1_000:.1f}K"
    return f"${value:,.2f}"


def parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def time_label(value):
    parsed = parse_time(value)
    if not parsed:
        return "No disponible"
    return parsed.strftime("%d %b %Y · %H:%M:%S UTC")


def age_label(value):
    parsed = parse_time(value)
    if not parsed:
        return "Sin marca temporal"
    seconds = max(0, (datetime.now(timezone.utc) - parsed).total_seconds())
    if seconds < 60:
        return f"Hace {int(seconds)} s"
    if seconds < 3600:
        return f"Hace {int(seconds // 60)} min"
    if seconds < 86400:
        return f"Hace {seconds / 3600:.1f} h"
    return f"Hace {seconds / 86400:.1f} días"


def esc(value):
    return html.escape(str(value if value is not None else "—"))


def record_count(value):
    if isinstance(value, list):
        return len(value)
    if isinstance(value, dict):
        return len(value)
    return 0


def service_status():
    try:
        result = subprocess.run(
            [
                "systemctl", "show", SERVICE,
                "--property=ActiveState",
                "--property=SubState",
                "--property=MainPID",
                "--property=NRestarts",
                "--property=ExecMainStatus",
                "--no-pager",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        values = {}
        for line in result.stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value
        if result.returncode != 0 or not values:
            return {"known": False}
        return {
            "known": True,
            "active": values.get("ActiveState") == "active"
                      and values.get("SubState") == "running",
            "active_state": values.get("ActiveState", "unknown"),
            "sub_state": values.get("SubState", "unknown"),
            "pid": values.get("MainPID", "0"),
            "restarts": values.get("NRestarts", "—"),
            "exit_status": values.get("ExecMainStatus", "—"),
        }
    except (OSError, subprocess.TimeoutExpired):
        return {"known": False}


def file_status():
    rows = []
    for name, path in FILES.items():
        exists = path.is_file()
        modified = None
        if exists:
            try:
                modified = datetime.fromtimestamp(
                    path.stat().st_mtime, timezone.utc
                )
            except OSError:
                pass
        payload = read_json(path) if exists else None
        rows.append({
            "Fuente": name,
            "Archivo": path.name,
            "Disponible": "Sí" if exists else "No",
            "Registros / campos": record_count(payload) if payload is not None else 0,
            "Actualizado UTC": (
                modified.strftime("%Y-%m-%d %H:%M:%S")
                if modified else "—"
            ),
            "Lectura": (
                "JSON inválido" if exists and payload is None
                else "OK" if exists else "Falta"
            ),
        })
    return rows


def session_progress(session):
    session = as_dict(session)
    active = as_dict(session.get("active_run"))
    target = num(session.get("target_seconds"))
    completed = num(session.get("completed_seconds"))
    active_elapsed = num(active.get("elapsed_seconds"))
    total = min(target, completed + active_elapsed) if target > 0 else 0
    pct = (total / target * 100) if target > 0 else 0
    return total, target, max(0, min(100, pct))


def build_agent_map(latest):
    agents = as_list(as_dict(latest).get("agents"))
    return {
        str(item.get("agent", "")).upper(): item
        for item in agents
        if isinstance(item, dict) and item.get("agent")
    }


# ============================================================
# UI COMPONENTS
# ============================================================

def metric_card(label, value, sub="", tone="blue"):
    accents = {
        "blue": "#9FBACB",
        "green": "#A7C3B3",
        "beige": "#C9BCA9",
        "celeste": "#A7C9D4",
        "slate": "#AAB8C1",
        "red": "#CDA29D",
    }
    accent = accents.get(tone, accents["blue"])
    st.markdown(f"""
    <div class="gat-card" style="border-top:3px solid {accent};">
      <div class="gat-card-label">{esc(label)}</div>
      <div class="gat-card-value">{esc(value)}</div>
      <div class="gat-card-sub">{esc(sub)}</div>
    </div>
    """, unsafe_allow_html=True)


def section_title(title, subtitle=None):
    st.markdown(f'<div class="gat-section">{esc(title)}</div>', unsafe_allow_html=True)
    if subtitle:
        st.caption(subtitle)


def agent_flow(latest, service):
    agent_map = build_agent_map(latest)
    items = []

    for name in AGENT_ORDER:
        record = agent_map.get(name, {})
        raw_status = str(record.get("status", "SIN REGISTRO")).upper()

        if raw_status in {"OK", "SUCCESS", "COMPLETED", "DONE"}:
            css = "done"
            label = "Completado"
        elif raw_status in {"RUNNING", "ACTIVE", "IN_PROGRESS"}:
            css = "running"
            label = "En ejecución"
        elif raw_status in {"ERROR", "FAILED", "FAILURE"}:
            css = "error"
            label = "Error"
        else:
            css = ""
            label = "Sin registro"

        count = record.get("record_count")
        suffix = f" · {count} registros" if count is not None else ""

        items.append(
            f'<div class="gat-agent {css}">'
            f'<div class="gat-agent-name">{esc(name)}</div>'
            f'<div class="gat-agent-state">{esc(label + suffix)}</div>'
            f'</div>'
        )

    flow = '<div class="gat-agent-flow">'.join([])  # stable empty initializer
    flow = '<div class="gat-agent-flow">' + '<span class="gat-flow-arrow">→</span>'.join(items) + '</div>'

    if service.get("active"):
        description = "Servicio activo · estados de agentes tomados del último ciclo guardado"
    else:
        description = "Estados históricos del último ciclo disponible"

    st.markdown(f"""
    <div class="gat-panel">
      <div class="gat-panel-title">Flujo de agentes</div>
      <div class="gat-panel-sub">{esc(description)}</div>
      {flow}
    </div>
    """, unsafe_allow_html=True)


def paper_chart(state):
    history = as_list(as_dict(state).get("equity_history"))
    if not history:
        st.info("Aún no hay puntos de historial de equity.")
        return

    df = pd.DataFrame(history)
    if "timestamp" not in df or "equity" not in df:
        st.warning("El historial no contiene timestamp y equity.")
        return

    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    df["equity"] = pd.to_numeric(df["equity"], errors="coerce")
    df = df.dropna(subset=["timestamp", "equity"]).sort_values("timestamp")

    if df.empty:
        st.info("No hay puntos válidos para graficar.")
        return

    chart = df.set_index("timestamp")[["equity"]]
    st.line_chart(chart, height=285, use_container_width=True)
    st.caption(
        f"{len(df)} observaciones · desde "
        f"{df['timestamp'].iloc[0].strftime('%Y-%m-%d %H:%M UTC')} "
        f"hasta {df['timestamp'].iloc[-1].strftime('%Y-%m-%d %H:%M UTC')}"
    )


def candidate_table(candidates):
    rows = []
    for item in as_list(candidates):
        if not isinstance(item, dict):
            continue
        rows.append({
            "Token": item.get("symbol", "—"),
            "Estrategia": item.get("strategy", "—"),
            "Score SCOUT": item.get("score"),
            "Precio observado": item.get("price_usd"),
            "Liquidez": item.get("liquidity"),
            "Volumen 1H": item.get("volume_1h"),
            "Market cap": item.get("market_cap"),
            "Edad (h)": item.get("age_hours"),
            "Hora del precio": item.get("price_observed_at", "—"),
        })

    if rows:
        st.dataframe(
            pd.DataFrame(rows),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("SCOUT no tiene candidatos disponibles en este momento.")


def render_hero(service, paper):
    if not service.get("known"):
        status_text, dot, sub = "No verificado", "", "No se pudo consultar systemd"
    elif service.get("active"):
        status_text, dot, sub = "En ejecución", "running", "Servicio PAPER activo"
    else:
        status_text, dot, sub = "Detenido", "", "El servicio no está activo"

    st.markdown(f"""
    <div class="gat-hero">
      <div class="gat-eyebrow">GROK AUTONOMOUS TRADER · CONTROL CENTER</div>
      <div class="gat-hero-title">Inteligencia en movimiento.</div>
      <div class="gat-hero-sub">Monitoreo de Solana · Análisis de seguridad · Simulación PAPER</div>
      <div style="margin-top:18px;display:flex;gap:10px;flex-wrap:wrap;">
        <span class="gat-pill">
          <span class="gat-dot {dot}"></span>{esc(status_text)}
        </span>
        <span class="gat-pill">PAPER · Solo simulación</span>
        <span class="gat-pill">LIVE · Deshabilitado</span>
      </div>
    </div>
    """, unsafe_allow_html=True)


# ============================================================
# PAGES
# ============================================================

def page_overview(data, history, service):
    state = as_dict(data.get("PAPER_STATE"))
    paper = as_dict(data.get("PAPER_RESULTS"))
    session = as_dict(data.get("SESSION"))
    latest = history[-1] if history else {}

    cash = paper.get("cash_balance", state.get("cash_balance", 0))
    equity = paper.get("equity", state.get("initial_capital", 0))
    realized = paper.get("realized_pnl", state.get("realized_pnl", 0))
    unrealized = paper.get("unrealized_pnl", 0)
    positions = paper.get("open_positions", len(as_dict(state.get("positions"))))
    cycles = paper.get("cycle_count", state.get("cycle_count", len(history)))
    trades = as_list(state.get("trade_history"))

    total_seconds, target_seconds, pct = session_progress(session)
    updated = paper.get("timestamp") or state.get("last_updated_at")

    columns = st.columns(5)
    metrics = [
        ("PAPER EQUITY", money(equity), f"Capital inicial {money(state.get('initial_capital', 40))}", "blue"),
        ("EFECTIVO", money(cash), "Saldo disponible", "celeste"),
        ("PNL REALIZADO", money(realized), "Operaciones cerradas", "green"),
        ("PNL NO REALIZADO", money(unrealized), "Posiciones abiertas", "beige"),
        ("CICLOS", str(cycles), "Ciclo acumulado reportado", "slate"),
    ]

    for col, item in zip(columns, metrics):
        with col:
            metric_card(*item)

    st.write("")
    col_left, col_right = st.columns([1.65, 1])

    with col_left:
        section_title("Evolución del capital", "Historial real de equity PAPER")
        with st.container(border=True):
            paper_chart(state)

    with col_right:
        section_title("Sesión de observación", "Progreso acumulado hacia 168 horas")
        with st.container(border=True):
            st.metric("Tiempo acumulado", f"{total_seconds / 3600:.2f} h")
            st.progress(pct / 100)
            st.caption(
                f"{pct:.1f}% completado · "
                f"Objetivo: {target_seconds / 3600:.0f} h"
                if target_seconds else "Objetivo de sesión no disponible"
            )
            st.divider()
            st.metric("Posiciones abiertas", positions)
            st.metric("Operaciones cerradas", len(trades))
            st.caption(f"Última actualización PAPER: {time_label(updated)}")

    section_title("Orquestación de agentes", "Último estado registrado por ciclo")
    agent_flow(latest, service)

    section_title("Tokens detectados", "Datos de SCOUT · precio al momento de observación")
    candidate_table(data.get("SCOUT"))

    st.caption(
        f"Último ciclo registrado: {time_label(latest.get('timestamp'))} · "
        f"Estado pipeline: {latest.get('pipeline_status', 'No disponible')}"
    )


def page_agents(data, history, service):
    latest = history[-1] if history else {}
    st.subheader("Centro de agentes")
    st.caption("Los estados se leen del último registro persistido de GAT.")

    agent_flow(latest, service)

    agents = as_list(as_dict(latest).get("agents"))
    if agents:
        st.write("")
        st.dataframe(
            pd.DataFrame(agents),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("No se encontraron estados individuales de agentes.")

    st.write("")
    section_title("Historial de ciclos")
    if history:
        rows = []
        for item in reversed(history[-50:]):
            rows.append({
                "Fecha UTC": item.get("timestamp"),
                "Cycle ID": item.get("cycle_id"),
                "Pipeline": item.get("pipeline_status"),
                "Agente fallido": item.get("failed_agent"),
                "Órdenes reales": item.get("orders_submitted", 0),
                "LIVE": item.get("live_trading_enabled"),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.info("Todavía no hay historial de ciclos.")


def page_market(data):
    st.subheader("Market intelligence")
    st.caption("Exploración de tokens Solana detectados por SCOUT.")

    candidates = as_list(data.get("SCOUT"))
    if candidates:
        top = sorted(
            [x for x in candidates if isinstance(x, dict)],
            key=lambda x: num(x.get("score")),
            reverse=True,
        )[:3]

        cols = st.columns(3)
        for col, item in zip(cols, top):
            with col:
                metric_card(
                    item.get("symbol", "TOKEN"),
                    f"{num(item.get('score')):.1f}/100",
                    f"Liq. {compact_money(item.get('liquidity'))} · "
                    f"Vol. 1H {compact_money(item.get('volume_1h'))}",
                    "blue",
                )

        section_title("Universo detectado")
        candidate_table(candidates)
    else:
        st.info("No hay candidatos disponibles de SCOUT.")

    section_title("Análisis de oportunidad")
    analyst = as_list(data.get("ANALYST"))
    if analyst:
        rows = []
        for item in analyst:
            rows.append({
                "Token": item.get("symbol"),
                "Oportunidad": item.get("opportunity_score"),
                "Clase": item.get("opportunity_class"),
                "FILTER": item.get("filter_status"),
                "Aprobación seguridad": item.get("security_approved"),
                "Razones de análisis": "; ".join(item.get("analysis_reasons", [])),
            })
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.info("Aún no hay resultados de ANALYST.")


def page_paper(data):
    state = as_dict(data.get("PAPER_STATE"))
    paper = as_dict(data.get("PAPER_RESULTS"))
    config = as_dict(state.get("configuration"))

    st.subheader("Paper trading")
    st.caption("Cuenta simulada persistente · Sin órdenes reales")

    columns = st.columns(4)
    values = [
        ("Equity", money(paper.get("equity", state.get("initial_capital", 0)))),
        ("Efectivo", money(paper.get("cash_balance", state.get("cash_balance", 0)))),
        ("Exposición", money(paper.get("market_exposure_usd", 0))),
        ("Drawdown máximo", f"{num(paper.get('max_drawdown_pct', state.get('max_drawdown_pct', 0))):.2f}%"),
    ]

    for col, (label, value) in zip(columns, values):
        with col:
            st.metric(label, value)

    section_title("Curva de equity")
    with st.container(border=True):
        paper_chart(state)

    left, right = st.columns(2)
    with left:
        section_title("Posiciones abiertas")
        positions = as_dict(state.get("positions"))
        if positions:
            position_rows = []
            for mint, item in positions.items():
                if isinstance(item, dict):
                    row = {"Mint": mint}
                    row.update(item)
                    position_rows.append(row)
            if position_rows:
                st.dataframe(pd.json_normalize(position_rows), use_container_width=True, hide_index=True)
            else:
                st.info("No hay posiciones abiertas.")
        else:
            st.info("No hay posiciones abiertas.")

    with right:
        section_title("Historial de operaciones")
        trades = as_list(state.get("trade_history"))
        if trades:
            st.dataframe(pd.json_normalize(trades), use_container_width=True, hide_index=True)
        else:
            st.info("Todavía no hay operaciones cerradas registradas.")

    section_title("Parámetros de riesgo PAPER")
    config_items = [
        ("Riesgo por operación", f"{num(config.get('risk_per_trade_pct')):.2f}%"),
        ("Pérdida diaria máxima", f"{num(config.get('daily_loss_limit_pct')):.2f}%"),
        ("Exposición máxima", f"{num(config.get('max_total_exposure_pct')):.2f}%"),
        ("Máximo de posiciones", str(config.get("max_open_positions", "—"))),
        ("Stop loss", f"{num(config.get('stop_loss_pct')):.2f}%"),
        ("Take profit", f"{num(config.get('take_profit_pct')):.2f}%"),
        ("Comisión", f"{num(config.get('commission_rate')):.3f}"),
        ("Slippage", f"{num(config.get('slippage_bps')):.0f} bps"),
    ]
    risk_cols = st.columns(4)
    for idx, (label, value) in enumerate(config_items):
        with risk_cols[idx % 4]:
            st.metric(label, value)


def page_security(data, history):
    st.subheader("Security center")
    st.caption("Visibilidad de controles. La ausencia de resultados no representa aprobación.")

    filters = as_list(data.get("FILTER"))
    analyst = as_list(data.get("ANALYST"))
    risk = as_list(data.get("RISK"))
    execution = as_list(data.get("EXECUTOR"))

    c1, c2, c3, c4 = st.columns(4)
    for col, label, value in [
        (c1, "FILTER", len(filters)),
        (c2, "ANALYST", len(analyst)),
        (c3, "RISK", len(risk)),
        (c4, "EXECUTOR", len(execution)),
    ]:
        with col:
            st.metric(label, value)

    if not filters:
        st.markdown("""
        <div class="gat-warning">
          FILTER no contiene resultados en la última lectura. No se considera que
          ningún token haya superado los controles de seguridad hasta recibir
          un resultado explícito PASSED.
        </div>
        """, unsafe_allow_html=True)

    latest = history[-1] if history else {}
    if latest.get("live_trading_enabled") is False:
        st.markdown("""
        <div class="gat-security">
          LIVE deshabilitado según el último registro histórico.
          El dashboard no ofrece controles para activar operaciones reales.
        </div>
        """, unsafe_allow_html=True)
    else:
        st.warning("No existe confirmación histórica suficiente del estado LIVE en el último registro.")

    section_title("Decisiones de RISK")
    if risk:
        st.dataframe(pd.json_normalize(risk), use_container_width=True, hide_index=True)
    else:
        st.info("No hay resultados de RISK.")

    section_title("Decisiones de EXECUTOR")
    if execution:
        st.dataframe(pd.json_normalize(execution), use_container_width=True, hide_index=True)
    else:
        st.info("No hay resultados de EXECUTOR.")

    section_title("Resultados FILTER")
    if filters:
        st.dataframe(pd.json_normalize(filters), use_container_width=True, hide_index=True)
    else:
        st.info("Sin resultados FILTER disponibles en esta lectura.")


def page_system(data, history, service):
    st.subheader("System monitor")
    st.caption("Estado del proceso, fuentes de datos y duración de sesión.")

    if service.get("known"):
        cols = st.columns(4)
        cols[0].metric("Estado", service.get("active_state", "—"))
        cols[1].metric("Proceso", service.get("sub_state", "—"))
        cols[2].metric("PID", service.get("pid", "—"))
        cols[3].metric("Reinicios", service.get("restarts", "—"))
    else:
        st.warning("No se pudo consultar el estado de systemd desde este entorno.")

    state = as_dict(data.get("PAPER_STATE"))
    session = as_dict(data.get("SESSION"))
    total, target, pct = session_progress(session)

    section_title("Duración de PAPER")
    st.progress(pct / 100)
    st.caption(
        f"{total / 3600:.2f} de {target / 3600:.0f} horas · {pct:.1f}%"
        if target else "Duración no disponible"
    )
    st.caption(f"Última actualización de cuenta: {time_label(state.get('last_updated_at'))}")

    section_title("Integridad de fuentes")
    st.dataframe(
        pd.DataFrame(file_status()),
        use_container_width=True,
        hide_index=True,
    )

    section_title("Historial de sesiones")
    runs = as_list(session.get("run_history"))
    if runs:
        st.dataframe(pd.DataFrame(runs), use_container_width=True, hide_index=True)
    else:
        st.info("No hay sesiones anteriores registradas.")

    section_title("Último resultado PAPER")
    paper = as_dict(data.get("PAPER_RESULTS"))
    if paper:
        st.json(paper)
    else:
        st.info("No hay resultados PAPER disponibles.")


# ============================================================
# SIDEBAR & AUTO REFRESH
# ============================================================

with st.sidebar:
    st.markdown("""
    <div class="gat-brand">
      <div class="gat-symbol">◈</div>
      <div>
        <div class="gat-brand-name">GAT</div>
        <div class="gat-brand-caption">AUTONOMOUS TRADER</div>
      </div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("#### Workspace")
    page = st.radio(
        "Navegación",
        [
            "Resumen",
            "Agentes",
            "Mercado",
            "PAPER",
            "Seguridad",
            "Sistema",
        ],
        label_visibility="collapsed",
    )

    st.divider()
    st.markdown("**Modo de operación**")
    st.markdown(
        '<div class="gat-security">PAPER · Solo simulación<br>'
        'LIVE · Deshabilitado<br>Dashboard · Solo lectura</div>',
        unsafe_allow_html=True,
    )
    st.write("")
    st.caption("Actualización automática · 10 segundos")


@st.fragment(run_every="10s")
def live_dashboard(selected_page):
    data = load_all()
    history = read_history()
    service = service_status()

    paper = as_dict(data.get("PAPER_RESULTS"))
    state = as_dict(data.get("PAPER_STATE"))
    updated = paper.get("timestamp") or state.get("last_updated_at")

    render_hero(service, paper)

    if service.get("known") and service.get("active"):
        parsed = parse_time(updated)
        age_seconds = (
            (datetime.now(timezone.utc) - parsed).total_seconds()
            if parsed else None
        )

        if age_seconds is not None and age_seconds > 300:
            st.markdown("""
            <div class="gat-warning">
              El servicio aparece activo, pero los datos PAPER llevan más de
              cinco minutos sin actualizarse. Verifica el avance de los ciclos.
            </div>
            """, unsafe_allow_html=True)

    elif service.get("known"):
        st.markdown("""
        <div class="gat-danger">
          El servicio PAPER no aparece activo según systemd.
        </div>
        """, unsafe_allow_html=True)

    if selected_page == "Resumen":
        page_overview(data, history, service)
    elif selected_page == "Agentes":
        page_agents(data, history, service)
    elif selected_page == "Mercado":
        page_market(data)
    elif selected_page == "PAPER":
        page_paper(data)
    elif selected_page == "Seguridad":
        page_security(data, history)
    elif selected_page == "Sistema":
        page_system(data, history, service)

    st.markdown(
        '<div class="gat-footer">'
        'GAT CONTROL CENTER · PASTEL EDITION · READ ONLY · '
        'No envía órdenes ni ejecuta operaciones reales.'
        '</div>',
        unsafe_allow_html=True,
    )


live_dashboard(page)
