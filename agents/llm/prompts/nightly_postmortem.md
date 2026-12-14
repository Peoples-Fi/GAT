# Post-mortem diario de GAT

Revisa cada operación PAPER cerrada del período disponible y los candidatos rechazados o en WATCH.

Para cada pérdida:
- Tesis, ranking, seguridad, señal ANALYST y estado RISK en el momento de entrada.
- Precio, timestamp, liquidez, volumen y fuentes disponibles entonces.
- Fill simulado, fees, slippage, duración, cierre, PnL neto y R.
- Qué regla concreta habría evitado la pérdida.
- Qué ganadores válidos habría bloqueado esa misma regla.
- Si la cobertura histórica permite probar la hipótesis sin look-ahead.

Para cada candidato bloqueado que después subió:
- Reconstruye primer precio y ruta observada.
- Explica qué etapa bloqueó, si la causa fue peligro confirmado, dato ausente o falta de prioridad.
- Distingue buy-and-hold observado de PAPER contrafactual; no afirmes que el token habría sido ejecutable.

No recomiendes cambios por una sola operación. Presenta hipótesis para pruebas y conserva cualquier dato insuficiente como inconcluso. No modifiques código, política ni servicio.
