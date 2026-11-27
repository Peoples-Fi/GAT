# GAT v1.0.0
## Grok Autonomous Trader

Sistema de análisis e inteligencia para identificar y evaluar oportunidades
en tokens de Solana.

## 1. Estado del proyecto

- Versión: 1.0.0
- Estado: primera versión funcional.
- Modo: SECURITY ANALYSIS ONLY.
- Trading real: DESHABILITADO.
- Envío de órdenes reales: NO IMPLEMENTADO.
- Capital de referencia para el análisis de riesgo: $40.

GAT no debe considerarse un sistema validado para operar con dinero real.

## 2. Arquitectura

El pipeline principal está compuesto por:

1. SCOUT: descubre y filtra candidatos de Solana.
2. FILTER: analiza riesgos de seguridad y liquidez.
3. ANALYST: evalúa las oportunidades que superan los filtros.
4. RISK: determina la elegibilidad para simulación.
5. EXECUTOR: valida las autorizaciones de simulación, sin enviar órdenes.
6. LOGGER: registra el estado de las ejecuciones.

El proyecto también incluye un dashboard de monitoreo.

## 3. Requisitos

- Python 3.14 o compatible con las dependencias.
- pip.
- Conexión a Internet.
- Una URL RPC de Solana para las consultas que la requieren.

## 4. Instalación

Instalar las dependencias:

    python -m pip install -r requirements.txt

Crear el archivo de configuración local:

    cp .env.example .env

Configurar SOLANA_RPC_URL en el archivo .env.

No compartir el archivo .env ni publicar claves privadas o credenciales.

## 5. Ejecutar GAT

Desde la carpeta raíz del proyecto:

    python main.py

El pipeline ejecuta los agentes en el orden definido por main.py.

Los resultados se guardan en la carpeta data/.

## 6. Dashboard

Iniciar el panel de monitoreo:

    python -m streamlit run dashboard/app.py

El dashboard es de solo lectura. Permite consultar resultados,
estado de los agentes e historial de ejecuciones.

No habilita operaciones reales.

## 7. Pruebas

Ejecutar la suite completa:

    python -m pytest -q

Última verificación registrada durante el desarrollo de v1.0.0:

    101 passed in 0.34s

Esta cifra corresponde a la ejecución de pruebas realizada durante
el cierre de esta versión.

## 8. Archivos de resultados

Los principales archivos generados en data/ son:

- scout_candidates.json
- filter_results.json
- analyst_results.json
- risk_results.json
- execution_results.json
- gat_history.jsonl

Los archivos pueden contener resultados de ejecuciones anteriores.
Se debe comprobar su fecha de modificación antes de interpretarlos
como resultados actuales.

## 9. Limitaciones conocidas

- SCOUT puede terminar sin candidatos que cumplan los umbrales.
- FILTER combina fuentes externas y verificaciones RPC, pero no
  garantiza la detección de todos los rugpulls.
- La verificación de bloqueos de liquidez depende del protocolo
  y de la disponibilidad de datos verificables.
- RISK no implementa todavía un control persistente completo
  de pérdidas diarias, exposición total y posiciones abiertas.
- EXECUTOR funciona en modo de simulación y no envía órdenes.
- El dashboard muestra datos almacenados; no garantiza que todos
  los archivos correspondan a la última ejecución.

## 10. Política de seguridad

La ejecución de operaciones reales debe permanecer deshabilitada.

No introducir claves privadas ni habilitar transacciones reales
como parte de esta versión.

GAT v1.0.0 es una versión de análisis y simulación, no una garantía
de rentabilidad ni de protección total frente a pérdidas.
