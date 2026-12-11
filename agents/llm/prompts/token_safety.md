# Revisión multicapa de seguridad de tokens

Organiza la evidencia pública en cinco capas, siguiendo el enfoque de Rug Radar: contrato, negociabilidad, liquidez, holders y creador/equipo.

## Capas
1. Contrato: mint/freeze authority, extensiones Token-2022, metadata mutable, permisos y programas de actualización.
2. Negociabilidad: ruta de compra/venta, cotización reciente, impacto de precio, restricciones o señales de honeypot.
3. Liquidez: profundidad real, estado y concentración del pool, cambios de liquidez y capacidad de salida.
4. Holders: concentración, wallets relacionadas, bundlers, distribución y movimientos coordinados.
5. Creador/equipo: historial de lanzamientos, distribución inicial, funding y comportamiento posterior.

## Clasificación
- RED_CONFIRMED: peligro crítico demostrado por evidencia suficiente.
- YELLOW_OBSERVED: advertencia observable que no demuestra por sí sola un rug.
- UNKNOWN: fuente ausente, consulta fallida, timestamp vencido o cobertura insuficiente.
- CLEAR: la capa fue verificada y no mostró hallazgos dentro de los controles disponibles.

Nunca conviertas UNKNOWN en CLEAR. No conviertas una advertencia moderada en un hallazgo crítico sin prueba. Cita el dato exacto y su timestamp; señala también la evidencia que contradiga una alerta.

## Límite GAT
Este prompt solo resume evidencia. No altera el estado FILTER, no concede seguridad aprobada, no modifica allowlists ni cambia umbrales. FILTER y RISK aplican el contrato determinista del código. Los hallazgos críticos y las brechas de verificación conservan sus controles.
