# Goldbach parity research harness (`pm-parity-lab`)

This is an offline research gate for issues #710, #712 and #725. Since #725 the
active engine is the dependency-free Rust crate `rust/crates/pm-parity-lab`
(`pm-parity-lab` binary); the former `scripts/parity_research.py` and its
Python test module were retired under the #505 Python-residual policy. The
engine still runs an actual arithmetic experiment, records the route to a
frozen ProofMesh node, and exports entries for the Host's existing
`search_toolkit_catalog` interface. It does not manufacture a Lean proof or an
analytic estimate from finite data.

## Build and run

The crate has no third-party dependencies. From the repository root:

```sh
cargo build --manifest-path rust/Cargo.toml -p pm-parity-lab
```

Run one schema-2 probe configuration:

```sh
cargo run --manifest-path rust/Cargo.toml -p pm-parity-lab -- \
  docs/research/reflection_mobius.v02.json --out parity-report.json \
  --timeout-secs 120 --max-n 10000000
```

Run the three checked-in probe baselines as a deterministic batch:

```sh
cargo run --manifest-path rust/Cargo.toml -p pm-parity-lab -- \
  --batch-dir docs/research --out-dir parity-out --timeout-secs 120 --max-n 10000000
```

Export a pinned Host-searchable toolkit catalog across valid batch candidates:

```sh
cargo run --manifest-path rust/Cargo.toml -p pm-parity-lab -- \
  --batch-dir docs/research --out-dir parity-out \
  --catalog-out parity-catalog.json --revision <40-hex-sha> \
  --lean-toolchain leanprover/lean4:v4.36.0 --max-n 10000000
```

All limits, exponents, shifts, window parameters and digests are validated
before any sieve allocation. Batch mode accepts 1–32 regular candidate JSON
files (at most 1 MB each), isolates per-file validation/timeout errors in
`index.json`, rejects duplicate `candidate_id` values, and treats
`*.report.json`/`index.json`/the catalog output path as non-candidates.
`--max-n` defaults to and is hard-capped at `10^8`; the sieve is a fixed-block
segmented sieve (`262144`-element blocks) with cooperative deadline polling in
its inner marking loops. The timeout is checked during batch candidate loops
and inside every probe loop.

`--split explore|holdout` isolates experiments; holdout runs require
`--frozen-configs <file>` containing the frozen `config_sha256` allow-list
(one 64-hex lowercase digest per line). A holdout candidate whose config
digest is not frozen is rejected before execution.

## Probe contract

The three schema-2 probe configurations live beside this document:
`reflection_mobius.v02.json`, `bilinear_type2.v02.json`, and
`short_interval_entropy.v02.json` (historical schema-1
`prime_liouville_shift.json` is retained only as a legacy fixture and is no
longer an active submission candidate). Reports are deterministic JSON; every
run records three separate normalised-CRLF SHA-256 digests:
`source_sha256` (engine identity or `--source` Lean artifact),
`config_sha256`/`candidate_sha256` (candidate JSON bytes) and `report_sha256`
(canonical compact report JSON without the digest field).

All three probes compare prime-log mass against matched controls on the same
odd support:

* global `nu_+(n) = 1 + lambda(n)` control;
* rough even-Ω composite controls at `z = floor(N^delta)` for default
  `delta = 0.15, 0.25`, weighting by `2` only when `lambda(r) = 1`, the
  smallest prime factor exceeds `max(2, z)`, and `r` is composite;
* `reflection_mobius` additionally reports low-conductor Dirichlet character
  controls `chi3`, `chi4`, `chi5`, `chi8` alongside the Liouville sign.

`reflection_mobius` measures signed `lambda(N+shift-k)` correlation and
reports means and across-sample variance by `N mod 6`. The name is an API
label; the implemented sign is Liouville, not Möbius. `bilinear_type2` tests
configurable `alpha(m) beta(k)` against shifted targets `r = N - m*k >= 3` in a
dyadic `m` interval and corresponding `k` range. Zero-weight `alpha = 0` terms
never enter any denominator; all support sets are odd. Its row detail reports
both `pair_count` (pairs `(m,k)` with `alpha(m) != 0` and odd target `r >= 3`)
and `distinct_r_count` (unique `r` values), plus `repeated_pair_count`, so
repeated samples are not treated as independent observations.
`short_interval_entropy` compares empirical mutual information (bits) of
`lambda(k+1)` and `lambda(k+offset)` in three short windows. Overlapping
windows are sorted by start and contribute each odd integer at most once;
reports list the effective intervals. All three probes compute prime, global,
and rough-control columns in one pass per `N`, and every row explicitly emits a
`control_precondition_match` object (and the report emits the aggregate
boolean). The log-log slope in each report is a fit of
`log(abs(prime-control difference))` against `log(log N)`; it is not an
asymptotic theorem.

The conservative `candidate_positive` triage requires roughness exponents
0.15 and 0.25, three distinct decade bins, and prime and rough support
counts of at least 100 in the final three bins. Same-sign separation must
exceed `5*sqrt(1/prime_count_floor + 1/rough_count)` at each selected bin,
with fitted slope above -0.1. Every other result is `negative_finding`. This
heuristic does not compute a rigorous variance, confidence interval, or
multiple-testing correction, so even a positive result remains numerical and
requires independent analysis. A deliberately trivial small-prime-factor
statistic in the tests separates from the global control but fails the
rough-control gate and is classified `parity_blind`; a synthetic
distinguishable signal is detected as `candidate_positive` by the calibration
tests.

The committed baseline reports at `N <= 10^6` are all negative findings:

| Plugin | Prime statistic at `N=10^6` | Rough `delta=.25` | Verdict |
| --- | ---: | ---: | --- |
| `reflection_mobius` | -0.003215 | 0.003608 | `negative_finding` |
| `bilinear_type2` | 0.001363 | -0.007414 | `negative_finding` |
| `short_interval_entropy` | 0.001498 bits | 0.000413 bits | `negative_finding` |

The corresponding reports and configuration hashes are in the checked-in
`docs/research/*.v02.report.json` files and the crate's fixed test fixtures.
Their `target_node` is `short2_simultaneous_peaks`. To index a single report or
an entire batch, export a pinned catalog as shown above. Research entries
expose `probe_type`, `rough_control_verdict`, `config_sha256`,
`report_sha256`, and their target metadata, never an `import` field. The
Schema-v1 catalog input does not carry `reuse_mode`; the Host computes
`reuse_mode=research_reference` at search time. `only_importable=true`
excludes them. Legacy `schema_version=1` research inputs in `--batch-dir` are
reported as explicit `skipped=true` rows with reason
`legacy_schema_version_1`; malformed JSON files produce explicit error rows.

## Benchmark

`docs/research/PARITY_LAB_BENCHMARK.md` records the segmented-sieve memory and
runtime envelope. The CI tests build the `10^7` table (three bytes per integer:
one byte Liouville plus two bytes capped smallest prime factor) and exercise
the `10^8` block boundaries through `pm_parity_lab::sieve::Tables`.

## Relation to the Blue Linnik peak leaf

The frozen `short2_simultaneous_peaks` version 1 statement requires, for all
sufficiently large even `N`, a minor-arc integral of
`max(|S_prime|^2-C,0) * max(|H|^4-A,0)` at most `1.9 N |D|^2`. The exact `A`,
`C`, major-arc definition, and quantifiers remain in the node. The signed
shift statistic tested here does **not** imply that integral bound. The report
lists the missing theorem relating them, uniform error control, and a
Lean-checked implication. A separate binary energy estimate around `2.1764`
versus its `2.19` allowance addresses another part of the route; it is not a
substitute for the prime-weighted `1.9` peak bound. Likewise a generic sieve
moment with a larger constant does not close this leaf.

The `Nat.log 2 N / 20` scale means `L >= 2` first occurs near `N=2^40`.
Consequently a direct finite scan of the frozen peak integral at meaningful
`L` is not a practical experiment on ordinary hardware. This harness tests a
cheaper signed diagnostic and says explicitly that the crucial deduction is
absent. Future candidate evaluators can use the same route record fields,
normalization discipline, and catalog proof-status separation.

## Promotion rule

Keep numerical, conditional, Lean-checked reduction, and fully proved states
distinct. Do not promote this record to a ProofMesh proof node until a theorem
supplies the implication to the frozen statement with the exact `1.9` budget
and all assumptions discharged. Run
`cargo test --manifest-path rust/Cargo.toml -p pm-parity-lab` for the
deterministic sieve, fixture-parity, calibration and provenance checks. Rust
catalog behavior is covered by the `pm-service` unit tests.
