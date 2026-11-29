"""
EN96 Ice Bear Kingdom
Stellar Return Worker V4
SAFE MODE - RELEASE DISABLED
"""

import json
import hashlib

from decimal import Decimal

from stellar_sdk import (
    Asset,
    Server,
    Network,
    TransactionBuilder,
    StrKey,
)

from en96_bnb_return_verifier import verify_return

from en96_return_repository import (
    register_verified_return,
    get_return,
    compare_identity,
)

HORIZON_URL = "https://horizon.stellar.org"

ASSET_CODE = "EN96"

ASSET_ISSUER = (
    "GCUGIICUGBFC3KBPIFYAMPNA7OVJHGY277TNYTZUSG7EVVUCVACH3OGB"
)

RESERVE_ACCOUNT = (
    "GCLZAUUMJHXSEGO5KQEIX5IMEVW3766CRG5TFR4PPUKTR5JUYXJDFM4O"
)

BRIDGE_ADDRESS = (
    "0x61d5b6af457f2b2f869ef8ace11ec60554f5d1e4"
)

CHAIN_ID = 56
DECIMALS = 7
UNIT = 10**DECIMALS

MAX_RETURN_UNITS = 1_000_000 * UNIT

SIGNING_ENABLED = False
RELEASE_ENABLED = False

server = Server(horizon_url=HORIZON_URL)

asset = Asset(
    ASSET_CODE,
    ASSET_ISSUER,
)


class ReturnWorkerError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise ReturnWorkerError(message)


def get_account(address):
    require(
        StrKey.is_valid_ed25519_public_key(
            address
        ),
        "Invalid Stellar account",
    )

    return server.accounts().account_id(
        address
    ).call()


def get_asset_balance(account):
    matches = [
        balance
        for balance in account.get(
            "balances", []
        )
        if balance.get("asset_code")
        == ASSET_CODE
        and balance.get("asset_issuer")
        == ASSET_ISSUER
    ]

    require(
        len(matches) == 1,
        "EN96 trustline not found",
    )

    balance = matches[0]

    require(
        balance.get("is_authorized") is True,
        "EN96 trustline not authorized",
    )

    return balance


def verify_recipient(address, amount):
    require(
        address not in (
            RESERVE_ACCOUNT,
            ASSET_ISSUER,
        ),
        "Restricted Stellar recipient",
    )

    account = get_account(address)
    balance = get_asset_balance(account)

    current = Decimal(balance["balance"])
    limit = Decimal(balance["limit"])

    buying_liabilities = Decimal(
        balance.get("buying_liabilities", "0")
    )

    require(
        limit - current - buying_liabilities
        >= amount,
        "Recipient trustline limit exceeded",
    )

    return True


def verify_reserve(amount):
    account = get_account(RESERVE_ACCOUNT)
    balance = get_asset_balance(account)

    current = Decimal(balance["balance"])

    liabilities = Decimal(
        balance.get("selling_liabilities", "0")
    )

    available = current - liabilities

    require(
        available >= amount,
        "Insufficient EN96 reserve",
    )

    return available


def prepare_return_transaction(
    bnb_tx_hash,
    log_index,
):
    verified = verify_return(
        bnb_tx_hash,
        log_index,
    )

    require(
        verified.get("verified") is True,
        "BNB return not verified",
    )

    require(
        verified.get("burn_verified") is True,
        "BNB burn not verified",
    )

    require(
        verified.get("chain_id") == CHAIN_ID,
        "Invalid source network",
    )

    require(
        verified.get("bridge_address")
        == BRIDGE_ADDRESS,
        "Unexpected bridge address",
    )

    units = verified["amount_units"]

    require(
        type(units) is int
        and 0 < units <= MAX_RETURN_UNITS,
        "Invalid return amount",
    )

    amount = Decimal(units) / Decimal(UNIT)
    amount_text = format(amount, ".7f")

    recipient = verified["stellar_recipient"]

    registered = register_verified_return(
        bnb_tx_hash,
        log_index,
    )

    row = get_return(
        registered["return_id"]
    )

    compare_identity(row, verified)

    require(
        row["status"] == "verified",
        "Return already processing or completed",
    )

    require(
        row.get("stellar_signed_xdr") is None
        and row.get("stellar_prepared_tx_hash") is None
        and row.get("stellar_tx_hash") is None
        and row.get("stellar_prepared_at") is None
        and row.get("paid_at") is None,
        "Return transaction already exists",
    )

    verify_recipient(
        recipient,
        amount,
    )

    reserve_available = verify_reserve(amount)

    source = server.load_account(
        RESERVE_ACCOUNT
    )

    base_fee = max(
        100,
        server.fetch_base_fee(),
    )

    memo_hash = hashlib.sha256(
        verified["return_key"].encode("utf-8")
    ).digest()

    transaction = (
        TransactionBuilder(
            source_account=source,
            network_passphrase=(
                Network.PUBLIC_NETWORK_PASSPHRASE
            ),
            base_fee=base_fee,
        )
        .add_hash_memo(memo_hash)
        .append_payment_op(
            destination=recipient,
            asset=asset,
            amount=amount_text,
        )
        .set_timeout(300)
        .build()
    )

    latest_row = get_return(row["id"])

    compare_identity(
        latest_row,
        verified,
    )

    require(
        latest_row["status"] == "verified"
        and latest_row.get("stellar_signed_xdr") is None
        and latest_row.get("stellar_prepared_tx_hash") is None
        and latest_row.get("stellar_tx_hash") is None
        and latest_row.get("stellar_prepared_at") is None
        and latest_row.get("paid_at") is None,
        "Return state changed during preparation",
    )

    return {
        "project": "EN96 Ice Bear Kingdom",
        "network": "Stellar Mainnet",
        "status": "PREPARED_UNSIGNED",
        "return_id": row["id"],
        "return_key": verified["return_key"],
        "chain_id": CHAIN_ID,
        "bridge_address": BRIDGE_ADDRESS,
        "request_id": verified["request_id"],
        "bnb_tx_hash": verified["bnb_tx_hash"],
        "log_index": log_index,
        "stellar_source": RESERVE_ACCOUNT,
        "stellar_recipient": recipient,
        "asset_code": ASSET_CODE,
        "asset_issuer": ASSET_ISSUER,
        "amount_units": units,
        "amount_en96": amount_text,
        "reserve_available": format(
            reserve_available, ".7f"
        ),
        "unsigned_xdr": transaction.to_xdr(),
        "stellar_prepared_tx_hash": (
            transaction.hash_hex()
        ),
        "memo_hash": memo_hash.hex(),
        "burn_verified": True,
        "recipient_verified": True,
        "reserve_balance_verified": True,
        "database_registered": True,
        "database_replay_guard_connected": True,
        "atomic_claim_completed": False,
        "global_coverage_verified": False,
        "signing_enabled": False,
        "release_enabled": False,
        "release_authorized": False,
    }


def sign_return_transaction(*args, **kwargs):
    raise ReturnWorkerError(
        "Signing disabled in SAFE MODE"
    )


def submit_return_transaction(*args, **kwargs):
    raise ReturnWorkerError(
        "Release disabled in SAFE MODE"
    )


def security_status():
    return {
        "project": "EN96 Ice Bear Kingdom",
        "module": "Stellar Return Worker V4",
        "network": "Stellar Mainnet",
        "chain_id": CHAIN_ID,
        "bridge_address": BRIDGE_ADDRESS,
        "asset": ASSET_CODE,
        "issuer": ASSET_ISSUER,
        "reserve": RESERVE_ACCOUNT,
        "decimals": DECIMALS,
        "max_return_en96": "1000000.0000000",
        "database_repository_linked": True,
        "database_connection_verified": False,
        "atomic_claim_enabled": False,
        "soroban_enabled": False,
        "signing_enabled": SIGNING_ENABLED,
        "release_enabled": RELEASE_ENABLED,
        "release_authorized": False,
        "mode": "SAFE MODE",
    }


if __name__ == "__main__":
    print(
        json.dumps(
            security_status(),
            indent=2,
        )
    )