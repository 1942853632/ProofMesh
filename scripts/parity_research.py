#!/usr/bin/env python3
"""Reproducible finite parity controls for Goldbach research candidates.

The output is an experiment record, never a proof artifact. No third-party
packages, network access, or ProofMesh credentials are required.
"""

import argparse
from array import array
import hashlib
import json
import math
from pathlib import Path


SCHEMA = 1
MAX_N = 10_000_000


def load_candidate(path):
    # Git's Windows checkout may use CRLF even when the committed JSON uses LF.
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    spec = json.loads(raw)
    required = {"schema_version", "id", "statement", "target_task", "target_node",
                "node_version", "mode", "even_n", "deduction", "required_saving",
                "missing_inputs", "proof_status"}
    if not isinstance(spec, dict) or not required <= spec.keys():
        raise ValueError("candidate lacks route or statement fields")
    if spec["schema_version"] != SCHEMA or spec["mode"] != "prime_liouville_shift":
        raise ValueError("unsupported candidate schema or mode")
    if spec["proof_status"] != "numerical":
        raise ValueError("finite experiments must have numerical proof_status")
    for key in ("id", "statement", "target_task", "target_node", "deduction",
                "required_saving"):
        if not isinstance(spec[key], str) or not spec[key].strip():
            raise ValueError(f"invalid {key}")
    if type(spec["node_version"]) is not int or spec["node_version"] < 1:
        raise ValueError("invalid node_version")
    if not isinstance(spec["missing_inputs"], list) or not spec["missing_inputs"]:
        raise ValueError("missing_inputs must be a nonempty list")
    values = spec["even_n"]
    if (not isinstance(values, list) or not values or
            any(type(n) is not int or n < 8 or n > MAX_N or n % 2 for n in values) or
            values != sorted(set(values))):
        raise ValueError(f"even_n must be sorted distinct even integers in [8, {MAX_N}]")
    return spec, hashlib.sha256(raw).hexdigest()


def arithmetic_tables(limit):
    """Smallest-prime-factor sieve and exact Liouville signs through limit."""
    spf = array("I", [0]) * (limit + 1)
    primes = []
    for n in range(2, limit + 1):
        if spf[n] == 0:
            spf[n] = n
            primes.append(n)
        for p in primes:
            product = p * n
            if product > limit or p > spf[n]:
                break
            spf[product] = p
    lam = array("b", [0]) * (limit + 1)
    lam[1] = 1
    for n in range(2, limit + 1):
        lam[n] = -lam[n // spf[n]]
    return spf, lam


def row(n, spf, lam):
    # Restrict both samples to odd candidates 3 <= p < N. The parity control
    # is nu_+(p)=1+lambda(p), and its mass is matched to the prime mass.
    prime_mass = prime_signed = control_mass = control_signed = 0.0
    prime_count = control_count = 0
    for p in range(3, n, 2):
        sign = lam[n - p]
        if spf[p] == p:
            weight = math.log(p)
            prime_mass += weight
            prime_signed += weight * sign
            prime_count += 1
        control = 1 + lam[p]
        control_mass += control
        control_signed += control * sign
        if control:
            control_count += 1
    if prime_mass <= 0 or control_mass <= 0:
        raise ValueError("sample has zero prime or control mass")
    prime_mean = prime_signed / prime_mass
    control_mean = control_signed / control_mass
    return {"N": n, "prime_count": prime_count, "control_support_count": control_count,
            "prime_log_mass": prime_mass, "nu_plus_mass": control_mass,
            "nu_plus_scale_to_prime_mass": prime_mass / control_mass,
            "prime_signed_mean": prime_mean, "nu_plus_signed_mean": control_mean,
            "separation": prime_mean - control_mean,
            "normalization": "both signed sums divided by their own total weight on odd 3<=p<N"}


def run(path):
    spec, sha = load_candidate(path)
    spf, lam = arithmetic_tables(max(spec["even_n"]))
    rows = [row(n, spf, lam) for n in spec["even_n"]]
    return {"schema_version": SCHEMA, "candidate_id": spec["id"],
            "candidate_sha256": sha, "statement": spec["statement"],
            "target_task": spec["target_task"], "target_node": spec["target_node"],
            "node_version": spec["node_version"], "deduction": spec["deduction"],
            "required_saving": spec["required_saving"],
            "missing_inputs": spec["missing_inputs"], "proof_status": "numerical",
            "method": "exact integer Liouville sieve; log-weighted primes; matched-mass 1+lambda control",
            "quantifiers_tested": "only listed finite even N; no uniform or asymptotic inference",
            "rows": rows}


def catalog_payload(report, *, revision, lean_toolchain, mathlib_rev=None, report_path=None):
    """Export a Host-searchable snapshot; experimental entries never import."""
    if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        raise ValueError("revision must be a lowercase 40-character Git SHA")
    if mathlib_rev is not None and (len(mathlib_rev) != 40 or
                                    any(c not in "0123456789abcdef" for c in mathlib_rev)):
        raise ValueError("mathlib_rev must be a lowercase 40-character Git SHA")
    if not lean_toolchain or len(lean_toolchain) > 128:
        raise ValueError("lean_toolchain is required")
    signature = (Path(__file__).resolve().parents[1] / "docs" / "research" /
                 "short2_finite_variance_transfer.signature").read_text(encoding="utf-8").strip()
    canonical = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    research_entry = {"kind": "research", "id": report["candidate_id"],
                      "title": "Prime vs Liouville parity-control diagnostic for Goldbach",
                      "summary": report["statement"], "status": "numerical",
                      "target_task": report["target_task"], "target_node": report["target_node"],
                      "deduction": report["deduction"], "required_saving": report["required_saving"],
                      "missing_inputs": report["missing_inputs"], "report_sha256": digest,
                      "tags": ["goldbach", "parity", "blue-linnik", "signed-correlation"]}
    if report_path is not None:
        path = Path(report_path)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("report_path must be relative to the repository")
        research_entry["report_path"] = path.as_posix()
    return {"schema_version": 1, "revision": revision,
            "source_repo": "https://github.com/ProofMesh-org/ProofMesh",
            "lean_toolchain": lean_toolchain, "mathlib_rev": mathlib_rev,
            "entries": [
                research_entry,
                {"kind": "kit", "id": "short2-finite-variance-transfer",
                 "stage": "finite_variance", "source_kind": "lean_checked_snapshot",
                 "summary": "Lean-checked finite variance reduction recorded in the Blue Linnik node snapshot; reference-only until its source module is indexed and importable.",
                 "symbols": ["short2_finite_variance_transfer"],
                 "checked_signature": signature,
                 "references": ["L-goldbach-blue-linnik-short-two-power-variance / short2_finite_variance_transfer / node version 1"]},
            ]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--out", type=Path, help="write deterministic JSON report")
    parser.add_argument("--catalog-out", type=Path, help="write Host toolkit catalog JSON")
    parser.add_argument("--revision", help="pinned ProofMesh Git revision for the catalog")
    parser.add_argument("--lean-toolchain", help="pinned Lean toolchain for the catalog")
    parser.add_argument("--mathlib-rev", help="pinned Mathlib Git revision, if known")
    args = parser.parse_args(argv)
    report = run(args.candidate)
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    if args.catalog_out:
        catalog = catalog_payload(report, revision=args.revision or "",
                                  lean_toolchain=args.lean_toolchain,
                                  mathlib_rev=args.mathlib_rev,
                                  report_path=args.out if args.out and not args.out.is_absolute() else None)
        args.catalog_out.parent.mkdir(parents=True, exist_ok=True)
        args.catalog_out.write_text(json.dumps(catalog, ensure_ascii=False, indent=2,
                                               sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
