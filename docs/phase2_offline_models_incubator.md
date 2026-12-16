# Fase 2 — Modelos offline e incubadora de lanzamientos

## Modelo de riesgo y retorno

`agents/bi_model_trainer.py` crea un clasificador logístico L2 para probabilidad observada de rug y una regresión lineal L2 para retorno neto pesimista. Usa una fila por mint y solo decisiones Grok explícitas (`APPROVE`, `WATCH`, `REJECT`) procedentes de ciclos A/B validados. Cada muestra se ancla en el timestamp de la decisión Grok: las variables de mercado proceden de la última observación del mismo pool ya recibida en ese momento, con antigüedad máxima configurable (300 segundos por defecto), y el resultado rug/retorno neto se vuelve a calcular para las 24 horas posteriores a esa decisión. Se excluyen mints cuyo rug ya había ocurrido antes de Grok. Así se evita introducir el veredicto futuro en una muestra anclada al primer contacto.

El split es cronológico: los mints anteriores entrenan y los posteriores quedan como holdout. Se informa Brier score frente a la prevalencia del entrenamiento y MAE de retorno cuando existen suficientes resultados. El mínimo es 30 mints independientes para entrenamiento y al menos 5 mints separados para validación; por ello la primera ejecución posible requiere 35 etiquetas completas. El modelo se guarda en `data/bi_model_report.json` con estado de investigación. Ningún agente operativo lo carga ni lo consulta.

## Incubadora del Listener

`agents/bi_listener_incubator.py` registra solo transacciones con un programa incluido en `BI_LAUNCHPAD_PROGRAMS` y crea checkpoints de 5, 15, 30 y 60 minutos. La recolección de mercado usa lotes acotados y escribe snapshots read-only. No ejecuta ciclos GAT, no llama a Grok por evento y no produce órdenes.

El worker requiere simultáneamente `GAT_LISTENER_ENABLED=true` y `GAT_BI_LISTENER_INCUBATOR_ENABLED=true`. La incubadora permanece desactivada por defecto. Para que el Listener funcione únicamente como recolector de lanzamientos, configurar también `GAT_LISTENER_FEEDS_PIPELINE=false`: los eventos se registran en la incubadora y no se encolan para SCOUT ni disparan ciclos anticipados del pipeline. El valor predeterminado de esta bandera es `true`, por lo que el comportamiento histórico de ciclos disparados por eventos se conserva hasta que el operador lo cambie explícitamente. Con la bandera en `false`, el servicio sigue ejecutando los ciclos periódicos programados, pero no espera eventos del Listener y no aplica contrapresión de la cola a `on_mint`.

Para operar la incubadora en modo observacional, mantener Grok y PAPER desactivados y confirmar en systemd que no existan variables de entorno que sobrescriban `.env`. LIVE permanece deshabilitado y no implementado.

Los programas configurados inicialmente son Pump.fun (`6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P`), Raydium LaunchLab (`LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj`) y Meteora DBC (`dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN`). Se pueden añadir programas ya verificados mediante `GAT_BI_LAUNCHPAD_PROGRAM_IDS`, separados por coma; un ID personalizado no se considera verificado por el hecho de configurarlo.

Fuentes oficiales consultadas para los IDs:

- Pump.fun: https://github.com/pump-fun/pump-public-docs/blob/main/docs/PUMP_PROGRAM_README.md
- Raydium LaunchLab: https://github.com/raydium-io/raydium-docs-v1/blob/main/reference/program-addresses.mdx
- Meteora DBC: https://github.com/MeteoraAg/docs/blob/main/developer-guides/dbc/index.mdx

El Listener conserva la lista de programas invocados en la transacción. `fee_payer_candidate` solo se captura cuando RPC marca explícitamente el primer account key como signer; no se le denomina creator. Las señales de wallet reutilizadas respetan el timestamp de disponibilidad. Actualmente creator prior launches y unique traders pueden estar disponibles en parte; unique buyers, clustering de compras y retención del desarrollador permanecen null porque los datos actuales no los demuestran. Una fuente de financiación común no se interpreta como coordinación.

## Revisión de fuentes

`agents/bi_discovery_reweighting.py` compara cohortes por mint único usando tasa de rug, Wilson 95% CI y retornos netos pesimistas. Las cohortes pueden solaparse. Solo produce recomendaciones para revisión manual con al menos 30 mints etiquetados; nunca cambia pesos, filtros, consultas ni decisiones. Un feed de boosts es un indicio promocional y no demuestra que un mint específico haya sido pagado.

## Límites

La evidencia sigue siendo observacional y sensible a selección, cobertura y régimen de mercado. Los modelos no prueban ventaja predictiva. FILTER y RISK conservan sus vetos duros; no existe override por modelo ni por incubadora. LIVE trading sigue deshabilitado y PAPER no se habilita por esta fase.
