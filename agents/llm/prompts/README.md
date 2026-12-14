# GAT · Prompt pack adaptado de GrokBots / AI Trading Desk

Este paquete adapta ideas de los prompts y perfiles públicos de GrokBots.trade y del repositorio ai-trading-desk a la arquitectura Solana de GAT.

## Atribución y licencia

Material de referencia: **AI Trading Desk**, de **@savipww**  
Repositorio: https://github.com/blsssdsavip/ai-trading-desk  
Directorio: https://grokbots.trade/  
Licencia del contenido escrito original: **CC BY 4.0**  
https://creativecommons.org/licenses/by/4.0/

Los textos de este directorio son adaptaciones en español para GAT, no copias literales del prompt maestro ni de las instrucciones privadas de bots de xAI. Se modificaron para ajustarse a las interfaces, datos, límites y controles existentes en GAT. Se conserva la atribución exigida por CC BY 4.0.

## Módulos

| Prompt | Inspiración pública | Integración en GAT |
|---|---|---|
| memecoin_discovery | Memecoin Report / módulo de seguimiento | Grok Scout |
| social_narrative | Memecoin Report, St Alpha, Nile Token Check, Stillroach, Trenches | Grok Scout y Grok Director |
| launchpad_market | pump.fun daily, pumpfun, Meteora DLMM Farmer, Defi 101, Graph Query Bot | Grok Scout y Grok Director; solo fuentes ya conectadas |
| developer_forensics | pump.fun dev check, Anon Creator Tracer, PumpIt | Grok Director; evidencia on-chain existente |
| wallet_intelligence | WhoBought Agent | Disponible para análisis cuando exista evidencia de wallets |
| token_safety | Rug Radar / módulo de seguridad | Instrucciones para lectura; FILTER conserva la decisión determinista |
| market_analyst | Altcoin Lab / Memecoin Trading Desk | Grok Director |
| risk_controller | Risk Controller / Risk Mitigator | Grok Director |
| strategy_lab | Strategy Lab / módulo de backtest | Grok Director |
| paper_review | Paper Trader / Trade Journal | Grok Director y revisión BI |
| morning_brief | Morning Check | Rutina de informe manual |
| nightly_postmortem | Night Review | Rutina de informe manual |
| weekly_tune | Weekly Tune | Rutina de informe manual |

## Límites de integración

- Ningún prompt puede ejecutar una operación ni activar una política. Grok Director puede registrar propuestas PENDING; la activación exige artefactos BACKTEST, SHADOW y PAPER_COMPARISON verificados por hash.
- Los nuevos módulos son capacidades analíticas; no afirman que GAT ya tenga conectores para todos los launchpads, APIs o métricas descritas. La fuente ausente se marca NOT_CONNECTED/UNKNOWN.
- Grok Scout continúa desactivado por defecto y conserva su límite de llamadas/coste.
- Grok Director solo analiza y registra propuestas pendientes; no activa políticas ni estrategias. Las propuestas requieren evidencia BACKTEST y BI_METRIC; la activación se bloquea hasta superar BACKTEST, SHADOW y PAPER_COMPARISON con artefactos verificables.
- FILTER y RISK son autoridad determinista; los prompts no pueden saltarse ni sustituirlos.
- Wallet intelligence no afirma relaciones entre wallets sin datos trazables. No se añade un proveedor de datos ni una llamada adicional por instalar el prompt.
- Los informes diarios y semanales son plantillas disponibles, no tareas programadas.
- Los prompts no autorizan instalar CLIs de terceros, conectar wallets, leer claves privadas ni acceder a cuentas externas.

## Actualización

Los prompts se cargan desde el repositorio local mediante `agents.llm.prompt_library`. Los identificadores son una lista permitida; no se aceptan rutas arbitrarias ni contenido remoto.
