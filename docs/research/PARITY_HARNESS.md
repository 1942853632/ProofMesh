# Goldbach parity research harness

This is an offline research gate for issue #710. It runs an actual arithmetic
experiment, records the route to a frozen ProofMesh node, and exports entries
for the Host's existing `search_toolkit_catalog` interface. It does not
manufacture a Lean proof or an analytic estimate from finite data.

## Reproduce

Python 3.11+ and the standard library are sufficient. From the repository root:

```sh
python scripts/parity_research.py docs/research/prime_liouville_shift.json --out parity-report.json
```

The report computes Liouville signs by a smallest-prime-factor sieve. For each
listed even `N`, it compares the signed mean of `lambda(N-p)` weighted by
`log(p)` over odd primes `3 <= p < N` with a control weighted by
`nu_+(p)=1+lambda(p)` over the **same odd range**. Each sum is divided by its
own total mass; `nu_plus_scale_to_prime_mass` records the exact finite mass
matching factor. This avoids claiming separation caused solely by the
control's different density. The candidate JSON bytes are SHA-256 pinned.

The committed report at `N=1000, 10000, 100000, 1000000` yielded prime signed
means `-0.10886, 0.02206, -0.00482, -0.00322` and control means
`0.00862, -0.08357, -0.00939, -0.00323`. The two means nearly coincide at
the largest sample. These values are finite observations, not an
error term. In particular, a single sample separating the means is not
evidence of a uniform parity-breaking theorem; a candidate that agrees with
the control may still be useful when supplied with an independent signed
input.

To make the record searchable by the Rust Host, pass a **pinned** source
revision and the exact Lean toolchain of the target deployment:

```sh
python scripts/parity_research.py docs/research/prime_liouville_shift.json \
  --out parity-report.json --catalog-out parity-catalog.json \
  --revision "$(git rev-parse HEAD)" --lean-toolchain leanprover/lean4:v4.36.0
```

The catalog can be configured as the Host's toolkit snapshot using the
existing `toolkit_catalog_path` setting. Search for `kind=research` and the
node ID. The research entry has `reuse_mode=research_reference` and is
excluded by `only_importable=true`. The second entry records the exact type of
the previously Lean-checked `short2_finite_variance_transfer` node from the
ProofMesh snapshot. It intentionally has no `import` field: the source module
and verifier readiness still have to be indexed in the current task baseline
before direct import. The signature file is a record of that prior check, not
an independent recheck by this script.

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
and all assumptions discharged. Run `python tests/test_parity_research.py`
for the deterministic sieve and report checks. Rust catalog behavior is
covered by the `pm-service` unit tests.
