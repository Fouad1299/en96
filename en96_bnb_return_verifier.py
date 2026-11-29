
"""
EN96 Ice Bear Kingdom
BNB -> Classic Stellar Reserve
Return Verifier V4
READ ONLY - SAFE MODE
"""

import os
import re
import base64
import binascii

from eth_utils import keccak
from eth_abi import decode, encode

from en96_bnb_bridge_reader import rpc


CHAIN_ID = 56

BRIDGE_ADDRESS = os.getenv(
    "EN96_BNB_V4_BRIDGE_ADDRESS", ""
).strip().lower()

TOKEN_ADDRESS = (
    "0x086d9b199e4f7027ab631dcd64491c1f2b52e703"
)

DECIMALS = 7
MAX_RETURN_UNITS = 1_000_000 * 10**DECIMALS

MIN_CONFIRMATIONS = 64

SIGNING_ENABLED = False
RELEASE_ENABLED = False

ADDRESS_PATTERN = re.compile(
    r"^0x[0-9a-f]{40}$"
)

HASH_PATTERN = re.compile(
    r"^0x[0-9a-f]{64}$"
)

STELLAR_PATTERN = re.compile(
    r"^G[A-Z2-7]{55}$"
)

RETURN_TOPIC = "0x" + keccak(
    text="ReturnRequested(uint256,address,string,uint256)"
).hex()

TRANSFER_TOPIC = "0x" + keccak(
    text="Transfer(address,address,uint256)"
).hex()

ZERO_TOPIC = "0x" + "0" * 64


class ReturnVerificationError(Exception):
    pass


def require(condition, message):

    if not condition:
        raise ReturnVerificationError(message)


def valid_stellar_address(address):

    if not isinstance(address, str):
        return False

    if not STELLAR_PATTERN.fullmatch(address):
        return False

    try:
        raw = base64.b32decode(address)

        if len(raw) != 35 or raw[0] != 48:
            return False

        checksum = binascii.crc_hqx(
            raw[:-2], 0
        ).to_bytes(2, "little")

        return raw[-2:] == checksum

    except (ValueError, binascii.Error):
        return False


def contract_call(
    address,
    signature,
    arguments=b"",
    block="latest",
):

    selector = keccak(
        text=signature
    )[:4]

    result = rpc(
        "eth_call",
        [
            {
                "to": address,
                "data": "0x" + (
                    selector + arguments
                ).hex(),
            },
            block,
        ],
    )

    require(
        isinstance(result, str)
        and result.startswith("0x"),
        "Invalid contract response",
    )

    return bytes.fromhex(result[2:])


def verify_configuration():

    require(
        ADDRESS_PATTERN.fullmatch(
            BRIDGE_ADDRESS
        ) is not None,
        "V4 mainnet bridge not configured",
    )

    require(
        int(BRIDGE_ADDRESS, 16) != 0,
        "Zero bridge address",
    )

    chain_id = int(
        rpc("eth_chainId", []), 16
    )

    require(
        chain_id == CHAIN_ID,
        "Wrong BNB network",
    )

    code = rpc(
        "eth_getCode",
        [BRIDGE_ADDRESS, "latest"],
    )

    require(
        bool(code) and code != "0x",
        "Bridge contract not found",
    )

    token = decode(
        ["address"],
        contract_call(
            BRIDGE_ADDRESS,
            "token()",
        ),
    )[0].lower()

    require(
        token == TOKEN_ADDRESS,
        "Unexpected bridge token",
    )

    domain = decode(
        [
            "bytes1",
            "string",
            "string",
            "uint256",
            "address",
            "bytes32",
            "uint256[]",
        ],
        contract_call(
            BRIDGE_ADDRESS,
            "eip712Domain()",
        ),
    )

    require(
        domain[1] == "EN96BridgeV4"
        and domain[2] == "1"
        and domain[3] == CHAIN_ID
        and domain[4].lower() == BRIDGE_ADDRESS,
        "Unexpected EIP712 domain",
    )

    linked_bridge = decode(
        ["address"],
        contract_call(
            TOKEN_ADDRESS,
            "bridge()",
        ),
    )[0].lower()

    require(
        linked_bridge == BRIDGE_ADDRESS,
        "Token not linked to V4",
    )

    return True


def verify_return(
    bnb_tx_hash,
    log_index,
):

    verify_configuration()

    require(
        isinstance(bnb_tx_hash, str),
        "Invalid transaction hash",
    )

    tx_hash = bnb_tx_hash.strip().lower()

    require(
        HASH_PATTERN.fullmatch(tx_hash)
        is not None,
        "Invalid BNB transaction hash",
    )

    require(
        type(log_index) is int
        and log_index >= 0,
        "Invalid log index",
    )

    receipt = rpc(
        "eth_getTransactionReceipt",
        [tx_hash],
    )

    require(
        isinstance(receipt, dict),
        "Transaction receipt not found",
    )

    require(
        receipt.get(
            "transactionHash", ""
        ).lower() == tx_hash,
        "Transaction hash mismatch",
    )

    require(
        receipt.get("status") == "0x1",
        "BNB transaction failed",
    )

    block_number = int(
        receipt["blockNumber"], 16
    )

    block_hash = receipt[
        "blockHash"
    ].lower()

    latest = int(
        rpc("eth_blockNumber", []), 16
    )

    confirmations = latest - block_number + 1

    require(
        confirmations >= MIN_CONFIRMATIONS,
        "Waiting for BNB confirmations",
    )

    block = rpc(
        "eth_getBlockByNumber",
        [hex(block_number), False],
    )

    require(
        isinstance(block, dict)
        and block.get(
            "hash", ""
        ).lower() == block_hash,
        "BNB block mismatch or reorganization",
    )

    logs = receipt.get("logs", [])

    matching_logs = [
        item for item in logs
        if int(item["logIndex"], 16)
        == log_index
    ]

    require(
        len(matching_logs) == 1,
        "Return event not found",
    )

    event = matching_logs[0]

    require(
        event.get("removed") is not True,
        "Removed blockchain event",
    )

    require(
        event.get(
            "address", ""
        ).lower() == BRIDGE_ADDRESS,
        "Wrong return event contract",
    )

    require(
        event.get(
            "transactionHash", ""
        ).lower() == tx_hash,
        "Event transaction mismatch",
    )

    require(
        event.get(
            "blockHash", ""
        ).lower() == block_hash,
        "Event block mismatch",
    )

    topics = [
        value.lower()
        for value in event.get("topics", [])
    ]

    require(
        len(topics) == 3
        and topics[0] == RETURN_TOPIC,
        "Invalid return event",
    )

    request_id = int(topics[1], 16)

    require(
        request_id > 0,
        "Invalid return request ID",
    )

    sender_value = int(topics[2], 16)

    require(
        0 < sender_value < 2**160,
        "Invalid BNB sender",
    )

    sender = "0x" + format(
        sender_value, "040x"
    )

    recipient, amount = decode(
        ["string", "uint256"],
        bytes.fromhex(event["data"][2:]),
    )

    require(
        valid_stellar_address(recipient),
        "Invalid Stellar recipient",
    )

    require(
        0 < amount <= MAX_RETURN_UNITS,
        "Invalid return amount",
    )

    stored = decode(
        [
            "address",
            "uint256",
            "string",
            "uint256",
        ],
        contract_call(
            BRIDGE_ADDRESS,
            "getReturnRequest(uint256)",
            encode(
                ["uint256"],
                [request_id],
            ),
            hex(block_number),
        ),
    )

    require(
        stored[0].lower() == sender
        and stored[1] == amount
        and stored[2] == recipient,
        "Stored return request mismatch",
    )

    require(
        stored[3] == int(
            block["timestamp"], 16
        ),
        "Return timestamp mismatch",
    )

    sender_topic = (
        "0x" + sender[2:].rjust(64, "0")
    )

    matching_burns = []

    for item in logs:

        if item.get(
            "address", ""
        ).lower() != TOKEN_ADDRESS:
            continue

        if item.get("removed") is True:
            continue

        burn_topics = [
            value.lower()
            for value in item.get("topics", [])
        ]

        if burn_topics != [
            TRANSFER_TOPIC,
            sender_topic,
            ZERO_TOPIC,
        ]:
            continue

        burn_amount = decode(
            ["uint256"],
            bytes.fromhex(item["data"][2:]),
        )[0]

        if burn_amount == amount:
            matching_burns.append(item)

    require(
        len(matching_burns) == 1,
        "Matching EN96 burn not found",
    )

    require(
        int(
            matching_burns[0]["logIndex"], 16
        ) < log_index,
        "Unexpected burn event order",
    )

    final_block = rpc(
        "eth_getBlockByNumber",
        [hex(block_number), False],
    )

    require(
        isinstance(final_block, dict)
        and final_block.get(
            "hash", ""
        ).lower() == block_hash,
        "BNB block changed during verification",
    )

    whole, fraction = divmod(
        amount, 10**DECIMALS
    )

    return {
        "project": "EN96 Ice Bear Kingdom",
        "verified": True,
        "chain_id": CHAIN_ID,
        "bridge_address": BRIDGE_ADDRESS,
        "token_address": TOKEN_ADDRESS,
        "request_id": request_id,
        "bnb_tx_hash": tx_hash,
        "log_index": log_index,
        "bnb_sender": sender,
        "stellar_recipient": recipient,
        "amount_units": amount,
        "amount_en96": (
            f"{whole}.{fraction:07d}"
        ),
        "block_number": block_number,
        "block_hash": block_hash,
        "confirmations": confirmations,
        "burn_verified": True,
        "return_key": (
            f"{CHAIN_ID}:"
            f"{BRIDGE_ADDRESS}:"
            f"{request_id}"
        ),
        "custody_type": (
            "classic_stellar_account"
        ),
        "soroban_enabled": False,
        "signing_enabled": False,
        "release_enabled": False,
        "release_authorized": False,
        "mode": "READ ONLY",
    }


if __name__ == "__main__":

    import json

    print(
        json.dumps(
            {
                "project": "EN96 Ice Bear Kingdom",
                "module": "BNB Return Verifier V4",
                "chain_id": CHAIN_ID,
                "bridge_configured": bool(
                    BRIDGE_ADDRESS
                ),
                "minimum_confirmations": (
                    MIN_CONFIRMATIONS
                ),
                "signing_enabled": False,
                "release_enabled": False,
                "release_authorized": False,
                "mode": "SAFE MODE",
            },
            indent=2,
        )
    )
