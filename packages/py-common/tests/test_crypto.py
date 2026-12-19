from __future__ import annotations

import uuid

import pytest

from interviewer_common.crypto import (
    CryptoError,
    InMemoryKeyStore,
    KeyNotFoundError,
    LocalKeyProvider,
    blind_index,
    create_org_key,
    decode_key,
    encode_key,
    generate_key,
    load_org_cipher,
    normalise_email,
    shred_org_key,
)


@pytest.fixture
def provider() -> LocalKeyProvider:
    return LocalKeyProvider(generate_key())


def test_round_trip(provider: LocalKeyProvider) -> None:
    store = InMemoryKeyStore()
    org = uuid.uuid4()
    cipher = create_org_key(provider, store, org)
    blob = cipher.encrypt("asha@example.com", field="candidate.email")
    assert b"asha" not in blob
    reloaded = load_org_cipher(provider, store, org)
    assert reloaded.decrypt(blob, field="candidate.email") == "asha@example.com"


def test_ciphertext_is_bound_to_org_and_field(provider: LocalKeyProvider) -> None:
    store = InMemoryKeyStore()
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    a = create_org_key(provider, store, org_a)
    b = create_org_key(provider, store, org_b)
    blob = a.encrypt("secret", field="candidate.email")
    with pytest.raises(CryptoError):
        b.decrypt(blob, field="candidate.email")
    with pytest.raises(CryptoError):
        a.decrypt(blob, field="candidate.name")


def test_crypto_shredding(provider: LocalKeyProvider) -> None:
    store = InMemoryKeyStore()
    org = uuid.uuid4()
    blob = create_org_key(provider, store, org).encrypt("asha", field="candidate.name")
    shred_org_key(store, org)
    with pytest.raises(KeyNotFoundError):
        load_org_cipher(provider, store, org)
    assert blob  # the ciphertext still exists, but nothing can decrypt it any more


def test_other_kek_cannot_unwrap(provider: LocalKeyProvider) -> None:
    store = InMemoryKeyStore()
    org = uuid.uuid4()
    create_org_key(provider, store, org)
    with pytest.raises(CryptoError):
        load_org_cipher(LocalKeyProvider(generate_key()), store, org)


def test_one_key_per_org(provider: LocalKeyProvider) -> None:
    store = InMemoryKeyStore()
    org = uuid.uuid4()
    create_org_key(provider, store, org)
    with pytest.raises(CryptoError):
        create_org_key(provider, store, org)


def test_blind_index() -> None:
    key = generate_key()
    email = normalise_email("  Asha@Example.COM ")
    assert email == "asha@example.com"
    a = blind_index(key, email, field="candidate.email")
    assert a == blind_index(key, "asha@example.com", field="candidate.email")
    assert a != blind_index(key, email, field="user.email")
    assert a != blind_index(generate_key(), email, field="candidate.email")


def test_key_encoding() -> None:
    key = generate_key()
    assert decode_key(encode_key(key)) == key
    with pytest.raises(ValueError):
        decode_key(encode_key(b"short"))
