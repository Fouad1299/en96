#!/usr/bin/env python3
"""
EN96 Ice Bear Kingdom
V4 Cross-Chain Reserve Coverage
READ ONLY - SAFE MODE
"""

import json
import sys
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone

from en96_reserve_proof_provider import build_report

from en96_bnb_bridge_v4_reader import (
    read_bridge_status,
    MAX_SUPPLY_UNITS,
    MAX_DEPOSIT_UNITS,
    MAX_RETURN_UNITS,
)

DECIMALS = 7
UNIT = 10**DECIMALS

SIGNING_ENABLED = False
MINTING_ENABLED = False
RELEASE_ENABLED = False


class ReserveCheckError(Exception):
    pass


def to_units(value):

    try:
        amount = Decimal(str(value))

        if not amount.is_finite():
            raise ReserveCheckError(
                "Non-finite amount"
            )

        if amount < 0:
            raise ReserveCheckError(
                "Negative amount"
            )

        units = amount * UNIT

        if units != units.to_integral_value():
            raise ReserveCheckError(
                "Invalid EN96 precision"
            )

        return int(units)

    except (InvalidOperation, ValueError) as exc:
        raise ReserveCheckError(
            "Invalid EN96 amount"
        ) from exc


def format_en96(units):

    sign = "-" if units < 0 else ""

    whole, fraction = divmod(
        abs(units), UNIT
    )

    return f"{sign}{whole}.{fraction:07d}"


def require_uint(value, name):

    if type(value) is not int or value < 0:
        raise ReserveCheckError(
            f"Invalid {name}"
        )

    return value


def build_coverage_report():

    bridge_before = read_bridge_status()

    if bridge_before.get("status") != "OK":
        raise ReserveCheckError(
            "BNB bridge verification failed"
        )

    if bridge_before.get("chain_id") != 56:
        raise ReserveCheckError(
            "Wrong BNB network"
        )

    if bridge_before.get("bridge_version") != "V4":
        raise ReserveCheckError(
            "Wrong bridge version"
        )

    if not bridge_before.get("validators_match"):
        raise ReserveCheckError(
            "Validator configuration mismatch"
        )

    stellar = build_report()

    if stellar.get("network") != "Stellar Mainnet":
        raise ReserveCheckError(
            "Wrong Stellar network"
        )

    if stellar.get("asset_code") != "EN96":
        raise ReserveCheckError(
            "Wrong Stellar asset"
        )

    if stellar.get("asset_issuer") != (
        "GCUGIICUGBFC3KBPIFYAMPNA7OVJHGY277TNYTZUSG7EVVUCVACH3OGB"
    ):
        raise ReserveCheckError(
            "Wrong EN96 issuer"
        )

    if stellar.get("reserve_account") != (
        "GCLZAUUMJHXSEGO5KQEIX5IMEVW3766CRG5TFR4PPUKTR5JUYXJDFM4O"
    ):
        raise ReserveCheckError(
            "Wrong Stellar reserve"
        )

    reserve_units = to_units(
        stellar["reserve_balance_en96"]
    )

    selling_liabilities = to_units(
        stellar["selling_liabilities_en96"]
    )

    available_reserve = (
        reserve_units - selling_liabilities
    )

    if available_reserve < 0:
        raise ReserveCheckError(
            "Invalid available reserve"
        )

    bridge_after = read_bridge_status()

    if bridge_after.get("status") != "OK":
        raise ReserveCheckError(
            "Second bridge verification failed"
        )

    stable_fields = (
        "bridge_address",
        "bridge_code_hash",
        "token_address",
        "token_code_hash",
        "bridge_owner",
        "token_owner",
        "bridge_paused",
        "bridge_configured",
        "mint_paused",
        "validator_epoch",
        "validators",
        "outstanding_units",
        "total_supply_units",
        "return_nonce",
    )

    for field in stable_fields:

        if bridge_before.get(field) != bridge_after.get(field):
            raise ReserveCheckError(
                f"Bridge state changed: {field}"
            )

    outstanding = require_uint(
        bridge_after["outstanding_units"],
        "outstanding supply",
    )

    total_supply = require_uint(
        bridge_after["total_supply_units"],
        "total supply",
    )

    return_nonce = require_uint(
        bridge_after["return_nonce"],
        "return nonce",
    )

    # Conservative upper bound:
    # Every historical return is treated as unpaid
    # until its Stellar settlement is independently
    # verified.
    #
    # No database status alone can reduce this bound.

    return_liability_upper_bound = (
        return_nonce * MAX_RETURN_UNITS
    )

    required_reserve = (
        outstanding
        + return_liability_upper_bound
    )

    reserve_margin = (
        available_reserve
        - required_reserve
    )

    issues = []
    warnings = []

    if reserve_units > MAX_SUPPLY_UNITS:
        issues.append(
            "Reserve exceeds declared maximum supply"
        )

    if outstanding > MAX_SUPPLY_UNITS:
        issues.append(
            "Outstanding exceeds maximum supply"
        )

    if total_supply > outstanding:
        issues.append(
            "Token supply exceeds bridge accounting"
        )

    if selling_liabilities > 0:
        issues.append(
            "Reserve has selling liabilities"
        )

    if reserve_margin < 0:
        issues.append(
            "Conservative reserve coverage insufficient"
        )

    if return_nonce > 0:
        warnings.append(
            "Historical returns treated as unpaid"
        )

    if total_supply < outstanding:
        warnings.append(
            "Outstanding exceeds token supply; "
            "possible direct token burns"
        )

    if not bridge_after.get("bridge_configured"):
        warnings.append(
            "V4 token binding not completed"
        )

    if not bridge_after.get("bridge_paused"):
        warnings.append(
            "Bridge is not paused"
        )

    if not bridge_after.get("mint_paused"):
        warnings.append(
            "Token minting is not paused"
        )

    if not stellar.get("custody_lock_proven"):
        warnings.append(
            "Independent custody lock not proven"
        )

    warnings.append(
        "Independent contract bytecode verification required"
    )

    warnings.append(
        "Cross-chain snapshots are not atomic"
    )

    coverage_observed = (
        reserve_margin >= 0
        and not issues
    )

    return {
        "schema_version": "1.0",
        "project": "EN96 Ice Bear Kingdom",
        "bridge_version": "V4",
        "checked_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),

        "stellar_network": "Stellar Mainnet",
        "bnb_network": "BNB Smart Chain Mainnet",
        "bnb_chain_id": 56,

        "stellar_reserve": stellar["reserve_account"],
        "stellar_issuer": stellar["asset_issuer"],

        "bridge_address": bridge_after["bridge_address"],
        "token_address": bridge_after["token_address"],

        "stellar_last_modified_ledger": stellar.get(
            "last_modified_ledger"
        ),

        "bnb_block_before": bridge_before["block_number"],
        "bnb_block_after": bridge_after["block_number"],

        "max_supply_en96": format_en96(
            MAX_SUPPLY_UNITS
        ),

        "max_deposit_en96": format_en96(
            MAX_DEPOSIT_UNITS
        ),

        "max_return_en96": format_en96(
            MAX_RETURN_UNITS
        ),

        "reserve_balance_en96": format_en96(
            reserve_units
        ),

        "selling_liabilities_en96": format_en96(
            selling_liabilities
        ),

        "available_reserve_en96": format_en96(
            available_reserve
        ),

        "bnb_total_supply_en96": format_en96(
            total_supply
        ),

        "bnb_outstanding_en96": format_en96(
            outstanding
        ),

        "return_nonce": return_nonce,

        "return_liability_upper_bound_en96": format_en96(
            return_liability_upper_bound
        ),

        "required_reserve_upper_bound_en96": format_en96(
            required_reserve
        ),

        "reserve_margin_en96": format_en96(
            reserve_margin
        ),

        "reserve_coverage_observed": coverage_observed,

        "exact_unpaid_returns_verified": False,
        "reserve_coverage_verified": False,
        "custody_lock_proven": False,
        "bytecode_identity_verified": False,

        "bridge_paused": bridge_after["bridge_paused"],
        "mint_paused": bridge_after["mint_paused"],
        "bridge_configured": bridge_after["bridge_configured"],

        "issues": issues,
        "warnings": warnings,

        "status": (
            "COVERAGE_OBSERVED_NOT_AUTHORIZED"
            if coverage_observed
            else "RESERVE_ALERT"
        ),

        "mode": "READ ONLY",
        "soroban_enabled": False,
        "signing_enabled": False,
        "minting_enabled": False,
        "release_enabled": False,
        "mint_authorized": False,
        "release_authorized": False,
    }


def main():

    try:

        report = build_coverage_report()

        print(json.dumps(
            report,
            indent=2,
            ensure_ascii=False,
        ))

        if report["issues"]:
            return 1

        return 0

    except Exception as exc:

        print(json.dumps({
            "project": "EN96 Ice Bear Kingdom",
            "bridge_version": "V4",
            "status": "VERIFICATION_ERROR",
            "error": str(exc),
            "reserve_coverage_verified": False,
            "custody_lock_proven": False,
            "signing_enabled": False,
            "minting_enabled": False,
            "release_enabled": False,
            "mint_authorized": False,
            "release_authorized": False,
        }, indent=2))

        return 1


if __name__ == "__main__":
    sys.exit(main())
