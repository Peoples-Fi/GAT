# Changelog

All notable repository changes are recorded here. This file describes source-code status; it does not certify profitability or authorize trading.

## 2026-12-14 — Stable source synchronization candidate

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
