# Fase 3 — Coste Grok, prefilter RISK y postmortem

## 11. Presupuesto y reducción de llamadas

Grok recibe solamente los mints que superan un prefilter independiente de RISK: mint Solana válido, FILTER PASSED o REVIEW condicional verificable, score de oportunidad mínimo, política adaptativa válida, quote del proveedor reciente y liquidez/precio positivos. La evaluación final de RISK después de Grok sigue siendo obligatoria.

El Director ordena supervivientes por score y limita el ciclo. Por defecto usa razonamiento `low`, sin X/Web search, lotes pequeños, límite diario de solicitudes y presupuesto diario USD. Cada llamada reserva el saldo diario aún no gastado hasta que llega el coste exacto del proveedor. xAI informa `usage.cost_in_usd_ticks`; se convierte con 10,000,000,000 ticks por USD. Si el proveedor no devuelve coste, la reserva se mantiene y futuras llamadas del día se bloquean. <https://docs.x.ai/docs/guides/usage-and-billing>

Defaults Phase 3: 20 solicitudes/día, presupuesto $0.50/día, lote 5, máximo 10 candidatos/ciclo, razonamiento low, web search deshabilitado. Las búsquedas se pueden habilitar solo mediante configuración explícita.

## 12. Postmortem offline

`agents/bi_postmortem.py` calcula ventanas móviles de 24h y 7d a partir del historial append-only de trades PAPER cerrados. Reporta PnL nominal/pesimista, win rate, profit factor, retorno %, R múltiple con el stop de entrada como unidad de riesgo, bootstrap CI y segmentación por estrategia y decisión Grok.

Los intervalos bootstrap usan una sola observación de R por mint: si hubo varias operaciones sobre el mismo mint en la ventana, se agregan sus PnL pesimistas y unidades de riesgo antes de calcular R. Las recomendaciones requieren al menos 30 trades, 30 mints independientes y 30 muestras de R por mint.

Las propuestas de revisar una pausa temporal de estrategia exigen que el límite superior del bootstrap CI 95% de R sea negativo tanto en la ventana diaria como en la semanal. Son propuestas de revisión manual; no se generan cambios de parámetros ni se modifica la política adaptativa.

## 13. Permanencia de Grok

`agents/bi_grok_permanence.py` evalúa una muestra por mint al mes. Para cada veto de un candidato baseline TRADE_CANDIDATE, estima el resultado neto pesimista durante las 24h posteriores a la decisión de Grok, usando el mismo pool y un quote de entrada fresco. Calcula:

`pérdidas evitadas - ganancias vetadas - coste real de API`

El bootstrap 95% CI y el mínimo de 30 mints evitan declarar una ventaja con muestras pequeñas. Si el límite superior del intervalo no es positivo, el informe puede recomendar retirar Grok del ciclo operativo; si el valor parece positivo con evidencia suficiente, recomienda mantenerlo bajo revisión. Ninguna recomendación desactiva Grok por sí sola ni altera FILTER/RISK.

## Seguridad y límites

PAPER permanece deshabilitado por defecto. LIVE trading sigue deshabilitado/no implementado. Fase 3 no activa ninguno. Si coste API, quote o cobertura del resultado contrafactual faltan, el informe no contabiliza un coste gratuito ni una pérdida evitada. Los informes son observacionales y no prueban causalidad.
