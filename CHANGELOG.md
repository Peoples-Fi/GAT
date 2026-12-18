# Changelog

## Unreleased
- **Fase 0 — recolección Oracle:** agrega un servicio continuo que ejecuta SCOUT en ciclos periódicos y mantiene Listener/incubadora, BI Market Data y Outcome Labels activos en modo observacional. Los eventos Listener no disparan ciclos extra; Grok, PAPER, LIVE, entrenamiento y reponderación permanecen desactivados. El nuevo instalador crea una release aislada, respalda datos y no activa servicios.
- **T0 — Listener desacoplado:** `GAT_LISTENER_FEEDS_PIPELINE` conserva el comportamiento actual por defecto; al configurarse en `false`, los eventos solo alimentan la incubadora y los ciclos del pipeline permanecen periódicos.

## 1.2.0 — 2026-12-16

### Cambios incluidos
- **Fase 0 — bloqueantes:** PAPER puede gestionar salidas aunque Grok/xAI esté caído; defaults de Director coherentes y fail-safe; write-off, slippage sensible a liquidez, timestamps de proveedor y PnL pesimista; vetos críticos de FILTER antes de decisiones WATCH/APPROVE y comprobación de ciclo.
- **Fase 1 — medición:** baseline A/B en sombra sin Grok; etiquetado de resultados de lanzamientos a 24 horas por fuentes; métricas de FILTER por estado/severidad y exclusión verificable de pool/vault en holders.
- **Fase 2 — señal:** entrenamiento BI offline de probabilidad de rug y retorno neto con validación temporal y controles de muestra; incubadora Listener con checkpoints 5/15/30/60 minutos; propuestas medidas de revisión de fuentes sin reponderación automática.
- **Fase 3 — uso de Grok:** prefilter FILTER/RISK; límites diarios de peticiones y presupuesto USD; razonamiento low y búsqueda desactivada por defecto; postmortem offline y evaluación mensual del valor de Grok sin desactivación automática.
- **Fase 4 — ingeniería y promoción:** Director unificado con alias de compatibilidad; prompt con reglas 1–14; `agents/filter.py` modularizado en componentes por responsabilidad manteniendo la fachada y los monkeypatches existentes; tests de consistencia de umbrales; criterios documentados de promoción usando retorno neto %, múltiplos R, intervalos de confianza, drawdown y pérdidas por rug.

### Verificación
- CI de la integración de Fase 4: **989 pruebas aprobadas en Python 3.12** y **989 pruebas aprobadas en Python 3.14**.
- `python -m compileall -q agents config main.py`: correcto en Python 3.12 y 3.14.
- Los umbrales hard de FILTER/RISK se mantienen; la auditoría confirmó que los cinco umbrales FILTER continúan activos.

### Estado operativo y limitaciones
- Oracle no fue modificado ni desplegado como parte de estas fases.
- PAPER permanece deshabilitado por defecto; LIVE permanece deshabilitado y no implementado.
- La compuerta documental de promoción no está superada por el mero hecho de integrar el código: requiere muestra independiente y validación temporal BACKTEST, SHADOW y PAPER.
- GAT no ha demostrado rentabilidad. Los cambios no garantizan una ventaja estadística ni resultados futuros.

---
All notable repository changes are recorded here. This file describes source-code status; it does not certify profitability or authorize trading.

## 1.1.0 — 2026-12-14

### Included in this source snapshot
- Synchronizes the advanced GAT source, configuration, operational scripts, dashboard components, and regression tests with the repository's default branch history.
- Documents the Grok-led operational architecture: Grok Director evaluates candidates and issues portfolio/capital directives when enabled; incomplete or failed Grok responses fail closed.
- Preserves independent FILTER security verification and RISK hard limits. Model output cannot bypass security gates, activate adaptive policies, sign transactions, or place orders.
- Includes adaptive policy proposals with explicit evidence requirements, BI market observations/simulation/counterfactual analysis, and audit-oriented decision journaling.
- Includes bounded, opt-in, read-only Helius Wallet Intelligence and BI evaluation. Provider quotas, coverage gaps, timestamps, and incomplete history are treated explicitly.
- Includes deterministic FIFO Smart Money wallet performance accounting for normalized historical swap fills; this is analysis only, not automatic wallet copying.
- Includes GitHub Actions CI for Python 3.12 and 3.14 and a separately audited Oracle source-archive workflow.

### Verification recorded for source commit `e186a42efe6e50de3e54ff97ad0bf7d53d184c32`
- Python 3.12: **904 passed**.
- Python 3.14: **904 passed**.
- `python -m compileall -q agents config main.py`: passed in both CI jobs.
- Oracle source archive workflow: completed successfully; tracked-file audit, ZIP integrity and SHA-256 manifest steps passed.
- CI kept LIVE, PAPER, Listener, Grok Scout and Grok Director disabled during tests.

### Explicitly not part of this stable snapshot
- Burst Trading PR #14 remains an experimental implementation layer. It is not wired into `paper_trader.main`, does not yet share the existing USD/SOL PAPER accounting, and its latest CI run has one failing RISK approval test on both Python versions. It is excluded from this stable synchronization until those issues are resolved and the complete integration passes CI.
- No Oracle deployment, systemd restart, 168-hour PAPER run, live transaction, wallet provider activation, or live trading is included.
- GAT has not demonstrated profitability. Backtests and PAPER results do not establish future performance.
