//! The Rust port of `src/meshpipeline/contracts/api_key.py` (the hashing part).
//! `mint` (random) and `parse` (returns `PresentedKey`) stay in Python until their callers move.

#![forbid(unsafe_code)]

use sha2::{Digest, Sha256};

/// Port of `hash_secret` (`src/meshpipeline/contracts/api_key.py:37`): SHA-256 of the UTF-8 bytes,
/// as lowercase hex.
pub fn hash_secret(secret: String) -> Result<String, String> {
    let digest = Sha256::digest(secret.as_bytes());
    Ok(digest.iter().map(|b| format!("{b:02x}")).collect())
}

/// `hmac.compare_digest` on two `str`: constant-time equality, refusing non-ASCII text.
fn compare_digest(a: &str, b: &str) -> Result<bool, String> {
    if !a.is_ascii() || !b.is_ascii() {
        return Err(
            "TypeError: comparing strings with non-ASCII characters is not supported".into(),
        );
    }
    let (a, b) = (a.as_bytes(), b.as_bytes());
    let diff = a
        .iter()
        .zip(b)
        .fold(a.len() ^ b.len(), |acc, (x, y)| acc | usize::from(x ^ y));
    Ok(diff == 0)
}

/// Port of `secret_matches` (`src/meshpipeline/contracts/api_key.py:62`).
pub fn secret_matches(secret: String, key_hash: String) -> Result<bool, String> {
    compare_digest(&hash_secret(secret)?, &key_hash.to_lowercase())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hashes_and_matches_like_python() {
        let h = hash_secret("abc".into()).unwrap();
        assert_eq!(
            h,
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert!(secret_matches("abc".into(), h.to_uppercase()).unwrap());
        assert!(!secret_matches("abc".into(), "x".into()).unwrap());
        assert!(secret_matches("abc".into(), h.to_uppercase().replace('K', "\u{212a}")).unwrap());
        assert!(secret_matches("abc".into(), "é".into()).is_err());
    }
}
