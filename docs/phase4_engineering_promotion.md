# Fase 4 — Ingeniería y compuerta de promoción

Este documento define la salida de la Fase 4. No habilita PAPER ni LIVE.

## 14. Limpieza y modularización

### Director

- `agents/llm/director.py` es el punto de entrada público unificado y expone `GrokDirector` y `GrokCycleDirector`.
- La implementación del ciclo reside en `agents/llm/director_cycle.py` para aislar presupuesto, batching, persistencia y validación del ciclo.
- `agents/llm/grok_director.py` queda como alias de compatibilidad que apunta al mismo módulo operativo; importaciones antiguas y monkeypatches mantienen identidad.
- El prompt del Director utiliza numeración única consecutiva, reglas 1–14.

### FILTER

`agents/filter.py` queda como fachada de compatibilidad que carga componentes por responsabilidad en el mismo espacio de nombres. Esto conserva el contrato histórico de `agents.filter` y permite que los monkeypatches de dependencias de los tests sigan afectando a las funciones trasladadas.

| Componente | Responsabilidad |
| --- | --- |
| `filter_holders.py` | Exclusiones verificadas de pool/vault y concentración de holders |
| `filter_assessment.py` | Códigos estructurados, clasificación y severidad |
| `filter_rpc.py` | HTTP, RugCheck y Solana RPC |
| `filter_token_accounts.py` | Cuentas SPL, mint y extensiones Token-2022 |
| `filter_liquidity.py` | Decodificación y verificación de pools/LP |
| `filter_wallet_history.py` | Firmas, transacciones, swaps y actividad de wallets |
| `filter_holder_analysis.py` | Concentración, autoridades y datos de holders |
| `filter_security_analysis.py` | Historial de creador, insider graph y análisis de token |
| `filter_pipeline.py` | Entrada principal y persistencia de resultados |

La auditoría de uso confirma que los cinco umbrales configurables (top-1, top-10, crítico top-10, LP bloqueada y liquidez mínima) siguen activos. No se elimina ningún umbral de seguridad vigente. Tests de contrato comprueban que FILTER usa `config.settings` y que `risk_guard.FILTER_RANGES` conserva el mismo baseline.

## 15. Métricas y compuerta previa a considerar dinero real

### Métricas principales

- **Retorno neto pesimista (%):** PnL pesimista después de comisiones y slippage dividido entre notional de entrada.
- **Expectativa neta (R):** PnL pesimista por mint dividido entre la pérdida estimada al stop registrada al entrar. Operaciones repetidas del mismo mint se agregan en una observación independiente.
- **Intervalo de confianza:** bootstrap no paramétrico del 95% sobre R por mint único.
- **Profit factor:** ganancias pesimistas brutas divididas entre pérdidas pesimistas brutas.
- **Drawdown máximo (%):** caída pico-a-valle sobre equity pesimista.
- **Pérdidas atribuibles a rug (%):** pérdidas pesimistas brutas de mints etiquetados `RUG` divididas entre todas las pérdidas pesimistas brutas. Solo se calcula con cobertura completa; etiquetas ausentes o no concluyentes bloquean la compuerta.

Los importes USD se conservan para reconciliar capital, comisiones, slippage y coste real de API; no son el criterio primario para comparar ventaja entre estrategias.

### Requisitos acumulativos mínimos

Antes de siquiera considerar un diseño separado para dinero real, todos los requisitos siguientes deben cumplirse:

1. **Muestra:** mínimo 100 operaciones PAPER cerradas, 100 mints independientes y 60 días consecutivos de cobertura. Una observación estadística por mint.
2. **Ventaja fuera de muestra:** expectativa media pesimista superior a `0 R` y límite inferior del bootstrap CI 95% estrictamente superior a `0 R`; retorno neto pesimista medio positivo y profit factor mínimo `1.20`.
3. **Drawdown:** máximo drawdown de equity pesimista no superior al `10%`; el límite diario configurado sigue como techo duro independiente.
4. **Rugs:** pérdidas pesimistas atribuibles a rugs no superiores al `10%` de pérdidas pesimistas brutas, con etiquetas completas para todos los mints. Una etiqueta ausente nunca se interpreta como `NOT_RUG`.
5. **Robustez temporal:** dos ventanas consecutivas fuera de muestra de 30 días con expectativa pesimista positiva. No se cambia más de un parámetro entre revisiones.
6. **Integridad:** cero bypass de FILTER/RISK, cero entradas con cotización stale, costes/slippage contabilizados, gestión de salidas PAPER validada y diario de decisiones reconciliable.

El umbral de 100 mints para promoción es deliberadamente más estricto que el mínimo de 30 mints usado para entrenamientos BI experimentales. Una muestra de entrenamiento no equivale a una muestra para promover el sistema.

### Secuencia y autoridad

- BACKTEST con partición temporal y costes pesimistas.
- SHADOW para contrastar decisiones sin órdenes ni posiciones.
- PAPER con la muestra, cobertura y métricas anteriores.
- Un resultado fallido, incompleto o no concluyente bloquea la promoción.
- Superar la compuerta solo permite iniciar una revisión independiente de arquitectura y seguridad. LIVE sigue sin estar implementado y requerirá diseño propio de custodia/uso de claves, firma, límites de gasto, permisos, recuperación, kill switch y revisión humana expresa.

Ningún criterio ni cambio de arquitectura garantiza rentabilidad futura.
