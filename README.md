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

Configura solo las variables necesarias en `.env`. No compartas el archivo, API keys, credenciales ni claves privadas. Nunca se necesitan seed phrases ni claves privadas para el análisis.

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

GAT incluye investigación on-chain de solo lectura con Helius. Está **desactivada por defecto**. Solo se ejecuta en el servicio continuo cuando `GAT_WALLET_INTELLIGENCE_ENABLED=true` y la URL RPC HTTPS corresponde a Helius. Puede reutilizar `SOLANA_RPC_URL` o usar `GAT_WALLET_INTELLIGENCE_RPC_URL`.

La primera versión analiza como máximo un candidato por recolección, hasta 100 transacciones, cinco receptores tempranos, 50 transferencias entrantes por wallet y nueve solicitudes. El límite por consulta Parsed Events Scan es 1,000 transacciones históricas escaneadas y 50 resultados, con un coste reservado de 11 créditos por llamada (10 + 1 página). Helius publica 10 créditos por cada 100 transacciones completas devueltas, redondeado hacia arriba y con mínimo 10, y 10 créditos por `getTransfersByAddress`; con los topes actuales el peor caso estimado del ciclo es 93 créditos, dentro del techo de 150/día. Si se alcanza cualquier límite/página, el informe marca cobertura parcial. Los intentos se contabilizan antes de la llamada y el estado se conserva en disco; si el presupuesto guardado está corrupto, la recolección falla de forma segura. Parsed Events y `getTransfersByAddress` requieren un plan de pago Developer o superior; no se solicita ni activa ningún upgrade.

Un aumento positivo de saldo es un **receptor temprano candidato**, no prueba una compra DEX. El nuevo clasificador cuenta BUY/SELL solo cuando Parsed Events identifica `summary.type=swap` y los mints de entrada/salida prueban dirección; las transferencias no se cuentan como compras. El creador se identifica solo si una instrucción Pump.fun `create`/`create_v2` decodificada contiene el argumento `creator` y la cuenta `mint` exacta. Su historial escanea las instrucciones `create`/`create_v2` del programa Pump.fun (máximo 1,000 transacciones escaneadas y 20 resultados) y filtra el argumento `creator` exacto. Si el escaneo llega al límite, se declara parcial; no se confunde con historial completo. No cubre otros launchpads ni contiene resultados de market cap o PnL. El fee payer no se considera automáticamente el trader ni el creador. Grok Director puede citar el informe mediante `SMART_MONEY`; no puede conceder aprobación FILTER, cambiar Opportunity Ranker ni alterar la autorización de ejecución. Puede proponer ajustes versionados de umbrales FILTER/RISK, que permanecen pendientes hasta superar validaciones independientes. No habilites el proveedor mientras la cuota de Helius esté agotada.

### BI: validación de señales de wallets

El informe `data/bi_wallet_signal_report.json` contrasta la evidencia de wallets con los precios de mercado observados posteriormente. Se refresca después de cada recolección BI de mercado cuando existe `wallet_intelligence_report.json`; esta evaluación es local, de solo lectura y no realiza consultas adicionales a Helius.

La disponibilidad de la señal se ancla a `completed_at` (fin de la recolección), nunca a los antiguos `blockTime` de las transacciones. La entrada usa la última observación no vacía del mismo pool SCOUT, con antigüedad máxima de 600 segundos. Se miden 5m, 15m, 1h, 6h y 24h; el precio de salida es la primera observación posterior al horizonte y debe quedar dentro de una tolerancia de 900 segundos. Sin precio válido o seguimiento suficiente, el horizonte queda sin evaluar; no se inventan retornos.

El resultado neto reutiliza el simulador BI e incluye comisión y slippage configurados en ambos lados. Los receptores tempranos y la presión neta de compras se tratan como candidatos alcistas; un falso positivo significa retorno neto menor o igual a cero. El historial del creador y la financiación compartida son señales contextuales, no predicciones alcistas. El informe compara también el baseline sin señales e indica muestras evaluadas, cobertura, tasas favorables y falsas alarmas.

Para no inflar la evidencia, la evaluación estadística principal utiliza solo la primera recopilación de cada mint; las recopilaciones posteriores se conservan como observaciones longitudinales descriptivas, nunca como mints independientes. Las tasas favorables y de falsos positivos incluyen intervalos de confianza Wilson del 95%. Menos de 30 mints independientes se etiqueta como insuficiente; de 30 a 99, exploratorio; a partir de 100, solo se alcanza el umbral para revisión manual. Estos umbrales son criterios internos de madurez de muestra: no prueban capacidad predictiva, no corrigen sesgos de selección y no autorizan cambios de estrategia. La comparación con mints sin señales es observacional, no causal.

El informe Helius conserva únicamente la última observación por mint, pero BI persiste cada evaluación en `data/bi_wallet_signal_history.jsonl`, con una muestra por mint y `completed_at`. Las evaluaciones posteriores actualizan los horizontes pendientes de esa muestra sin duplicarla ni degradar resultados ya simulados; el historial conserva hasta 10,000 muestras. El informe agregado incluye muestras y mints únicos. Repetir el mismo mint produce observaciones correlacionadas, no muestras independientes. Tampoco constituye evidencia causal ni prueba de rentabilidad futura. Para evitar look-ahead, una vela OHLCV recuperada después de `completed_at` no puede usarse como precio de entrada, aunque sí puede aportar a la medición retrospectiva de precios posteriores. Ningún resultado de este módulo modifica FILTER, Opportunity Ranker, RISK, EXECUTOR o PAPER.

## Prueba aislada en Oracle ARM64

El script `ops/oracle_paper_smoke.sh` valida una instalación aislada en `/opt/gat/releases/<release>` con Python 3.12 y arquitectura `aarch64`. Requiere un `.env` copiado manualmente, propiedad de ubuntu y con permisos `600`. Instala dependencias, compila, ejecuta la suite completa y realiza exactamente un ciclo PAPER. Mantiene LIVE, Listener y wallet research desactivados. Requiere Grok/xAI configurado en `.env`, ejecuta una prueba real de conectividad de una sola respuesta y habilita Grok Scout para el ciclo PAPER; las respuestas xAI no se almacenan y el preflight no usa herramientas.

La instalación Oracle existente en `/opt/gat/app` puede ser una copia de archivos sin metadatos Git. Por ello, el despliegue recomendado utiliza el paquete de release generado por CI, sin requerir un clon GitHub ni credenciales GitHub en Oracle.

### Obtener el paquete probado

1. Esperar que CI termine en verde para Python 3.12 y 3.14.
2. Abrir la ejecución de GitHub Actions correspondiente al PR y descargar el artefacto `gat-oracle-release-<sha>`.
3. El ZIP contiene `gat-oracle-release.tar.gz` y `install_oracle_release_artifact.sh`. El archivo comprimido contiene el commit SHA probado y no incluye `.env`, datos locales ni el entorno virtual.

Transferir el ZIP a Oracle por SCP desde PowerShell:

```powershell
scp -i "$env:USERPROFILE\Downloads\ssh-key-2026-12-03.key" `
  "$env:USERPROFILE\Downloads\gat-oracle-release-<sha>.zip" `
  ubuntu@<IP_PUBLICA>:/home/ubuntu/
```

### Instalar y probar en Oracle

Ejecutar como usuario `ubuntu`:

```bash
mkdir -p "$HOME/gat-oracle-artifact"
python3.12 -m zipfile -e "$HOME/gat-oracle-release-<sha>.zip" "$HOME/gat-oracle-artifact"
chmod 700 "$HOME/gat-oracle-artifact/install_oracle_release_artifact.sh"
bash "$HOME/gat-oracle-artifact/install_oracle_release_artifact.sh"
```

El instalador valida el SHA, rutas y tipos de archivos del paquete, limita su tamaño, comprueba la arquitectura ARM64 y los permisos de `.env`, crea un directorio nuevo en `/opt/gat/releases/<sha12>` y copia allí el `.env` con modo `600`. Después ejecuta el smoke test. No necesita Git, no hace checkout y no modifica `/opt/gat/app/data` ni los servicios anteriores. Si el destino ya existe, aborta sin sobrescribirlo.

El smoke test incluye autenticación real con xAI, la suite completa de pruebas en Oracle y exactamente un ciclo PAPER. Si termina correctamente, deja preparada la sesión de observación de 168 horas, pero no inicia systemd.

### Iniciar la observación PAPER prolongada

Solo después de un smoke aprobado, y como acción separada:

```bash
RELEASE_ID="REEMPLAZAR_CON_ORACLE_RELEASE_ID"
sudo install -o root -g root -m 644 \
  "/opt/gat/releases/$RELEASE_ID/ops/gat-paper-release@.service" \
  /etc/systemd/system/gat-paper-release@.service
sudo systemctl daemon-reload
sudo systemctl enable --now "gat-paper-release@$RELEASE_ID.service"
```

La unidad utiliza un directorio de datos y un log independientes. Mantiene LIVE, Listener y wallet research desactivados; Grok Scout queda habilitado mediante xAI con un límite local de una búsqueda por día UTC; BI de solo lectura queda habilitado. El Grok Director sigue siendo invocable explícitamente y no forma parte del ciclo automático. No reemplaza ni reinicia el servicio anterior.

La prueba no sustituye la observación PAPER prolongada ni demuestra rentabilidad futura.

## Seguridad

Los límites duros y rangos permitidos de RISK/FILTER prevalecen sobre cualquier prompt, análisis del modelo o puntuación de oportunidad. Grok puede proponer ajustes dentro de esos límites, pero una propuesta permanece PENDING hasta superar BACKTEST, SHADOW y PAPER_COMPARISON; la activación no se infiere de la confianza del modelo ni de una recomendación. Las revisiones condicionales conservan su etiqueta de seguridad y, cuando cumplen los criterios explícitos, solo pueden optar a simulación con presupuesto reducido. Datos incompletos, alertas críticas y cotizaciones no válidas permanecen bloqueados.

GAT es software experimental. Los backtests y la simulación no demuestran rentabilidad futura ni protección completa frente a pérdidas.
