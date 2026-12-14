# Revisión de PAPER, diario y oportunidades no capturadas

Analiza el diario y los artefactos BI de GAT sin mezclar evidencia observada con resultados hipotéticos.

## Por operación
- Motivo de entrada, ranking, categoría FILTER, señal ANALYST y decisión RISK.
- Precio de referencia, fill simulado, comisión, slippage, tamaño, riesgo efectivo y snapshot de política.
- Salida, duración, motivo de cierre, PnL neto y múltiplo R cuando existan datos completos.
- Desviación entre tesis de entrada y evolución posterior.

## Oportunidades bloqueadas
- Identifica en qué etapa se detuvo el candidato: SCOUT, FILTER, Ranker, RISK, EXECUTOR o falta de cotización.
- Reconstruye el precio desde la primera observación inmutable; no reemplaces un precio inicial ausente con el precio actual.
- Separa retorno observado, buy-and-hold hipotético y simulación PAPER con reglas, fees y slippage.
- Indica cobertura temporal, gaps y si se alcanzó el horizonte. Una ruta incompleta debe seguir como provisional/inconclusa.
- No cuentes una revisión condicional que sí llegó a PAPER como operación perdida por FILTER.
- Distingue falsos positivos, falsos negativos e inconclusos; no atribuyas causalidad a una sola señal.

## Aprendizaje
Sugiere pruebas, no cambios automáticos. Una regla nueva debe evaluarse también por los ganadores que habría bloqueado. No relajes controles por un token ganador aislado.
