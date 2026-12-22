# GAT Public Market Collector (Helius-independent)

## Purpose

\`agents/bi_public_market_collector.py\` is a read-only collection path for Solana market observations. It is deliberately independent of GAT's Solana RPC and does not import \`config.settings\`, read \`.env\`, inspect \`HELIUS_API_KEY\`, or make RPC calls.

It discovers candidate mints from DEX Screener public feeds, then queries the multi-token endpoint in batches of up to 30 addresses. It records market observations once per minute for a fixed 24-hour window, using one pool identity selected at the first valid observation.

This service does not:
- call Helius or another RPC provider;
- make transaction or wallet queries;
- run SCOUT/FILTER/RISK/ANALYST;
- call Grok or xAI;
- authorize PAPER or LIVE trading.

## Data sources and request limits

The service polls these DEX Screener feeds:
- latest token profiles;
- latest community takeovers;
- latest boosted tokens;
- top boosted tokens.

The first three are polled at most once per 60 seconds; top boosts at most once per 300 seconds. Snapshot requests use \`GET /tokens/v1/solana/{tokenAddresses}\` with at most 30 comma-separated token addresses per request.

DEX Screener's published API reference lists 60 requests/minute for profile, community-takeover, and boost discovery feeds; 300 requests/minute for the multi-token endpoint; and a maximum of 30 addresses in the multi-token request. The collector's normal maximum of 60 tracked mints therefore requires at most two snapshot batch requests per minute, plus the separately rate-limited discovery feeds.

Official reference: https://docs.dexscreener.com/api/reference

DEX Screener lists tokens after they have a liquidity pool and at least one transaction. These discovery feeds are not an exhaustive Solana mint-initiation stream. The resulting dataset is therefore a public-market-discovered cohort, not a census of every token launch.

## Sampling and quality rules

Default operating limits:
- 60 total enrolled mints per collector run;
- at most 60 active tracked mints;
- 60-second discovery interval;
- 60-second snapshot interval;
- batches of 30 token addresses;
- 24-hour window from the first successful market snapshot;
- maximum allowed observation gap for a complete window: 3,600 seconds.

The collector:
1. Accepts only \`chainId=solana\` and a base58-shaped mint address.
2. Chooses the initial pool from returned pairs where the mint is the base token, selecting the highest positive USD liquidity among eligible pairs.
3. Locks that \`pairAddress\` for the full observation window. It never silently switches to a migrated or higher-liquidity pool.
4. Requires a positive price and positive liquidity for the first baseline.
5. Stores subsequent snapshots only when price and liquidity are present and non-negative.
6. Records missing-pair and incomplete-metric attempts in the registry; it does not manufacture observations.
7. Uses the client receive time as \`observed_at\`. DEX Screener's pair response does not provide an exact quote timestamp, so \`price_observed_at\` remains null and \`price_timestamp_quality\` explicitly records that the time is a client-side observation time.
8. Stops tracking after the 24-hour window. The offline labeler decides whether coverage is complete using the same configured rug-label thresholds and gap policy as GAT's existing label module.

One-minute snapshots can still miss a very brief intraminute price/liquidity collapse. This dataset must not be described as transaction-level history or tick data. If that resolution matters, add OHLCV corroboration for selected pools in a later, separately budgeted phase.

## Files written

All files are separate from the existing historical production dataset:
- \`data/bi_public_market_registry.json\`
- \`data/bi_public_market_observations.jsonl\`
- \`data/bi_public_market_discoveries.jsonl\`
- \`data/bi_public_market_outcome_labels.json\` (created only by the offline label builder)

The observations use the existing outcome-label schema fields (\`mint\`, \`observed_at\`, \`price_usd\`, \`liquidity_usd\`, \`market_cap_usd\`, \`volume_1h_usd\`, \`age_hours\`, \`buys_1h\`, \`sells_1h\`, \`source\`). They are stored separately so the original historical dataset and its backup are not overwritten or silently mixed.

The discovery event file uses the event type already recognized by \`agents.bi_outcome_labels._source_map\`.

## Install and operate

Deploy a release containing:
- \`agents/bi_public_market_collector.py\`
- \`ops/gat-public-market-collector@.service\`
- \`ops/build_bi_public_market_labels.py\`

Create the data directory and install the unit:

\`\`\`bash
RELEASE="/opt/gat/releases/RELEASE_ID"
sudo install -d -o ubuntu -g ubuntu -m 700 "$RELEASE/data"
sudo install -o root -g root -m 644 \\
  "$RELEASE/ops/gat-public-market-collector@.service" \\
  /etc/systemd/system/gat-public-market-collector@.service
sudo systemctl daemon-reload
\`\`\`

Start only after validating the new release and its unit:

\`\`\`bash
sudo systemctl enable --now gat-public-market-collector@RELEASE_ID.service
sudo systemctl status gat-public-market-collector@RELEASE_ID.service --no-pager -l
sudo journalctl -u gat-public-market-collector@RELEASE_ID.service -n 80 --no-pager
\`\`\`

Stop without deleting its registry or observations:

\`\`\`bash
sudo systemctl stop gat-public-market-collector@RELEASE_ID.service
\`\`\`

The unit deliberately has no \`EnvironmentFile=\` and does not read \`.env\`. Its only write permission is the release's \`data/\` directory. It runs as \`ubuntu\` with a hardened systemd sandbox.

## Offline labels

After at least 24 hours of collection, run:

\`\`\`bash
cd "$RELEASE"
.venv/bin/python -m ops.build_bi_public_market_labels
\`\`\`

This reads only the \`bi_public_market_*\` files, applies the existing GAT 24-hour outcome-label rules, and writes \`data/bi_public_market_outcome_labels.json\`. It does not overwrite \`bi_outcome_labels.json\`.

\`NOT_RUG_BY_24H\` requires sufficient temporal coverage. A missing observation is not a negative label. A RUG label requires the configured observed price or liquidity drawdown threshold. Review the label report's status distribution and per-mint evidence before admitting cases to any learning dataset.

## Grok usage boundary

The current \`agents/bi_model_trainer.py\` is a separate offline statistical trainer and requires valid, time-aligned Grok A/B Shadow decisions. The public-market collector does not generate those decisions.

This collector produces verified market-history cases that can later be curated for Grok retrieval (for example, a knowledge collection / RAG workflow). Uploading cases to a retrieval collection is not fine-tuning and does not change Grok model weights. Do not claim the Grok model itself has been trained from these records.

The public-market labels remain observational research and must not be connected to FILTER, RISK, ranking, PAPER, or LIVE execution without a separate reviewed change.
