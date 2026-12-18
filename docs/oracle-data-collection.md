# GAT — servicio continuo de recolección BI en Oracle

## Propósito

Esta unidad ejecuta el servicio continuo de GAT para recolectar evidencia sin operar PAPER ni LIVE. Usa el pipeline periódico existente para que SCOUT alimente las observaciones y etiquetas; el Listener se mantiene conectado, pero sus eventos no disparan ciclos adicionales.

## Perfil de ejecución

- **GAT_LISTENER_ENABLED=true**
- **GAT_BI_LISTENER_INCUBATOR_ENABLED=true**
- **GAT_LISTENER_FEEDS_PIPELINE=false**
- **GAT_BI_MARKET_DATA_ENABLED=true**
- **GAT_BI_OUTCOME_LABELS_ENABLED=true**
- Grok/LLM, Wallet Intelligence, entrenamiento BI y revisión de pesos desactivados.
- PAPER y LIVE desactivados explícitamente.

Los ciclos normales siguen el intervalo periódico GAT_CYCLE_INTERVAL_SECONDS (por defecto, 300 segundos). Los eventos del Listener únicamente registran lanzamientos; no se encolan para lanzar ciclos inmediatos. El recolector de checkpoints de la incubadora y el recolector de OHLCV trabajan como tareas de fondo después del primer ciclo.

## Instalación preparada

El instalador ops/install_oracle_data_collection_release.sh:

1. Comprueba SHA-256, resuelve `SHA256SUMS` relativo al directorio del instalador, valida raíz del ZIP, rutas, enlaces simbólicos y archivos privados.
2. Valida antes del backup el `.env` de `/opt/gat/releases/c6ab088ca345/.env`: propietario/permisos, huella Helius esperada y coincidencia de clave con el RPC Z2.
3. Rechaza sobrescribir una release existente.
4. Crea un backup de /opt/gat/app/data.
5. Extrae en una release nueva bajo /opt/gat/releases/<id>.
6. Copia el .env privado y los datos al release; no cambia /opt/gat/app.
7. Crea el virtualenv, instala dependencias y ejecuta pip check/compileall; corre la suite completa con data/ vacío y sin .env, limpia artefactos de prueba y solo después copia .env y los datos respaldados.
8. No instala, habilita ni inicia unidades systemd.

No usar ops/install_oracle_release.sh para esta operación: ese instalador ejecuta un smoke test PAPER de un ciclo y un preflight Grok.

## Despliegue manual después de validar la release

El artefacto de GitHub Actions contiene el ZIP, SHA256SUMS y una copia externa del instalador.

En Oracle, ejecutar como ubuntu desde el directorio donde se copiaron los tres archivos:

\`\`\`bash
bash install_oracle_data_collection_release.sh gat-oracle-data-collection-source-<sha12>.zip SHA256SUMS
\`\`\`

La salida proporciona ORACLE_RELEASE_ID y ORACLE_RELEASE_PATH. Antes de instalar la unidad, verificar que GAT_PAPER_TRADING_ENABLED=false está forzado por el template y que no existen variables systemd contradictorias.

La unidad fuente es ops/systemd/gat-data-collection@.service. Instalarla manualmente, validar con systemd-analyze verify y systemctl show, y revisar que no se active PAPER/LIVE. Habilitar/iniciar el servicio es un paso operativo separado; el instalador no lo hace.

## Archivos de datos esperados

- data/market_observations.jsonl
- data/market_ohlcv.jsonl
- data/bi_outcome_labels.json
- data/bi_listener_incubator.json
- archivos de estado/cobertura auxiliares BI.

La tasa de recolección debe medirse desde bi_outcome_labels.json (summary.mints_labeled) dividida entre días efectivos de servicio. No interpretar el dataset observacional como muestra aleatoria: conserva sesgo de selección de SCOUT y feeds de descubrimiento.

## Seguridad

No copiar claves a scripts, comandos ni logs. El servicio no recibe permisos de escritura fuera de la carpeta data del release. No se implementa LIVE, firma ni envío de transacciones.

## Verificación operativa posterior a la instalación

Antes de instalar o activar systemd, comprobar la configuración efectiva de la release: `GAT_LISTENER_ENABLED=true`, `GAT_BI_LISTENER_INCUBATOR_ENABLED=true`, `GAT_LISTENER_FEEDS_PIPELINE=false`, ciclos periódicos de 300 segundos, incubadora cada 60 segundos, BI Market Data y Outcome Labels activos, y Grok/PAPER/LIVE desactivados. Validar también que la unidad use únicamente `ReadWritePaths=/opt/gat/releases/<id>/data`. No habilitar ni iniciar el servicio como parte del instalador.

El instalador valida el host Z2 de Helius, la huella de la API key y ejecuta exactamente una consulta getHealth de solo lectura antes de dejar la release preparada.
