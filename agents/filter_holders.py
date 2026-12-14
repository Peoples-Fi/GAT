"""Holder concentration primitives with explicit pool/vault exclusions."""
from decimal import Decimal


def collect_verified_pool_vault_exclusions(lp_verification):
    """Collect only independently verified pool PDAs and explicit vault accounts."""
    pools = set()
    vaults = set()
    if not isinstance(lp_verification, dict):
        return {"pool_authorities": [], "vault_accounts": []}

    markets = lp_verification.get("markets")
    if not isinstance(markets, list):
        return {"pool_authorities": [], "vault_accounts": []}

    for item in markets:
        if not isinstance(item, dict):
            continue
        pool = item.get("pool")
        verified = (
            item.get("pool_pda_verified") is True
            or (
                item.get("pool_verified") is True
                and item.get("pair_verified") is True
            )
        )
        if not verified or not isinstance(pool, str) or not pool.strip():
            continue
        pools.add(pool.strip())

        pool_data = item.get("pool_data")
        if isinstance(pool_data, dict):
            for key in (
                "pool_base_token_account",
                "pool_quote_token_account",
                "token_a_vault",
                "token_b_vault",
                "token_x_vault",
                "token_y_vault",
            ):
                value = pool_data.get(key)
                if isinstance(value, str) and value.strip():
                    vaults.add(value.strip())

        for key in ("base_vault", "quote_vault"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                vaults.add(value.strip())
            elif isinstance(value, dict):
                for address_key in ("address", "pubkey", "account"):
                    address = value.get(address_key)
                    if isinstance(address, str) and address.strip():
                        vaults.add(address.strip())

    return {
        "pool_authorities": sorted(pools),
        "vault_accounts": sorted(vaults),
    }


def holder_concentration_from_balances(
    account_balances,
    authority_balances,
    eligible_supply,
):
    """Return concentration over circulating holders, excluding verified pool custody."""
    if (
        isinstance(eligible_supply, bool)
        or not isinstance(eligible_supply, Decimal)
        or not eligible_supply.is_finite()
        or eligible_supply <= 0
    ):
        raise ValueError(
            "Eligible holder supply is unavailable after pool/vault exclusions."
        )

    accounts = sorted(
        account_balances,
        key=lambda item: item["amount"],
        reverse=True,
    )
    authorities = sorted(
        authority_balances.items(),
        key=lambda item: item[1]["amount"],
        reverse=True,
    )
    if not accounts or not authorities:
        raise ValueError("No eligible non-pool holder accounts remain.")

    top1_account_pct = accounts[0]["amount"] / eligible_supply * Decimal("100")
    top20_accounts_pct = sum(
        (item["amount"] for item in accounts[:20]), Decimal("0")
    ) / eligible_supply * Decimal("100")
    top1_authority_pct = (
        authorities[0][1]["amount"] / eligible_supply * Decimal("100")
    )
    top20_authorities_pct = sum(
        (item[1]["amount"] for item in authorities[:20]), Decimal("0")
    ) / eligible_supply * Decimal("100")

    percentages = (
        top1_account_pct,
        top20_accounts_pct,
        top1_authority_pct,
        top20_authorities_pct,
    )
    if any(
        not item.is_finite()
        or item < 0
        or item > Decimal("100.01")
        for item in percentages
    ):
        raise ValueError("Inconsistent eligible holder concentration percentages.")

    return {
        "top1_account_pct": top1_account_pct,
        "top20_accounts_pct": top20_accounts_pct,
        "top1_authority_pct": top1_authority_pct,
        "top20_authorities_pct": top20_authorities_pct,
        "eligible_holder_supply": eligible_supply,
        "eligible_accounts_checked": len(accounts),
        "eligible_authorities_checked": len(authorities),
    }


# Backward-compatible private alias used by existing callers/tests.
_holder_concentration_from_balances = holder_concentration_from_balances
