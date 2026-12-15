//! Fixed-block segmented sieve producing Lambert/Liouville data for parity probes.
//!
//! The public bound is deliberately hard-capped at `10^8`.  Every caller must
//! validate its requested sieve limit before calling into this module, and the
//! inner marking loops poll the [`Deadline`] periodically so a too-small
//! timeout cannot be defeated by a hot loop.

use crate::sha256::{sha256_hex, Sha256};
use crate::{LabError, LabResult};
use std::time::{Duration, Instant};

pub const MAX_SUPPORTED_N: u32 = 100_000_000;
pub const DEFAULT_BLOCK_SIZE: usize = 1 << 18;
pub const MAX_BLOCK_SIZE: usize = 1 << 24;
pub const DEFAULT_TIMEOUT_SECS: u64 = 120;
pub const MAX_TIMEOUT_SECS: u64 = 600;
pub const SUPPORTED_CHARACTER_MODULI: [u32; 4] = [3, 4, 5, 8];

/// Cooperative wall-clock deadline checked inside every hot loop.
#[derive(Clone, Copy, Debug)]
pub struct Deadline {
    end: Option<Instant>,
}

impl Deadline {
    pub fn none() -> Self {
        Self { end: None }
    }

    pub fn from_duration(duration: Duration) -> Self {
        Self {
            end: Some(Instant::now() + duration),
        }
    }

    pub fn from_secs(secs: u64) -> Self {
        Self::from_duration(Duration::from_secs(secs))
    }

    pub fn expired(&self) -> bool {
        self.end.is_some_and(|end| Instant::now() >= end)
    }

    pub fn check(&self, context: &str) -> LabResult<()> {
        if self.expired() {
            Err(LabError::Timeout(format!(
                "research time limit exceeded during {context}"
            )))
        } else {
            Ok(())
        }
    }
}

/// Exact arithmetic tables through `limit`.
///
/// * `lambda[n] = (-1)^Ω(n)` with `lambda[0] = 0`, `lambda[1] = 1`;
/// * `spf_cap[n]` is `0` for primes and for `n < 2`, otherwise the smallest
///   prime factor.  Since every composite `n <= 10^8` has smallest prime
///   factor `<= 10^4`, the value always fits in `u16`.
#[derive(Clone, Debug)]
pub struct Tables {
    limit: u32,
    lambda: Vec<i8>,
    spf_cap: Vec<u16>,
}

impl Tables {
    /// Build tables with the default fixed block size after validating bounds.
    pub fn build(limit: u32, deadline: &Deadline) -> LabResult<Self> {
        Self::build_with_block(limit, DEFAULT_BLOCK_SIZE, deadline)
    }

    /// Build tables with an explicit block size (used by cross-block tests).
    pub fn build_with_block(limit: u32, block_size: usize, deadline: &Deadline) -> LabResult<Self> {
        if limit > MAX_SUPPORTED_N {
            return Err(LabError::Invalid(format!(
                "sieve limit {limit} exceeds MAX_SUPPORTED_N={MAX_SUPPORTED_N}"
            )));
        }
        if block_size == 0 || block_size > MAX_BLOCK_SIZE {
            return Err(LabError::Invalid(format!(
                "block_size must be in 1..={MAX_BLOCK_SIZE}"
            )));
        }
        deadline.check("sieve setup")?;

        let length = limit as usize + 1;
        let mut lambda = vec![0i8; length];
        let mut spf_cap = vec![0u16; length];
        if limit >= 1 {
            lambda[1] = 1;
        }
        if limit < 2 {
            return Ok(Self {
                limit,
                lambda,
                spf_cap,
            });
        }

        let root = isqrt(limit);
        let mut composite = vec![false; root as usize + 1];
        let mut primes: Vec<u32> = Vec::new();
        for candidate in 2..=root {
            deadline.check("base sieve")?;
            if composite[candidate as usize] {
                continue;
            }
            primes.push(candidate);
            let square = candidate as u64 * candidate as u64;
            if square <= root as u64 {
                let mut multiple = square as usize;
                while multiple <= root as usize {
                    composite[multiple] = true;
                    multiple += candidate as usize;
                }
            }
        }

        let mut block_lo: u32 = 2;
        while block_lo <= limit {
            deadline.check("segmented sieve block")?;
            let block_hi = ((block_lo as u64) + (block_size as u64) - 1).min(limit as u64) as u32;
            let len = (block_hi - block_lo) as usize + 1;
            let mut rem: Vec<u32> = (block_lo..=block_hi).collect();
            let mut block_lambda = vec![1i8; len];
            let mut block_spf = vec![0u16; len];

            for &prime in &primes {
                let prime64 = prime as u64;
                if prime64 * prime64 > block_hi as u64 {
                    break;
                }
                let mut first = (block_lo as u64).div_ceil(prime64) * prime64;
                if first < prime64 * prime64 {
                    first = prime64 * prime64;
                }
                if first > block_hi as u64 {
                    continue;
                }
                let mut ticks: usize = 0;
                let mut multiple = first;
                while multiple <= block_hi as u64 {
                    let index = (multiple - block_lo as u64) as usize;
                    if block_spf[index] == 0 {
                        block_spf[index] = prime as u16;
                    }
                    while rem[index].is_multiple_of(prime) {
                        rem[index] /= prime;
                        block_lambda[index] = -block_lambda[index];
                    }
                    ticks += 1;
                    if ticks & 0x0fff == 0 {
                        deadline.check("segmented sieve marking")?;
                    }
                    multiple += prime64;
                }
            }

            for offset in 0..len {
                let mut value = block_lambda[offset];
                if rem[offset] > 1 {
                    value = -value;
                }
                let base = block_lo as usize + offset;
                lambda[base] = value;
                spf_cap[base] = block_spf[offset];
            }
            block_lo = block_hi + 1;
        }

        Ok(Self {
            limit,
            lambda,
            spf_cap,
        })
    }

    pub fn limit(&self) -> u32 {
        self.limit
    }

    pub fn lambda_slice(&self) -> &[i8] {
        &self.lambda
    }

    pub fn spf_cap_slice(&self) -> &[u16] {
        &self.spf_cap
    }

    pub fn lambda_at(&self, n: u32) -> i8 {
        if n <= self.limit {
            self.lambda[n as usize]
        } else {
            0
        }
    }

    pub fn is_prime(&self, n: u32) -> bool {
        n >= 2 && n <= self.limit && self.spf_cap[n as usize] == 0
    }

    pub fn smallest_prime_factor(&self, n: u32) -> u32 {
        if n < 2 || n > self.limit {
            return n;
        }
        let capped = self.spf_cap[n as usize];
        if capped == 0 {
            n
        } else {
            capped as u32
        }
    }

    pub fn prime_count(&self) -> usize {
        (2..=self.limit).filter(|&n| self.is_prime(n)).count()
    }

    /// Deterministic fingerprint over both tables (no extra allocation).
    pub fn fingerprint(&self) -> String {
        let mut hasher = Sha256::new();
        hasher.update(b"pm-parity-lab/tables/v1\0");
        hasher.update(&self.limit.to_le_bytes());
        for &value in &self.lambda {
            hasher.update(&[value as u8]);
        }
        for &value in &self.spf_cap {
            hasher.update(&value.to_le_bytes());
        }
        sha256_hex(&hasher.finalize())
    }

    pub fn table_bytes(&self) -> usize {
        self.lambda.len() + self.spf_cap.len() * std::mem::size_of::<u16>()
    }
}

pub fn isqrt(n: u32) -> u32 {
    let mut root = (n as f64).sqrt() as u32;
    while (root as u64 + 1) * (root as u64 + 1) <= n as u64 {
        root += 1;
    }
    while root as u64 * root as u64 > n as u64 {
        root -= 1;
    }
    root
}

/// Real-valued low-conductor Dirichlet characters mod 3, 4, 5 and 8.
/// Values are `0` when `modulus | n`, otherwise `±1`.
pub fn dirichlet_character(modulus: u32, n: u32) -> Option<i8> {
    match modulus {
        3 => Some(match n % 3 {
            0 => 0,
            1 => 1,
            _ => -1,
        }),
        4 => Some(match n % 4 {
            0 | 2 => 0,
            1 => 1,
            _ => -1,
        }),
        5 => Some(match n % 5 {
            0 => 0,
            1 | 4 => 1,
            _ => -1,
        }),
        8 => Some(match n % 8 {
            0 | 2 | 4 | 6 => 0,
            1 | 7 => 1,
            _ => -1,
        }),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn known_liouville_and_primes() {
        let tables = Tables::build(30, &Deadline::none()).unwrap();
        let get = |n: u32| tables.lambda_at(n);
        assert_eq!(
            [1u32, 2, 3, 4, 6, 8, 12, 30]
                .iter()
                .map(|&n| get(n))
                .collect::<Vec<_>>(),
            vec![1, -1, -1, 1, 1, -1, -1, -1]
        );
        let primes: Vec<u32> = (2..=30).filter(|&n| tables.is_prime(n)).collect();
        assert_eq!(primes, vec![2, 3, 5, 7, 11, 13, 17, 19, 23, 29]);
        assert_eq!(tables.smallest_prime_factor(12), 2);
        assert_eq!(tables.smallest_prime_factor(25), 5);
        assert_eq!(tables.smallest_prime_factor(29), 29);
        assert_eq!(tables.smallest_prime_factor(1), 1);
    }

    #[test]
    fn block_boundaries_do_not_change_tables() {
        let default = Tables::build(20_000, &Deadline::none()).unwrap();
        let tiny = Tables::build_with_block(20_000, 7, &Deadline::none()).unwrap();
        let medium = Tables::build_with_block(20_000, 1009, &Deadline::none()).unwrap();
        assert_eq!(default.lambda_slice(), tiny.lambda_slice());
        assert_eq!(default.spf_cap_slice(), tiny.spf_cap_slice());
        assert_eq!(default.lambda_slice(), medium.lambda_slice());
        assert_eq!(default.fingerprint(), tiny.fingerprint());
    }

    #[test]
    fn bounds_and_timeout_are_checked_before_large_allocations() {
        let err = Tables::build(MAX_SUPPORTED_N + 1, &Deadline::none()).unwrap_err();
        assert!(matches!(err, LabError::Invalid(_)));
        let err = Tables::build(100_000, &Deadline::from_secs(0)).unwrap_err();
        assert!(matches!(err, LabError::Timeout(_)));
        let err = Tables::build_with_block(100, 0, &Deadline::none()).unwrap_err();
        assert!(matches!(err, LabError::Invalid(_)));
    }

    #[test]
    fn low_conductor_characters_have_expected_values() {
        assert_eq!(dirichlet_character(3, 1), Some(1));
        assert_eq!(dirichlet_character(3, 2), Some(-1));
        assert_eq!(dirichlet_character(3, 3), Some(0));
        assert_eq!(dirichlet_character(4, 3), Some(-1));
        assert_eq!(dirichlet_character(4, 2), Some(0));
        assert_eq!(dirichlet_character(5, 4), Some(1));
        assert_eq!(dirichlet_character(5, 2), Some(-1));
        assert_eq!(dirichlet_character(8, 7), Some(1));
        assert_eq!(dirichlet_character(8, 5), Some(-1));
        assert_eq!(dirichlet_character(6, 1), None);
        assert_eq!(dirichlet_character(0, 1), None);
        assert_eq!(dirichlet_character(0, 7), None);
        assert_eq!(dirichlet_character(u32::MAX, 7), None);
    }
}
