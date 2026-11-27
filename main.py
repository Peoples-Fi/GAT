from agents import scout
from agents import filter as filter_agent
from agents import analyst
from agents import risk
from agents import executor
from agents import logger


def main():
    print("=" * 60)
    print("GAT | GROK AUTONOMOUS TRADER")
    print(
        "Pipeline: SCOUT -> FILTER -> ANALYST -> "
        "RISK -> EXECUTOR -> LOGGER"
    )
    print("Trading execution: DISABLED")
    print("=" * 60)

    # Fase 1: descubrimiento de tokens.
    print("\n[1/6] Starting SCOUT...")
    scout.main()

    # Fase 2: análisis de seguridad.
    print("\n[2/6] Starting FILTER...")
    filter_agent.main()

    # Fase 3: análisis de oportunidades.
    print("\n[3/6] Starting ANALYST...")
    analyst.main()

    # Fase 4: evaluación de riesgo.
    print("\n[4/6] Starting RISK...")
    risk.main()

    # Fase 5: autorización de simulación.
    print("\n[5/6] Starting EXECUTOR...")
    executor.main()

    # Fase 6: registro histórico.
    print("\n[6/6] Starting LOGGER...")
    logger.main()

    print("\n" + "=" * 60)
    print("GAT | PIPELINE COMPLETED")
    print("Trading execution: DISABLED")
    print("=" * 60)


if __name__ == "__main__":
    main()
