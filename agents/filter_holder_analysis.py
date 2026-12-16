def calculate_holder_concentration(report):

    holders = report.get("topHolders") or []
    percentages = []

    for holder in holders:

        if not isinstance(holder, dict):
            continue

        pct = holder.get("pct")

        try:

            if pct is not None:

                value = Decimal(str(pct))

                if (
                    not value.is_finite()
                    or value < 0
                    or value > 100
                ):

                    return {
                        "available": False,
                        "reason": "Invalid holder percentage detected",
                    }

                percentages.append(value)

        except (
            TypeError,
            ValueError,
            InvalidOperation,
        ):
            continue

    if not percentages:

        return {
            "available": False,
            "reason": "Holder percentages unavailable",
        }

    percentages.sort(reverse=True)
    total_reported_pct = sum(percentages)

    if total_reported_pct > Decimal("100.01"):

        return {
            "available": False,
            "reason": (
                f"Inconsistent RugCheck holder percentages: "
                f"{total_reported_pct:.2f}%"
            ),
        }

    return {
        "available": True,
        "top_holder_pct": round(float(percentages[0]), 2),
        "top10_pct": round(float(sum(percentages[:10])), 2),
        "holders_returned": len(percentages),
        "total_reported_pct": round(float(total_reported_pct), 2),
    }


# ============================================================
# TOKEN-2022 EXTENSION SECURITY ANALYSIS
# ============================================================

def analyze_token_2022_extensions(report):

    extensions = report.get("token_extensions")

    if not isinstance(extensions, dict):

        return {
            "available": False,
            "token_program": report.get("tokenProgram"),
            "active_extensions": [],
            "informational_extensions": [],
            "warnings": [
                "Token extension information unavailable"
            ],
            "critical": [],
        }

    active_extensions = []
    informational_extensions = []
    warnings = []
    critical = []

    def extension_present(value):
        return value is not None and value is not False

    if extensions.get("nonTransferable") is True:

        active_extensions.append("nonTransferable")
        critical.append("Token is non-transferable")

    transfer_fee = extensions.get("transferFeeConfig")

    if extension_present(transfer_fee):

        active_extensions.append("transferFeeConfig")

        warnings.append(
            "Transfer fee configuration detected; "
            "fee rates, maximum fees and authorities require verification"
        )

    default_state = extensions.get("defaultAccountState")

    if extension_present(default_state):

        active_extensions.append("defaultAccountState")

        warnings.append(
            "Default account state configuration detected; "
            "account initialization state requires verification"
        )

    permanent_delegate = extensions.get("permanentDelegate")

    if extension_present(permanent_delegate):

        active_extensions.append("permanentDelegate")

        critical.append(
            "Permanent delegate configuration detected; "
            "delegate permissions require verification"
        )

    transfer_hook = extensions.get("transferHook")

    if extension_present(transfer_hook):

        active_extensions.append("transferHook")

        warnings.append(
            "Transfer hook detected; hook program and "
            "upgrade authority require verification"
        )

    mint_close_authority = extensions.get("mintCloseAuthority")

    if extension_present(mint_close_authority):

        active_extensions.append("mintCloseAuthority")
        warnings.append("Mint close authority configuration detected")

    pausable = extensions.get("pausableConfig")

    if extension_present(pausable):

        active_extensions.append("pausableConfig")

        warnings.append(
            "Pausable token configuration detected; "
            "pause authority and current state require verification"
        )

    confidential = extensions.get("confidentialTransferMint")

    if extension_present(confidential):

        active_extensions.append("confidentialTransferMint")
        warnings.append("Confidential transfer configuration detected")

    confidential_fee = extensions.get("confidentialTransferFeeConfig")

    if extension_present(confidential_fee):

        active_extensions.append("confidentialTransferFeeConfig")

        warnings.append(
            "Confidential transfer fee configuration detected"
        )

    interest_bearing = extensions.get("interestBearingConfig")

    if extension_present(interest_bearing):

        active_extensions.append("interestBearingConfig")

        warnings.append(
            "Interest-bearing configuration detected; "
            "rate and authority require verification"
        )

    metadata_pointer = extensions.get("metadataPointer")

    if extension_present(metadata_pointer):

        active_extensions.append("metadataPointer")
        informational_extensions.append("metadataPointer")

    token_metadata = extensions.get("tokenMetadata")

    if extension_present(token_metadata):

        active_extensions.append("tokenMetadata")
        informational_extensions.append("tokenMetadata")

    for extension_name in (
        "groupPointer",
        "groupMemberPointer",
        "tokenGroup",
        "tokenGroupMember",
    ):

        value = extensions.get(extension_name)

        if extension_present(value):

            active_extensions.append(extension_name)
            informational_extensions.append(extension_name)

    scaled_amount = extensions.get("scaledUiAmountConfig")

    if extension_present(scaled_amount):

        active_extensions.append("scaledUiAmountConfig")

        warnings.append(
            "Scaled UI amount configuration detected; "
            "displayed token amounts require verification"
        )

    return {
        "available": True,
        "token_program": report.get("tokenProgram"),
        "active_extensions": active_extensions,
        "informational_extensions": informational_extensions,
        "warnings": warnings,
        "critical": critical,
        "non_transferable": extensions.get("nonTransferable") is True,
        "metadata_pointer": metadata_pointer,
        "token_metadata": token_metadata,
        "extension_count": len(active_extensions),
    }


# ============================================================
# MAIN TOKEN SECURITY ANALYSIS
# ============================================================

from datetime import datetime, timezone

