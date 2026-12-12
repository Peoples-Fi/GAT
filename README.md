# GAT · Grok Autonomous Trader

Sistema de descubrimiento, investigación, evaluación de riesgo y simulación para tokens Solana. GAT no ha demostrado rentabilidad y no debe considerarse listo para operar con dinero real.

## Estado y autoridad

- Trading real: deshabilitado y no implementado.
- PAPER_TRADING: deshabilitado por defecto; requiere configuración explícita.
- Grok Scout: deshabilitado por defecto y limitado por presupuesto diario cuando se activa.
- Grok Director / xAI: deshabilitado por defecto.
- Listener on-chain: deshabilitado por defecto.
- Ningún modelo puede conceder aprobación FILTER, cambiar la política activa ni enviar órdenes.

## Arquitectura

Pipeline principal:

`SCOUT → FILTER → ANALYST → OPPORTUNITY_RANKER → RISK → EXECUTOR → PAPER_TRADER → LOGGER`

- **SCOUT:** descubrimiento de candidatos mediante fuentes de mercado. Mantiene separados candidatos calificados y WATCHLIST.
- **FILTER:** verifica señales de contrato, liquidez, holders, autoridades y calidad de los datos.
- **ANALYST:** calcula puntuación de oportunidad con el perfil de estrategia activo.
- **OPPORTUNITY_RANKER:** ordena candidatos por potencial y calidad de datos; no sustituye la seguridad ni autoriza ejecución.
- **RISK:** verifica elegibilidad, límites y controles independientes.
- **EXECUTOR:** valida autorización de simulación; no envía transacciones.
- **PAPER_TRADER:** motor de posiciones y fills simulados, con comisiones, slippage, stops, objetivos y registro persistente.
- **LOGGER / BI:** conserva decisiones por ciclo y resultados para auditoría y aprendizaje.

Grok Scout aporta descubrimiento social opcional. Grok Director analiza evidencia y puede registrar propuestas pendientes de política RISK/FILTER o challengers de estrategia; no los activa. La política versionada incluye cuatro límites RISK y cinco umbrales FILTER (concentración top-1/top-10, concentración crítica, LP bloqueada y liquidez mínima). FILTER carga la versión activa en cada ciclo; RISK y PAPER utilizan la misma versión para calcular el presupuesto y los límites de simulación. Los parámetros FILTER solo pueden variar dentro de rangos locales explícitos y la concentración crítica siempre debe superar el umbral de advertencia. Una política corrupta bloquea FILTER/RISK: nunca se sustituye silenciosamente por valores por defecto.

## Prompt pack GrokBots

GAT incluye un paquete local de prompts en [agents/llm/prompts](agents/llm/prompts/README.md), adaptado al contexto Solana a partir de los materiales públicos de [GrokBots.trade](https://grokbots.trade/) y [AI Trading Desk](https://github.com/blsssdsavip/ai-trading-desk).

Incluye instrucciones para descubrimiento de memecoins, inteligencia social/narrativas, métricas de launchpads y pools, historial forense de creadores, wallet intelligence, seguridad multicapa, análisis de mercado, control de riesgo, laboratorio de estrategias, revisión PAPER/BI y rutinas de informes. Grok Scout consume descubrimiento, señales sociales y análisis de launchpads; Grok Director consume además forense de creadores y wallet intelligence. Los módulos describen cómo analizar datos cuando existen; no implican que todos los proveedores o launchpads estén conectados. Los informes de mañana, post-mortem y revisión semanal son plantillas; no son tareas programadas.

El contenido escrito original de AI Trading Desk está publicado bajo CC BY 4.0. GAT atribuye la fuente y documenta las adaptaciones en el README del paquete. Los prompts no conceden permisos, no ejecutan operaciones y no sustituyen controles deterministas.

## Requisitos

- Python compatible con `requirements.txt`.
- pip.
- Conexión a Internet para las fuentes configuradas.
- URL RPC Solana para las verificaciones que la requieren.

## Instalación

```bash
python -m pip install -r requirements.txt
cp .env.example .env
```

Configura solo las variables necesarias en `.env`. No compartas el archivo, API keys, credenciales ni claves privadas. Nunca se necesitan seed phrases ni claves privadas para el análisis. Para consultar el presupuesto RPC local sin llamadas de red, ejecuta `python -m ops.helius_rpc_preflight`; el informe no muestra la clave ni verifica su validez ante Helius. Para una validación real de conectividad, ejecuta `python -m ops.helius_rpc_preflight --check-network`: realiza una sola consulta de solo lectura `getHealth`, reservada por el contador (1 crédito estimado), y devuelve únicamente el resultado sanitizado.

### RPC principal de Helius

Define `HELIUS_API_KEY` como secreto de entorno en Codespaces y en el `.env` privado de Oracle. Cuando está presente, GAT construye automáticamente `https://mainnet.helius-rpc.com/?api-key=...` y lo utiliza como endpoint principal para FILTER, LP Verifier y las demás consultas HTTP Solana; también permite derivar el endpoint WSS estándar si el Listener se habilita más adelante y `SOLANA_WS_URL` queda vacío. La clave Helius tiene prioridad sobre `SOLANA_RPC_URL`; esta última se conserva como fallback para otros proveedores cuando no se configura `HELIUS_API_KEY`. No guardes la clave en archivos versionados, prompts, logs ni mensajes.

El plan Free publica actualmente 1 millón de créditos mensuales y un máximo de 10 solicitudes RPC por segundo. La cadencia compartida local de GAT es de 0.5 segundos entre solicitudes dentro de cada proceso. GAT ahora reserva créditos antes de cada solicitud HTTP al endpoint Helius: la mayoría de los métodos RPC conocidos cuestan 1 crédito; `getProgramAccounts` y las APIs DAS conocidas cuestan 10. Métodos no clasificados reservan conservadoramente 10. El cálculo de `getTransactionsForAddress` utiliza el límite solicitado de transacciones completas. El techo mensual interno predeterminado es 900,000 créditos (`GAT_HELIUS_MONTHLY_CREDIT_LIMIT`), dejando 100,000 de margen frente al millón publicado. Al alcanzar el techo, la consulta se bloquea antes de salir. Las reservas se mantienen incluso si falla el transporte, para que reintentos no permitan sobreconsumo. El contador se reinicia al comenzar un nuevo ciclo mensual configurado.

El estado se guarda en `data/helius_rpc_monthly_budget.json`, con bloqueo entre procesos. No borres ese archivo para reiniciar la cuota. Helius renueva el cupo según el ciclo mensual de la cuenta; configura `GAT_HELIUS_CREDIT_CYCLE_START_DAY` con el día de renovación que aparezca en el panel (1 por defecto). El contador se reinicia al comenzar ese ciclo, no necesariamente el día 1 UTC. El contador cubre las llamadas HTTP Helius que pasan por el transporte compartido de GAT; no puede incluir el uso de la misma API key desde otras aplicaciones. No compartas esta clave y compara el contador local con el panel de Helius. `GAT_RPC_MAX_HTTP_REQUESTS` sigue siendo un techo separado de solicitudes por ejecución de FILTER, no un contador mensual de créditos.

La nueva clave no activa el Listener, Wallet Intelligence, PAPER ni trading real. Wallet Intelligence permanece desactivado por defecto. `getTransfersByAddress` requiere Developer o superior; para evitar que una clave Free lo intente por accidente, Wallet Intelligence exige su endpoint explícito `GAT_WALLET_INTELLIGENCE_RPC_URL` y ya no hereda automáticamente la RPC principal. No configures ahí la nueva clave Free. La tabla de precios de Helius indica que Parsed Events cuesta 10 créditos por solicitud y está disponible en todos los planes.

## Ejecución

Desde la raíz del repositorio:

```bash
python main.py
```

El proceso sigue el orden del pipeline mostrado arriba y registra el resultado en `data/`. No habilites PAPER ni Grok por cambiar su valor por defecto sin revisar primero presupuesto, configuración y pruebas.

Dashboard de solo lectura:

```bash
python -m streamlit run dashboard/app.py
```

## Pruebas

```bash
python -m pytest -q
```

CI valida Python 3.12 y 3.14. Las pruebas no habilitan servicios, listener, llamadas reales xAI ni trading real.

## Resultados y auditoría

Los artefactos de `data/` incluyen, según las funciones habilitadas:

- candidatos SCOUT, WATCHLIST y evaluaciones de fuentes;
- resultados FILTER, ANALYST, Opportunity Ranker y RISK;
- autorizaciones EXECUTOR y estado PAPER;
- diario append-only de decisiones por ciclo;
- observaciones de mercado, simulaciones BI y análisis contrafactual.

Los artefactos pueden contener ciclos anteriores. Comprueba siempre timestamps, `cycle_id`, cobertura, estado de fuente y supuestos de fees/slippage antes de interpretar una cifra.

## Inteligencia de wallets (opcional)

GAT incluye investigación on-chain de solo lectura con Helius. Está **desactivada por defecto**. Antes de prepararla en Oracle, ejecuta `python -m ops.wallet_intelligence_preflight`: el preflight es local y de solo lectura, no realiza llamadas a Helius, no imprime credenciales y valida el endpoint, los límites y el presupuesto persistido. La cuota disponible de la cuenta Helius debe confirmarse manualmente en su panel; para cubrir una recolección completa con los límites actuales deben quedar al menos 93 créditos utilizables. No borres `data/wallet_intelligence_budget.json` para reiniciar el límite. El worker solo puede iniciar cuando `GAT_WALLET_INTELLIGENCE_ENABLED=true`, `GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED=true`, existe un endpoint explícito `GAT_WALLET_INTELLIGENCE_RPC_URL` de un plan compatible y el preflight aprueba la configuración. Activa la segunda variable únicamente después de confirmar manualmente al menos 93 créditos utilizables en el panel de Helius; es una declaración explícita del operador, no una consulta automática de cuota. El recolector también bloquea las llamadas directas si esa confirmación falta. La RPC principal Free no se hereda para esta funcionalidad.

La primera versión analiza como máximo un candidato por recolección, hasta 100 transacciones, cinco receptores tempranos, 50 transferencias entrantes por wallet y nueve solicitudes. El límite por consulta Parsed Events Scan es 1,000 transacciones históricas escaneadas y 50 resultados. Helius publica actualmente 10 créditos por llamada Parsed Events; GAT reserva 11 por llamada como margen conservador (33 en las tres consultas de máximo) y 10 créditos por cada 100 transacciones completas devueltas, redondeado hacia arriba y con mínimo 10, y 10 créditos por `getTransfersByAddress`. Con los topes actuales, el peor caso reservado por GAT es 93 créditos por recolección, dentro del techo interno de 150/día. Si se alcanza cualquier límite/página, el informe marca cobertura parcial. Los intentos se contabilizan antes de la llamada y el estado se conserva en disco; si el presupuesto guardado está corrupto, la recolección falla de forma segura. `getTransfersByAddress` requiere un plan de pago Developer o superior; Parsed Events está publicado actualmente como disponible en todos los planes. No se solicita ni activa ningún upgrade.

Un aumento positivo de saldo es un **receptor temprano candidato**, no prueba una compra DEX. El nuevo clasificador cuenta BUY/SELL solo cuando Parsed Events identifica `summary.type=swap` y los mints de entrada/salida prueban dirección; las transferencias no se cuentan como compras. El creador se identifica solo si una instrucción Pump.fun `create`/`create_v2` decodificada contiene el argumento `creator` y la cuenta `mint` exacta. Su historial escanea las instrucciones `create`/`create_v2` del programa Pump.fun (máximo 1,000 transacciones escaneadas y 20 resultados) y filtra el argumento `creator` exacto. Si el escaneo llega al límite, se declara parcial; no se confunde con historial completo. No cubre otros launchpads ni contiene resultados de market cap o PnL. El fee payer no se considera automáticamente el trader ni el creador. Grok Director puede citar el informe mediante `SMART_MONEY`; no puede conceder aprobación FILTER, cambiar Opportunity Ranker ni alterar la autorización de ejecución. Puede proponer ajustes versionados de umbrales FILTER/RISK, que permanecen pendientes hasta superar validaciones independientes. No habilites el proveedor mientras la cuota de Helius esté agotada.

### BI: validación de señales de wallets

El informe `data/bi_wallet_signal_report.json` contrasta la evidencia de wallets con los precios de mercado observados posteriormente. Se refresca después de cada recolección BI de mercado cuando existe `wallet_intelligence_report.json`; esta evaluación es local, de solo lectura y no realiza consultas adicionales a Helius.

La disponibilidad de la señal se ancla a `completed_at` (fin de la recolección), nunca a los antiguos `blockTime` de las transacciones. La entrada usa la última observación no vacía del mismo pool SCOUT, con antigüedad máxima de 600 segundos. Se miden 5m, 15m, 1h, 6h y 24h; el precio de salida es la primera observación posterior al horizonte y debe quedar dentro de una tolerancia de 900 segundos. Sin precio válido o seguimiento suficiente, el horizonte queda sin evaluar; no se inventan retornos.

El resultado neto reutiliza el simulador BI e incluye comisión y slippage configurados en ambos lados. Los receptores tempranos y la presión neta de compras se tratan como candidatos alcistas; un falso positivo significa retorno neto menor o igual a cero. El historial del creador y la financiación compartida son señales contextuales, no predicciones alcistas. El informe compara también el baseline sin señales e indica muestras evaluadas, cobertura, tasas favorables y falsas alarmas.

Para no inflar la evidencia, la evaluación estadística principal utiliza solo la primera recopilación de cada mint; las recopilaciones posteriores se conservan como observaciones longitudinales descriptivas, nunca como mints independientes. Las tasas favorables y de falsos positivos incluyen intervalos de confianza Wilson del 95%. Menos de 30 mints independientes se etiqueta como insuficiente; de 30 a 99, exploratorio; a partir de 100, solo se alcanza el umbral para revisión manual. Estos umbrales son criterios internos de madurez de muestra: no prueban capacidad predictiva, no corrigen sesgos de selección y no autorizan cambios de estrategia. La comparación con mints sin señales es observacional, no causal.

El informe Helius conserva únicamente la última observación por mint, pero BI persiste cada evaluación en `data/bi_wallet_signal_history.jsonl`, con una muestra por mint y `completed_at`. Las evaluaciones posteriores actualizan los horizontes pendientes de esa muestra sin duplicarla ni degradar resultados ya simulados; el historial conserva hasta 10,000 muestras. El informe agregado incluye muestras y mints únicos. Repetir el mismo mint produce observaciones correlacionadas, no muestras independientes. Tampoco constituye evidencia causal ni prueba de rentabilidad futura. Para evitar look-ahead, una vela OHLCV recuperada después de `completed_at` no puede usarse como precio de entrada, aunque sí puede aportar a la medición retrospectiva de precios posteriores. Ningún resultado de este módulo modifica FILTER, Opportunity Ranker, RISK, EXECUTOR o PAPER.

## Prueba aislada en Oracle ARM64

El script `ops/oracle_paper_smoke.sh` valida una instalación aislada en `/opt/gat/releases/<release>` con Python 3.12 y arquitectura `aarch64`. Requiere un `.env` copiado manualmente, propiedad del usuario de servicio y con permisos `600`. Instala dependencias, compila, ejecuta la suite completa y realiza exactamente un ciclo PAPER. Desactiva LIVE, Listener, Grok/xAI, BI remoto y wallet research. No crea ni inicia servicios systemd y rechaza ejecutarse desde `/opt/gat/app`, para preservar la instalación y los datos anteriores.

Para crear el release aislado desde Oracle, ejecutar como usuario `ubuntu` desde el clon existente `/opt/gat/app`:

```bash
git fetch --no-tags origin pull/2/merge
git show FETCH_HEAD:ops/deploy_oracle_release.sh > /tmp/gat-deploy-oracle-release.sh
chmod 700 /tmp/gat-deploy-oracle-release.sh
sudo install -d -o ubuntu -g ubuntu -m 755 /opt/gat/releases
/tmp/gat-deploy-oracle-release.sh
```

El script vuelve a obtener el merge ref del PR #2, crea un directorio nuevo e inmutable por SHA, copia `.env` con modo `600` y ejecuta el smoke test. No hace checkout ni altera el árbol de trabajo o `data/` de `/opt/gat/app`; solo actualiza metadatos dentro de `.git` para descargar el merge ref. No copia la cuenta PAPER antigua ni inicia systemd.

Tras obtener `ORACLE_RELEASE_ID` y un smoke aprobado, la observación prolongada se inicia explícitamente:

```bash
RELEASE_ID="REEMPLAZAR_CON_ORACLE_RELEASE_ID"
sudo install -o root -g root -m 644 \
  "/opt/gat/releases/$RELEASE_ID/ops/gat-paper-release@.service" \
  /etc/systemd/system/gat-paper-release@.service
sudo systemctl daemon-reload
sudo systemctl enable --now "gat-paper-release@$RELEASE_ID.service"
```

La prueba no sustituye la observación PAPER prolongada ni demuestra rentabilidad. Solo valida compatibilidad, arranque y un ciclo controlado. También deja preparado el progreso de 168 horas y ejecuta `ops.paper_preflight` al finalizar.

Para iniciar después la observación prolongada, instala `ops/gat-paper-release@.service` como `/etc/systemd/system/gat-paper-release@.service`, systemd crea `/var/log/gat` para el usuario `ubuntu` mediante `LogsDirectory`; ejecuta `systemctl daemon-reload` y habilita únicamente `gat-paper-release@<release-id>.service`. La unidad tiene su propio directorio de datos y log, ejecuta preflight antes del servicio y mantiene LIVE, Listener, Grok y wallet research desactivados; BI de solo lectura queda habilitado. No reemplaza ni reinicia el servicio anterior.

## Seguridad

Los límites duros y rangos permitidos de RISK/FILTER prevalecen sobre cualquier prompt, análisis del modelo o puntuación de oportunidad. Grok puede proponer ajustes dentro de esos límites, pero una propuesta permanece PENDING hasta superar BACKTEST, SHADOW y PAPER_COMPARISON; la activación no se infiere de la confianza del modelo ni de una recomendación. Las revisiones condicionales conservan su etiqueta de seguridad y, cuando cumplen los criterios explícitos, solo pueden optar a simulación con presupuesto reducido. Datos incompletos, alertas críticas y cotizaciones no válidas permanecen bloqueados.

GAT es software experimental. Los backtests y la simulación no demuestran rentabilidad futura ni protección completa frente a pérdidas.
