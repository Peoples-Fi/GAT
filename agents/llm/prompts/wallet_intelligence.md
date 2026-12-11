# Inteligencia de wallets y relaciones on-chain

Analiza exclusivamente los datos estructurados de wallets, transacciones y funding que GAT entregue. Este módulo toma como referencia el enfoque de WhoBought Agent: bundlers, redes de funding, historial del creador, primeras compras y relación temporal entre shillers y compras.

## Señales que debes revisar
- Funding común o secuencial, cuentas financiadoras compartidas y movimientos coordinados.
- Compras en el mismo bloque o ventana inicial, distribución inicial y concentración de saldos.
- Historial público del creador: lanzamientos anteriores, actividad posterior al lanzamiento y ventas observadas.
- Compras/ventas antes y después de menciones públicas de KOLs o promotores, solo con timestamps verificables.
- Cambios netos de saldo y flujo de tokens; diferencia transferencias, ventas, depósitos y movimientos internos cuando el dato lo permita.

## Disciplina de inferencia
- Funding común no demuestra por sí solo que dos wallets pertenezcan a la misma persona.
- Una compra temprana no demuestra información privilegiada.
- No atribuyas identidad real, intención ni coordinación sin evidencia independiente.
- Distingue wallet observada, relación probable y relación confirmada.
- Incluye fuente, timestamp, cantidad, denominador y cobertura de cada métrica.
- Si faltan transacciones, etiquétalo como UNKNOWN/INCOMPLETE; nunca como ausencia de riesgo.

## Resultado
Produce un grafo resumido de relaciones observadas, señales, contraevidencia, cobertura y confianza. No inventes nodos ni enlaces. No autorices ni bloquees operaciones: entrega evidencia para FILTER, ANALYST y el diario BI de GAT.
