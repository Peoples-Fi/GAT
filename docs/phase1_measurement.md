# Fase 1 — Medición y evidencia

Esta fase añade instrumentación observacional. Ningún artefacto de esta fase autoriza operaciones ni cambia por sí solo las decisiones de FILTER, RISK, EXECUTOR o PAPER.

## 1. Shadow A/B de Grok

`data/grok_ab_shadow.jsonl` almacena dos tipos de registro:

- `GROK_AB_SHADOW_COMPARISON`: decisión operativa frente a baseline sin Grok para el mismo mint y ciclo.
- `GROK_AB_SHADOW_CYCLE`: estado, solicitudes, uso reportado y coste conocido de Grok una sola vez por ciclo, incluso si el ciclo no produjo candidatos.

El baseline elimina únicamente la evaluación de Grok. Conserva los vetos de FILTER, la validación de datos y las demás barreras del Ranker. Un resultado Grok ausente o con `cycle_id` distinto se registra como no disponible; no se presenta como veto. El coste queda `null` cuando la respuesta no incluye un importe verificable. Las escrituras son append-only e idempotentes por ciclo/mint o ciclo.

## 2. Etiquetas de lanzamientos

`data/bi_outcome_labels.json` parte de `market_observations.jsonl` y del historial de evaluaciones SCOUT. La definición operativa inicial de rug es:

- caída del precio de al menos 90%, **o**
- caída de la liquidez de al menos 80%,

dentro de 24 horas desde la primera observación recibida por GAT.

Un rug se etiqueta cuando se observa el evento. `NOT_RUG_BY_24H` solo se asigna cuando la ventana completa tiene cobertura temporal suficiente. Ventanas pendientes, dispersas o sin observaciones permanecen sin etiqueta; no se consideran seguras. SCOUT conserva también los lanzamientos sin par o con consulta de mercado fallida como `NO_MARKET_OBSERVATIONS`.

Las cohortes por fuente (profiles, boosts, búsquedas, Listener u otras fuentes registradas) pueden solaparse. Se publican denominadores, tasas e intervalos de confianza Wilson. Por debajo de 30 mints independientes el resultado se marca como muestra insuficiente. Las sugerencias de reponderación son solo revisión manual y nunca se aplican automáticamente.

## 3. Métricas FILTER

`data/bi_filter_metrics.json` agrupa los resultados por estado, severidad y códigos estructurados, e informa brechas de datos y tasa observada de rugs por severidad. La cohorte se basa en la primera evaluación FILTER registrada por mint en `data/pipeline_decisions.jsonl`, para no inflar los conteos cuando un mint se reevalúa.

Las alertas conocidas tienen códigos estables. Un aviso desconocido se clasifica conservadoramente como brecha de verificación (`FILTER_UNCLASSIFIED_WARNING`) y no puede convertirse en elegibilidad condicional. Las concentraciones de holders excluyen cuentas de pool/vault únicamente cuando FILTER las identifica mediante verificación independiente on-chain; nunca se infieren direcciones por nombre o etiqueta.

## Interpretación

Estos informes son descriptivos y observacionales, no prueba de rentabilidad ni causalidad. La etiqueta de rug no predice el futuro; las tasas por fuente y severidad no deben usarse para ajustar automáticamente el descubrimiento. La fase termina con datos disponibles para análisis, no con una estrategia declarada rentable.
