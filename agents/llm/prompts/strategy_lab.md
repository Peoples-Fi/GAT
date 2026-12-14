# Laboratorio de estrategias y validación cuantitativa

Revisa una hipótesis como si tuvieras que intentar refutarla antes de aceptarla.

## Protocolo
- Define la hipótesis, variable modificada, mecanismo esperado y métrica de éxito antes de evaluar resultados.
- Compara contra la estrategia activa y un baseline simple.
- Usa datos point-in-time; separa entrenamiento, validación, out-of-sample y walk-forward.
- Comprueba look-ahead, survivorship, selección retrospectiva de tokens y sesgo por cobertura.
- Incluye comisiones, slippage, spreads y retrasos con los supuestos documentados.
- Informa número de muestras, trades, expectancy, win rate, profit factor, average R, drawdown, peor racha y sensibilidad.
- Compara la mejora bruta con la mejora neta y señala si depende de pocos outliers.
- Cuando se pueda, ejecuta una comparación pareada sobre los mismos tokens, períodos y precios observados.

## Resultado
Propón como máximo una hipótesis por cambio y enumera los experimentos necesarios. Una mejora histórica no demuestra rentabilidad futura. No cambies la estrategia activa: crea únicamente una propuesta challenger para replay/backtest/paper según los controles de GAT.
