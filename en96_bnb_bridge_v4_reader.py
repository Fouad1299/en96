"""
EN96 Ice Bear Kingdom
BNB Bridge V4 Reader
READ ONLY - BNB Smart Chain Mainnet
Classic Stellar Reserve - NO SOROBAN
"""

import json
import os
import re
from urllib.request import Request, urlopen
from eth_utils import keccak

CHAIN_ID = 56
DECIMALS = 7
UNIT = 10**DECIMALS

MAX_SUPPLY_UNITS = 90_000_000_000 * UNIT
MAX_DEPOSIT_UNITS = 1_000_000 * UNIT
MAX_RETURN_UNITS = 1_000_000 * UNIT

SIGNING_ENABLED = False
MINTING_ENABLED = False
RELEASE_ENABLED = False

BRIDGE_ADDRESS = os.getenv(
    "EN96_BNB_BRIDGE_V4_ADDRESS", ""
).strip().lower()

TOKEN_ADDRESS = (
    "0x086d9b199e4f7027ab631dcd64491c1f2b52e703"
)

RPC_URL = os.getenv(
    "EN96_BNB_RPC_URL",
    "https://bsc-dataseed.bnbchain.org"
)

EXPECTED_VALIDATORS = {
    "0xb80e51b464c8d2df43b353e0dc094c023d5e3c82",
    "0xcb48f41a5e3a93f704584e46cbfcadb7776d7332",
    "0xfc8bc13106c3c827427d40f64fc1926a35739d66",
}

ZERO_ADDRESS = "0x" + "0" * 40


class BridgeReaderError(Exception):
    pass


def validate_address(address):

    if not isinstance(address, str):
        raise BridgeReaderError("Invalid address")

    address = address.lower()

    if not re.fullmatch(r"0x[0-9a-f]{40}", address):
        raise BridgeReaderError("Invalid BNB address")

    if address == ZERO_ADDRESS:
        raise BridgeReaderError("Zero address rejected")

    return address


def verify_config():

    if not BRIDGE_ADDRESS:
        raise BridgeReaderError(
            "V4 mainnet address not configured"
        )

    validate_address(BRIDGE_ADDRESS)

    if BRIDGE_ADDRESS == TOKEN_ADDRESS:
        raise BridgeReaderError(
            "Bridge cannot equal token address"
        )

    if BRIDGE_ADDRESS == (
        "0x376edf142106274fe7db370475aa761f1ec0bc21"
    ):
        raise BridgeReaderError(
            "Old V3 bridge address rejected"
        )

    if BRIDGE_ADDRESS == (
        "0xef9f1ace83dfbb8f559da621f4aea72c6eb10ebf"
    ):
        raise BridgeReaderError(
            "Local Remix bridge address rejected"
        )


def rpc(method, params):

    allowed_methods = {
        "eth_chainId",
        "eth_blockNumber",
        "eth_getBlockByNumber",
        "eth_getCode",
        "eth_call",
    }

    if method not in allowed_methods:
        raise BridgeReaderError(
            "RPC method not permitted"
        )

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }

    request = Request(
        RPC_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(request, timeout=20) as response:
            result = json.load(response)

    except Exception as exc:
        raise BridgeReaderError(
            "BNB RPC connection failed"
        ) from exc

    if not isinstance(result, dict):
        raise BridgeReaderError("Invalid RPC response")

    if "error" in result:
        raise BridgeReaderError(str(result["error"]))

    if "result" not in result:
        raise BridgeReaderError("Missing RPC result")

    return result["result"]


def verify_network():

    chain_id = int(rpc("eth_chainId", []), 16)

    if chain_id != CHAIN_ID:
        raise BridgeReaderError("Wrong BNB network")

    return chain_id


def verify_contract(address, block):

    address = validate_address(address)

    code = rpc("eth_getCode", [address, block])

    if (
        not isinstance(code, str)
        or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})+", code)
    ):
        raise BridgeReaderError(
            "Contract code not found"
        )

    return "0x" + keccak(
        bytes.fromhex(code[2:])
    ).hex()


def read_contract(
    signature,
    arguments="",
    block="latest",
    address=None,
):

    target = validate_address(
        address or BRIDGE_ADDRESS
    )

    if not re.fullmatch(r"[0-9a-fA-F]*", arguments):
        raise BridgeReaderError("Invalid ABI arguments")

    if len(arguments) % 64 != 0:
        raise BridgeReaderError("Invalid ABI length")

    selector = keccak(text=signature)[:4].hex()

    result = rpc(
        "eth_call",
        [
            {
                "to": target,
                "data": "0x" + selector + arguments,
            },
            block,
        ],
    )

    if (
        not isinstance(result, str)
        or not re.fullmatch(r"0x[0-9a-fA-F]{64}", result)
    ):
        raise BridgeReaderError(
            "Invalid contract response"
        )

    return int(result, 16)


def read_bool(
    signature,
    arguments="",
    block="latest",
    address=None,
):

    value = read_contract(
        signature,
        arguments,
        block,
        address,
    )

    if value not in (0, 1):
        raise BridgeReaderError(
            "Invalid boolean result"
        )

    return bool(value)


def read_address(
    signature,
    arguments="",
    block="latest",
    address=None,
):

    value = read_contract(
        signature,
        arguments,
        block,
        address,
    )

    if not 0 <= value < 2**160:
        raise BridgeReaderError(
            "Invalid address encoding"
        )

    return "0x" + format(value, "040x")


def read_validator(index, block="latest"):

    if type(index) is not int or not 0 <= index <= 2:
        raise BridgeReaderError(
            "Invalid validator index"
        )

    return validate_address(
        read_address(
            "validatorList(uint256)",
            format(index, "064x"),
            block,
        )
    )


def format_en96(units):

    whole, fraction = divmod(units, UNIT)

    return f"{whole}.{fraction:07d}"


def read_bridge_status():

    verify_config()

    chain_id = verify_network()

    block = rpc("eth_blockNumber", [])

    snapshot = rpc(
        "eth_getBlockByNumber",
        [block, False],
    )

    if not snapshot or not snapshot.get("hash"):
        raise BridgeReaderError(
            "Block snapshot unavailable"
        )

    block_hash = snapshot["hash"]

    bridge_code_hash = verify_contract(
        BRIDGE_ADDRESS, block
    )

    token_code_hash = verify_contract(
        TOKEN_ADDRESS, block
    )

    paused = read_bool(
        "paused()", block=block
    )

    epoch = read_contract(
        "validatorEpoch()", block=block
    )

    outstanding = read_contract(
        "outstanding()", block=block
    )

    return_nonce = read_contract(
        "returnNonce()", block=block
    )

    max_supply = read_contract(
        "MAX_SUPPLY()", block=block
    )

    max_deposit = read_contract(
        "MAX_DEPOSIT()", block=block
    )

    max_return = read_contract(
        "MAX_RETURN()", block=block
    )

    bridge_token = read_address(
        "token()", block=block
    )

    bridge_owner = read_address(
        "owner()", block=block
    )

    token_owner = read_address(
        "owner()",
        block=block,
        address=TOKEN_ADDRESS,
    )

    token_decimals = read_contract(
        "decimals()",
        block=block,
        address=TOKEN_ADDRESS,
    )

    token_cap = read_contract(
        "cap()",
        block=block,
        address=TOKEN_ADDRESS,
    )

    total_supply = read_contract(
        "totalSupply()",
        block=block,
        address=TOKEN_ADDRESS,
    )

    token_bridge = read_address(
        "bridge()",
        block=block,
        address=TOKEN_ADDRESS,
    )

    bridge_configured = read_bool(
        "bridgeConfigured()",
        block=block,
        address=TOKEN_ADDRESS,
    )

    mint_paused = read_bool(
        "mintPaused()",
        block=block,
        address=TOKEN_ADDRESS,
    )

    validators = [
        read_validator(index, block)
        for index in range(3)
    ]

    validator_checks = []

    for address in validators:

        active = read_bool(
            "validators(address)",
            address[2:].rjust(64, "0"),
            block,
        )

        validator_checks.append({
            "address": address,
            "active": active,
        })

    validators_match = (
        len(set(validators)) == 3
        and set(validators) == EXPECTED_VALIDATORS
        and all(
            item["active"]
            for item in validator_checks
        )
    )

    issues = []

    if epoch < 1:
        issues.append("Invalid validator epoch")

    if not validators_match:
        issues.append("Validator mismatch")

    if max_supply != MAX_SUPPLY_UNITS:
        issues.append("Bridge supply limit mismatch")

    if max_deposit != MAX_DEPOSIT_UNITS:
        issues.append("Deposit limit mismatch")

    if max_return != MAX_RETURN_UNITS:
        issues.append("Return limit mismatch")

    if token_decimals != DECIMALS:
        issues.append("Token decimals mismatch")

    if token_cap != MAX_SUPPLY_UNITS:
        issues.append("Token cap mismatch")

    if bridge_token != TOKEN_ADDRESS:
        issues.append("Wrong bridge token")

    if outstanding > MAX_SUPPLY_UNITS:
        issues.append("Outstanding exceeds limit")

    if total_supply > MAX_SUPPLY_UNITS:
        issues.append("Token supply exceeds limit")

    if total_supply > outstanding:
        issues.append("Supply exceeds bridge accounting")

    if bridge_owner == ZERO_ADDRESS:
        issues.append("Bridge owner missing")

    if token_owner == ZERO_ADDRESS:
        issues.append("Token owner missing")

    if bridge_configured:
        if token_bridge != BRIDGE_ADDRESS:
            issues.append("Token linked to wrong bridge")
    else:
        if token_bridge != ZERO_ADDRESS:
            issues.append("Inconsistent token bridge")

        if not paused or not mint_paused:
            issues.append("Unsafe unconfigured state")

        if outstanding != 0 or total_supply != 0:
            issues.append("Unexpected initial supply")

    final_snapshot = rpc(
        "eth_getBlockByNumber",
        [block, False],
    )

    if (
        not final_snapshot
        or final_snapshot.get("hash") != block_hash
    ):
        raise BridgeReaderError(
            "Block changed during verification"
        )

    return {
        "project": "EN96 Ice Bear Kingdom",
        "bridge_version": "V4",
        "network": "BNB Smart Chain Mainnet",
        "chain_id": chain_id,
        "block_number": int(block, 16),
        "block_hash": block_hash,
        "bridge_address": BRIDGE_ADDRESS,
        "bridge_code_hash": bridge_code_hash,
        "token_address": TOKEN_ADDRESS,
        "token_code_hash": token_code_hash,
        "bridge_owner": bridge_owner,
        "token_owner": token_owner,
        "contract_exists": True,
        "bridge_paused": paused,
        "bridge_configured": bridge_configured,
        "token_bridge": token_bridge,
        "mint_paused": mint_paused,
        "validator_epoch": epoch,
        "validators": validator_checks,
        "validators_match": validators_match,
        "decimals": token_decimals,
        "max_supply_en96": format_en96(max_supply),
        "max_deposit_en96": format_en96(max_deposit),
        "max_return_en96": format_en96(max_return),
        "outstanding_units": outstanding,
        "outstanding_en96": format_en96(outstanding),
        "total_supply_units": total_supply,
        "total_supply_en96": format_en96(total_supply),
        "return_nonce": return_nonce,
        "issues": issues,
        "status": "OK" if not issues else "ERROR",
        "mode": "READ ONLY",
        "soroban_enabled": False,
        "bytecode_identity_verified": False,
        "reserve_coverage_verified": False,
        "custody_lock_proven": False,
        "signing_enabled": False,
        "minting_enabled": False,
        "release_enabled": False,
        "mint_authorized": False,
        "release_authorized": False,
    }


if __name__ == "__main__":

    try:

        result = read_bridge_status()

        print(json.dumps(result, indent=2))

        if result["status"] != "OK":
            raise SystemExit(1)

    except Exception as exc:

        print(json.dumps({
            "bridge_version": "V4",
            "status": "ERROR",
            "error": str(exc),
            "signing_enabled": False,
            "minting_enabled": False,
            "release_enabled": False,
            "mint_authorized": False,
            "release_authorized": False,
        }, indent=2))

        raise SystemExit(1)
