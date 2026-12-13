"""Mathematical checks for the offline parity research harness."""

import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts" / "parity_research.py"
SPEC = importlib.util.spec_from_file_location("parity_research", MODULE)
research = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(research)


class ParityResearchTests(unittest.TestCase):
    def test_liouville_and_prime_tables_have_known_values(self):
        spf, lam = research.arithmetic_tables(30)
        self.assertEqual([lam[n] for n in (1, 2, 3, 4, 6, 8, 12, 30)],
                         [1, -1, -1, 1, 1, -1, -1, -1])
        self.assertEqual([n for n in range(2, 31) if spf[n] == n],
                         [2, 3, 5, 7, 11, 13, 17, 19, 23, 29])

    def test_comparison_uses_same_local_condition_and_matched_mass(self):
        spf, lam = research.arithmetic_tables(20)
        row = research.row(20, spf, lam)
        self.assertEqual(row["prime_count"], 7)
        self.assertGreater(row["nu_plus_mass"], 0)
        self.assertAlmostEqual(row["nu_plus_scale_to_prime_mass"] * row["nu_plus_mass"],
                               row["prime_log_mass"])
        self.assertLessEqual(abs(row["prime_signed_mean"]), 1)
        self.assertLessEqual(abs(row["nu_plus_signed_mean"]), 1)

    def test_report_is_deterministic_and_never_promotes_numerics(self):
        path = ROOT / "docs" / "research" / "prime_liouville_shift.json"
        first = research.run(path)
        self.assertEqual(first, research.run(path))
        fixture = json.loads((ROOT / "docs" / "research" /
                              "prime_liouville_shift.report.json").read_text(encoding="utf-8"))
        self.assertEqual({k: v for k, v in first.items() if k != "rows"},
                         {k: v for k, v in fixture.items() if k != "rows"})
        for actual, expected in zip(first["rows"], fixture["rows"], strict=True):
            self.assertEqual({k: v for k, v in actual.items() if not isinstance(v, float)},
                             {k: v for k, v in expected.items() if not isinstance(v, float)})
            for key, value in actual.items():
                if isinstance(value, float):
                    self.assertTrue(math.isclose(value, expected[key], rel_tol=1e-12,
                                                  abs_tol=1e-9), key)
        self.assertEqual(first["proof_status"], "numerical")
        self.assertEqual(len(first["rows"]), 4)
        self.assertIn("No deduction", first["deduction"])
        self.assertIn("1.9", first["required_saving"])
        catalog = research.catalog_payload(first, revision="a" * 40,
                                           lean_toolchain="leanprover/lean4:v4.36.0")
        self.assertEqual(catalog["entries"][0]["kind"], "research")
        self.assertNotIn("import", catalog["entries"][0])
        self.assertIn("Finset", catalog["entries"][1]["checked_signature"])
        self.assertNotIn("import", catalog["entries"][1])
        self.assertEqual(len(catalog["entries"][0]["report_sha256"]), 64)

    def test_rejects_false_proof_status_and_bad_quantifiers(self):
        original = json.loads((ROOT / "docs" / "research" /
                               "prime_liouville_shift.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidate.json"
            original["proof_status"] = "proved"
            path.write_text(json.dumps(original))
            with self.assertRaisesRegex(ValueError, "numerical"):
                research.run(path)
            original["proof_status"] = "numerical"
            original["even_n"] = [11]
            path.write_text(json.dumps(original))
            with self.assertRaisesRegex(ValueError, "even_n"):
                research.run(path)


if __name__ == "__main__":
    unittest.main()
