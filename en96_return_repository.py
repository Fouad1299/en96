"""
EN96 Ice Bear Kingdom
Return Repository V4
SAFE MODE
"""

import os
import json
import uuid

from supabase import create_client
from en96_bnb_return_verifier import verify_return

TABLE = "en96_bridge_returns"
CHAIN_ID = 56

BRIDGE_ADDRESS = (
    "0x61d5b6af457f2b2f869ef8ace11ec60554f5d1e4"
)

SIGNING_ENABLED = False
RELEASE_ENABLED = False


class ReturnRepositoryError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise ReturnRepositoryError(message)


def get_client():
    url = os.getenv("SUPABASE_URL")
    key = (
        os.getenv("SUPABASE_SECRET_KEY")
        or os.getenv("SUPABASE_KEY")
    )

    require(
        bool(url and key),
        "Supabase configuration missing",
    )

    return create_client(url, key)


def get_return(return_id):
    return_id = str(uuid.UUID(str(return_id)))

    result = (
        get_client()
        .table(TABLE)
        .select("*")
        .eq("id", return_id)
        .limit(1)
        .execute()
    )

    rows = result.data or []

    require(
        len(rows) == 1,
        "Return request not found",
    )

    return rows[0]


def find_return(bridge_address, request_id):
    result = (
        get_client()
        .table(TABLE)
        .select("*")
        .eq("chain_id", CHAIN_ID)
        .eq("bridge_address", bridge_address)
        .eq("request_id", str(request_id))
        .limit(1)
        .execute()
    )

    rows = result.data or []

    return rows[0] if rows else None


def compare_identity(row, verified):
    fields = (
        "chain_id",
        "bridge_address",
        "request_id",
        "bnb_tx_hash",
        "log_index",
        "bnb_sender",
        "stellar_recipient",
        "amount_units",
    )

    for field in fields:
        require(
            str(row.get(field))
            == str(verified.get(field)),
            f"Return identity mismatch: {field}",
        )

    return True


def register_verified_return(
    bnb_tx_hash,
    log_index,
):
    verified = verify_return(
        bnb_tx_hash,
        log_index,
    )

    require(
        verified.get("verified") is True,
        "Return verification failed",
    )

    require(
        verified.get("burn_verified") is True,
        "EN96 burn not verified",
    )

    require(
        verified.get("chain_id") == CHAIN_ID,
        "Wrong source network",
    )

    require(
        verified.get("bridge_address")
        == BRIDGE_ADDRESS,
        "Unexpected bridge address",
    )

    row = find_return(
        verified["bridge_address"],
        verified["request_id"],
    )

    if row is None:
        payload = {
            "chain_id": CHAIN_ID,
            "bridge_address": verified[
                "bridge_address"
            ],
            "request_id": str(
                verified["request_id"]
            ),
            "bnb_tx_hash": verified[
                "bnb_tx_hash"
            ],
            "log_index": verified[
                "log_index"
            ],
            "bnb_sender": verified[
                "bnb_sender"
            ],
            "stellar_recipient": verified[
                "stellar_recipient"
            ],
            "amount_units": verified[
                "amount_units"
            ],
            "status": "pending",
        }

        (
            get_client()
            .table(TABLE)
            .upsert(
                payload,
                on_conflict=(
                    "chain_id,"
                    "bridge_address,"
                    "request_id"
                ),
                ignore_duplicates=True,
            )
            .execute()
        )

        row = find_return(
            verified["bridge_address"],
            verified["request_id"],
        )

    require(
        row is not None,
        "Return registration failed",
    )

    compare_identity(row, verified)

    if row["status"] == "pending":
        (
            get_client()
            .rpc(
                "en96_mark_return_verified",
                {
                    "p_return_id": str(
                        row["id"]
                    )
                },
            )
            .execute()
        )

    row = get_return(row["id"])

    compare_identity(row, verified)

    require(
        row["status"] in (
            "verified",
            "processing",
            "paid",
        ),
        "Return not in an accepted state",
    )

    return {
        "return_id": row["id"],
        "request_id": str(
            row["request_id"]
        ),
        "status": row["status"],
        "amount_units": row[
            "amount_units"
        ],
        "stellar_recipient": row[
            "stellar_recipient"
        ],
        "burn_verified": True,
        "database_registered": True,
        "signing_enabled": False,
        "release_enabled": False,
        "release_authorized": False,
    }


def claim_return(return_id):
    raise ReturnRepositoryError(
        "Processing disabled in SAFE MODE"
    )


def save_signed_transaction(
    *args,
    **kwargs,
):
    raise ReturnRepositoryError(
        "Signing disabled in SAFE MODE"
    )


def finalize_return(
    *args,
    **kwargs,
):
    raise ReturnRepositoryError(
        "Release disabled in SAFE MODE"
    )


def security_status():
    return {
        "project": "EN96 Ice Bear Kingdom",
        "module": "Return Repository V4",
        "chain_id": CHAIN_ID,
        "bridge_address": BRIDGE_ADDRESS,
        "table": TABLE,
        "database_configured": bool(
            os.getenv("SUPABASE_URL")
            and (
                os.getenv(
                    "SUPABASE_SECRET_KEY"
                )
                or os.getenv(
                    "SUPABASE_KEY"
                )
            )
        ),
        "verify_rpc": (
            "en96_mark_return_verified"
        ),
        "claim_rpc": (
            "en96_claim_bridge_return"
        ),
        "save_rpc": (
            "en96_save_return_transaction"
        ),
        "finalize_rpc": (
            "en96_finalize_bridge_return"
        ),
        "direct_update_enabled": False,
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
