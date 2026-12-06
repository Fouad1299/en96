#![no_std]

use soroban_sdk::{
    contract, contractimpl, contracttype,
    Address, Bytes, BytesN, Env, String,
    xdr::ToXdr,
};
const MAX_RETURN: i128 = 900_000_000_000_000_000;
const CHAIN_ID: u32 = 56;
const MAX_DEADLINE: u64 = 3600;


const VALIDATORS: [[u8; 20]; 3] = [
    [
        0xb8, 0x0e, 0x51, 0xb4, 0x64,
        0xc8, 0xd2, 0xdf, 0x43, 0xb3,
        0x53, 0xe0, 0xdc, 0x09, 0x4c,
        0x02, 0x3d, 0x5e, 0x3c, 0x82,
    ],
    [
        0xcb, 0x48, 0xf4, 0x1a, 0x5e,
        0x3a, 0x93, 0xf7, 0x04, 0x58,
        0x4e, 0x46, 0xcb, 0xfc, 0xad,
        0xb7, 0x77, 0x6d, 0x73, 0x32,
    ],
    [
        0xfc, 0x8b, 0xc1, 0x31, 0x06,
        0xc3, 0xc8, 0x27, 0x42, 0x7d,
        0x40, 0xf6, 0x4f, 0xc1, 0x92,
        0x6a, 0x35, 0x73, 0x9d, 0x66,
    ],
];

#[contracttype]
#[derive(Clone)]
pub enum DataKey {
    Bridge,
    Admin,
    Token,
    Initialized,
    Paused,
    UsedReturn(u64),
    TotalReleased,
}

#[contracttype]
#[derive(Clone)]
pub struct ReturnRequest {
    pub request_id: u64,
    pub bnb_tx_hash: BytesN<32>,
    pub recipient: Address,
    pub amount: i128,
    pub deadline: u64,
}

#[contracttype]
#[derive(Clone)]
pub struct ValidatorSignature {
    pub signature: BytesN<64>,
    pub recovery_id: u32,
}

#[contract]
pub struct EN96StellarVault;

fn bridge_address(env: &Env) -> BytesN<20> {
    env.storage().instance().get(&DataKey::Bridge).expect("Bridge missing")
}

fn admin_address(env: &Env) -> Address {
    env.storage()
        .instance()
        .get(&DataKey::Admin)
        .expect("Not initialized")
}

fn token_address(env: &Env) -> Address {
    env.storage()
        .instance()
        .get(&DataKey::Token)
        .expect("Not initialized")
}

fn extend_instance(env: &Env) {
    env.storage()
        .instance()
        .extend_ttl(100_000, 200_000);
}

fn return_payload(
    env: &Env,
    request: &ReturnRequest,
) -> Bytes {
    (
        String::from_str(env, "EN96_RETURN_V4"),
        CHAIN_ID,
        bridge_address(env),
        env.ledger().network_id(),
        env.current_contract_address(),
        token_address(env),
        request.clone(),
    )
        .to_xdr(env)
}

fn validator_index(
    env: &Env,
    payload: &Bytes,
    signed: &ValidatorSignature,
    validators: &[[u8; 20]; 3],
) -> u32 {
    assert!(
        signed.recovery_id <= 1,
        "Invalid recovery id"
    );

    let raw_digest = env.crypto().keccak256(payload);
    let mut message = Bytes::from_slice(
        env,
        b"\x19Ethereum Signed Message:\n32",
    );
    message.append(&Bytes::from_slice(
        env,
        &raw_digest.to_array(),
    ));
    let digest = env.crypto().keccak256(&message);

    let public_key = env.crypto().secp256k1_recover(
        &digest,
        &signed.signature,
        signed.recovery_id,
    );

    let public_bytes = public_key.to_array();

    assert!(
        public_bytes[0] == 4,
        "Invalid public key"
    );

    let key_bytes = Bytes::from_slice(
        env,
        &public_bytes[1..65],
    );

    let hashed = env.crypto()
        .keccak256(&key_bytes)
        .to_array();

    let mut address = [0u8; 20];
    address.copy_from_slice(&hashed[12..32]);

    for i in 0..3 {
        if address == validators[i] {
            return i as u32;
        }
    }

    panic!("Unauthorized validator");
}

fn verify_signatures(
    env: &Env,
    payload: &Bytes,
    first: &ValidatorSignature,
    second: &ValidatorSignature,
    validators: &[[u8; 20]; 3],
) {
    let a = validator_index(
        env, payload, first, validators
    );

    let b = validator_index(
        env, payload, second, validators
    );

    assert!(a != b, "Duplicate validator");
}

fn validate_request(
    env: &Env,
    request: &ReturnRequest,
) {
    assert!(request.amount > 0, "Invalid amount");

    assert!(
        request.amount <= MAX_RETURN,
        "Amount exceeds limit"
    );

    let now = env.ledger().timestamp();

    assert!(
        request.deadline >= now,
        "Signature expired"
    );

    assert!(
        request.deadline - now <= MAX_DEADLINE,
        "Deadline too far"
    );

    assert!(
        request.request_id > 0,
        "Invalid request id"
    );

    assert!(
        request.bnb_tx_hash.to_array() != [0u8; 32],
        "Invalid transaction hash"
    );

    assert!(
        request.recipient != env.current_contract_address(),
        "Invalid recipient"
    );

    assert!(
        !env.storage().persistent().has(
            &DataKey::UsedReturn(
                request.request_id.clone()
            )
        ),
        "Return already used"
    );
}

fn release_verified(
    env: &Env,
    request: &ReturnRequest,
    first: &ValidatorSignature,
    second: &ValidatorSignature,
    validators: &[[u8; 20]; 3],
) {
    let paused: bool = env.storage()
        .instance()
        .get(&DataKey::Paused)
        .unwrap_or(true);

    assert!(!paused, "Vault paused");

    validate_request(env, request);

    let payload = return_payload(env, request);

    verify_signatures(
        env,
        &payload,
        first,
        second,
        validators,
    );

    let token = token_address(env);

    let client =
        soroban_sdk::token::Client::new(env, &token);

    let vault = env.current_contract_address();

    assert!(
        client.balance(&vault) >= request.amount,
        "Insufficient reserve"
    );

    let key = DataKey::UsedReturn(
        request.request_id.clone()
    );

    env.storage()
        .persistent()
        .set(&key, &true);

    env.storage()
        .persistent()
        .extend_ttl(&key, 100_000, 200_000);

    let total: i128 = env.storage()
        .instance()
        .get(&DataKey::TotalReleased)
        .unwrap_or(0);

    let updated = total
        .checked_add(request.amount)
        .expect("Overflow");

    env.storage()
        .instance()
        .set(&DataKey::TotalReleased, &updated);

    client.transfer(
        &vault,
        &request.recipient,
        &request.amount,
    );

    extend_instance(env);
}

#[contractimpl]
impl EN96StellarVault {
    pub fn __constructor(
        env: Env,
        admin: Address,
        token: Address,
        bridge: BytesN<20>,
    ) {
        admin.require_auth();
        assert!(bridge.to_array() != [0u8; 20], "Invalid bridge");
        env.storage().instance().set(&DataKey::Bridge, &bridge);

        env.storage().instance()
            .set(&DataKey::Admin, &admin);

        env.storage().instance()
            .set(&DataKey::Token, &token);

        env.storage().instance()
            .set(&DataKey::Initialized, &true);

        env.storage().instance()
            .set(&DataKey::Paused, &true);

        env.storage().instance()
            .set(&DataKey::TotalReleased, &0i128);

        extend_instance(&env);
    }

    pub fn is_paused(env: Env) -> bool {
        env.storage()
            .instance()
            .get(&DataKey::Paused)
            .unwrap_or(true)
    }

    pub fn token(env: Env) -> Address {
        token_address(&env)
    }

    pub fn reserve_balance(env: Env) -> i128 {
        let token = token_address(&env);

        soroban_sdk::token::Client::new(
            &env, &token
        )
        .balance(&env.current_contract_address())
    }

    pub fn total_released(env: Env) -> i128 {
        env.storage()
            .instance()
            .get(&DataKey::TotalReleased)
            .unwrap_or(0)
    }

    pub fn status(env: Env) -> String {
        String::from_str(
            &env,
            "V4 - LOCAL DEVELOPMENT",
        )
    }

    pub fn bridge(env: Env) -> BytesN<20> {
        bridge_address(&env)
    }

    pub fn validator(
        env: Env,
        index: u32,
    ) -> BytesN<20> {
        assert!(index < 3, "Invalid index");

        BytesN::from_array(
            &env,
            &VALIDATORS[index as usize],
        )
    }

    pub fn pause(env: Env) {
        admin_address(&env).require_auth();

        env.storage()
            .instance()
            .set(&DataKey::Paused, &true);

        extend_instance(&env);
    }

    pub fn unpause(env: Env) {
        admin_address(&env).require_auth();

        env.storage()
            .instance()
            .set(&DataKey::Paused, &false);

        extend_instance(&env);
    }

    pub fn return_digest(
        env: Env,
        request: ReturnRequest,
    ) -> BytesN<32> {
        let payload =
            return_payload(&env, &request);

        env.crypto()
            .keccak256(&payload)
            .to_bytes()
    }

    pub fn is_return_used(
        env: Env,
        request_id: u64,
    ) -> bool {
        env.storage()
            .persistent()
            .has(&DataKey::UsedReturn(request_id))
    }

    pub fn verify_return(
        env: Env,
        request: ReturnRequest,
        first: ValidatorSignature,
        second: ValidatorSignature,
    ) -> bool {
        validate_request(&env, &request);

        let payload =
            return_payload(&env, &request);

        verify_signatures(
            &env,
            &payload,
            &first,
            &second,
            &VALIDATORS,
        );

        true
    }

    pub fn release_return(
        env: Env,
        request: ReturnRequest,
        first: ValidatorSignature,
        second: ValidatorSignature,
    ) {
        release_verified(
            &env,
            &request,
            &first,
            &second,
            &VALIDATORS,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use soroban_sdk::testutils::Address as _;
    use soroban_sdk::token::{
        StellarAssetClient,
        Client as TokenClient,
    };
    use k256::ecdsa::SigningKey;

    fn setup() -> (Env, Address, Address) {
        let env = Env::default();
        env.mock_all_auths();

        let admin = Address::generate(&env);
        let token_admin = Address::generate(&env);

        let token = env
            .register_stellar_asset_contract_v2(
                token_admin
            )
            .address();

        let vault = env.register(
            EN96StellarVault,
            (&admin, &token, &BytesN::from_array(&env, &[1u8; 20])),
        );

        (env, vault, token)
    }

    fn test_key(n: u8) -> SigningKey {
        SigningKey::from_slice(&[n; 32])
            .expect("Test key")
    }

    fn test_address(
        env: &Env,
        key: &SigningKey,
    ) -> [u8; 20] {
        let public = key
            .verifying_key()
            .to_sec1_point(false);

        let bytes = public.as_bytes();

        let hash = env.crypto()
            .keccak256(
                &Bytes::from_slice(env, &bytes[1..65])
            )
            .to_array();

        let mut address = [0u8; 20];
        address.copy_from_slice(&hash[12..32]);

        address
    }

    fn sign(
        env: &Env,
        key: &SigningKey,
        digest: &BytesN<32>,
    ) -> ValidatorSignature {
        let (signature, recovery_id) = key
            .sign_prehash_recoverable(
                &{
                    let mut message = Bytes::from_slice(
                        env,
                        b"\x19Ethereum Signed Message:\n32",
                    );
                    message.append(&Bytes::from_slice(
                        env,
                        &digest.to_array(),
                    ));
                    env.crypto().keccak256(&message).to_array()
                }
            );

        let mut raw = [0u8; 64];
        raw.copy_from_slice(&signature.to_bytes());

        ValidatorSignature {
            signature: BytesN::from_array(env, &raw),
            recovery_id: recovery_id.to_byte() as u32,
        }
    }

    fn request(env: &Env) -> ReturnRequest {
        ReturnRequest {
            request_id: 1,
            bnb_tx_hash: BytesN::from_array(
                env, &[2u8; 32]
            ),
            recipient: Address::generate(env),
            amount: 10_000_000,
            deadline: env.ledger().timestamp() + 600,
        }
    }

    #[test]
    fn starts_paused() {
        let (env, vault, token) = setup();

        let client = EN96StellarVaultClient::new(
            &env, &vault
        );

        assert!(client.is_paused());
        assert_eq!(client.token(), token);
        assert_eq!(client.reserve_balance(), 0);
        assert_eq!(client.total_released(), 0);
    }

    #[test]
    fn rejects_unauthorized_validator() {
        let (env, vault, _) = setup();

        let client = EN96StellarVaultClient::new(
            &env, &vault
        );

        let req = request(&env);
        let digest = client.return_digest(&req);

        let signature = sign(
            &env, &test_key(7), &digest
        );

        assert!(
            client.try_verify_return(
                &req,
                &signature,
                &signature,
            ).is_err()
        );
    }

    #[test]
    fn rejects_release_while_paused() {
        let (env, vault, _) = setup();

        let client = EN96StellarVaultClient::new(
            &env, &vault
        );

        let req = request(&env);
        let digest = client.return_digest(&req);

        let signature = sign(
            &env, &test_key(7), &digest
        );

        assert!(
            client.try_release_return(
                &req,
                &signature,
                &signature,
            ).is_err()
        );
    }

    #[test]
    fn releases_with_two_test_validators() {
        let (env, vault, token) = setup();

        let client = EN96StellarVaultClient::new(
            &env, &vault
        );

        let req = request(&env);

        let k1 = test_key(1);
        let k2 = test_key(2);
        let k3 = test_key(3);

        let validators = [
            test_address(&env, &k1),
            test_address(&env, &k2),
            test_address(&env, &k3),
        ];

        StellarAssetClient::new(&env, &token)
            .mint(&vault, &20_000_000);

        client.unpause();

        let digest = client.return_digest(&req);

        let first = sign(&env, &k1, &digest);
        let second = sign(&env, &k2, &digest);

        env.as_contract(&vault, || {
            release_verified(
                &env,
                &req,
                &first,
                &second,
                &validators,
            );
        });

        assert!(client.is_return_used(
            &req.request_id
        ));

        assert_eq!(
            client.reserve_balance(),
            10_000_000
        );

        assert_eq!(
            client.total_released(),
            10_000_000
        );

        assert_eq!(
            TokenClient::new(&env, &token)
                .balance(&req.recipient),
            10_000_000
        );
    }

    #[test]
    #[should_panic]
    fn rejects_duplicate_validator() {
        let (env, vault, _) = setup();

        let client = EN96StellarVaultClient::new(
            &env, &vault
        );

        let req = request(&env);

        let k1 = test_key(1);
        let k2 = test_key(2);
        let k3 = test_key(3);

        let validators = [
            test_address(&env, &k1),
            test_address(&env, &k2),
            test_address(&env, &k3),
        ];

        let digest = client.return_digest(&req);
        let first = sign(&env, &k1, &digest);

        env.as_contract(&vault, || {
            let payload = return_payload(
                &env, &req
            );

            verify_signatures(
                &env,
                &payload,
                &first,
                &first,
                &validators,
            );
        });
    }

    #[test]
    #[should_panic]
    fn rejects_replayed_return() {
        let (env, vault, token) = setup();

        let client = EN96StellarVaultClient::new(
            &env, &vault
        );

        let req = request(&env);

        let k1 = test_key(1);
        let k2 = test_key(2);
        let k3 = test_key(3);

        let validators = [
            test_address(&env, &k1),
            test_address(&env, &k2),
            test_address(&env, &k3),
        ];

        StellarAssetClient::new(&env, &token)
            .mint(&vault, &30_000_000);

        client.unpause();

        let digest = client.return_digest(&req);

        let first = sign(&env, &k1, &digest);
        let second = sign(&env, &k2, &digest);

        env.as_contract(&vault, || {
            release_verified(
                &env,
                &req,
                &first,
                &second,
                &validators,
            );
        });

        assert!(client.is_return_used(
            &req.request_id
        ));

        env.as_contract(&vault, || {
            release_verified(
                &env,
                &req,
                &first,
                &second,
                &validators,
            );
        });
    }
}
