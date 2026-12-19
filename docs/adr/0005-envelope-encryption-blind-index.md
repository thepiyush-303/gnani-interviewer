# 0005. Envelope encryption per organisation, blind index for lookups

- Status: Accepted
- Date: 2026-12-18

## Context

Candidate names and emails are personal data under India's DPDP Act and the GDPR.
A database dump or backup should not expose them, and deleting a customer must make
their data unreadable even in backups.

## Decision

- Each organisation gets its own 256-bit data key (DEK). It is stored in `org_keys`
  only in wrapped form, encrypted with a key-encryption key (KEK) through a
  `KeyProvider`. Today that is `LocalKeyProvider`, with the KEK from `KEK_B64`; production
  will use a cloud KMS behind the same interface.
- Fields are encrypted with AES-256-GCM. The associated data binds each ciphertext to
  its organisation and field name, so a value copied to another row or organisation fails
  to decrypt.
- Lookups (for example "does this email already have an invite?") use a **blind index**:
  HMAC-SHA256 of the normalised value under a separate key (`BLIND_INDEX_KEY_B64`),
  stored next to the ciphertext and unique per organisation.
- **Crypto-shredding:** deleting an organisation's `org_keys` row makes every value
  encrypted under it unreadable, including in backups.

## Consequences

- Encrypted columns can't be searched with `LIKE` or sorted. Anything that needs that
  must be designed explicitly.
- Losing the KEK loses all personal data. In production it lives in KMS, with rotation
  done by re-wrapping DEKs, not by re-encrypting data.
- The blind index reveals when two rows hold the same value within an organisation.
  That is accepted for emails.
