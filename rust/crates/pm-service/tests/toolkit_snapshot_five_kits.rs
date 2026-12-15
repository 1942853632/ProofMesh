//! Five-kit toolkit snapshot health test (#725 R5-6).
//!
//! The committed fixture `r5_merged_toolkit_kits.v2.json` is a faithful subset
//! of the Schema v2 snapshot built from toolkit `main@737ed3e` (the merge of
//! #786 and #787 on top of #777/#780/#781): the five merged parity kits plus
//! one barrier and one literature row so the `only_importable` filter is
//! exercised against real non-kit rows.  The full snapshot and its health
//! report are produced by `examples/toolkit_snapshot.rs` and
//! `examples/toolkit_snapshot_health.rs` and stored outside the repository.

use pm_service::mcp::signatures::SignatureIndex;
use pm_service::mcp::toolkit::ToolkitCatalog;

const FIVE_KITS_FIXTURE: &str = include_str!("fixtures/r5_merged_toolkit_kits.v2.json");
const EXPECTED_REVISION: &str = "737ed3e15f600440ed43614d4f14a17a5c1504f1";

/// `(kit id, module, stage, symbol count)`.
const EXPECTED_KITS: [(&str, &str, &str, usize); 5] = [
    (
        "VaughanHeathBrownKitCore",
        "GoldbachCircleToolkit.VaughanHeathBrownKitCore",
        "verify",
        15,
    ),
    (
        "LargeSieveDispersionKitCore",
        "GoldbachCircleToolkit.LargeSieveDispersionKitCore",
        "harmonic",
        12,
    ),
    (
        "ReflectedCorrelationKitCore",
        "GoldbachCircleToolkit.ReflectedCorrelationKitCore",
        "explicit-bounds",
        33,
    ),
    (
        "HeathBrownIdentityKitCore",
        "GoldbachCircleToolkit.HeathBrownIdentityKitCore",
        "sieve-linnik",
        7,
    ),
    (
        "VaughanLargeSieveBridgeKitCore",
        "GoldbachCircleToolkit.VaughanLargeSieveBridgeKitCore",
        "harmonic",
        25,
    ),
];

#[test]
fn five_merged_kits_have_exact_importable_hits_and_zero_leakage() {
    let loaded = ToolkitCatalog::from_json_str(FIVE_KITS_FIXTURE)
        .expect("ToolkitCatalog accepts the 737ed3e five-kit v2 fixture");
    assert_eq!(loaded.schema_version, 2);
    assert_eq!(loaded.revision.as_deref(), Some(EXPECTED_REVISION));
    assert_eq!(
        loaded.source_repo.as_deref(),
        Some("https://github.com/goldbach-proofs-resources/goldbach-grh-circle-toolkit")
    );

    // Every one of the five kits is present in the snapshot as an importable kit.
    for (id, _, _, _) in EXPECTED_KITS {
        let matches = loaded
            .entries
            .iter()
            .filter(|entry| entry.get("id").and_then(|value| value.as_str()) == Some(id))
            .collect::<Vec<_>>();
        assert_eq!(
            matches.len(),
            1,
            "fixture must contain exactly one row for {id}"
        );
        assert_eq!(
            matches[0].get("kind").and_then(|value| value.as_str()),
            Some("kit")
        );
    }

    for (id, module, stage, symbols) in EXPECTED_KITS {
        for only_importable in [false, true] {
            let result = loaded
                .search(
                    id,
                    None,
                    None,
                    &SignatureIndex::default(),
                    None,
                    None,
                    None,
                    only_importable,
                    10,
                    0,
                )
                .unwrap_or_else(|error| panic!("exact search for {id} failed: {error}"));
            let entries = result["entries"].as_array().expect("entries");
            // Other kits can legitimately import this kit, so the exact-hit
            // contract is one exact-id row ranked first, not a total count of 1.
            let exact_matches = entries.iter().filter(|entry| entry["id"] == id).count();
            assert_eq!(
                exact_matches, 1,
                "exactly one exact-id row for {id} with only_importable={only_importable}"
            );
            assert_eq!(
                entries[0]["id"], id,
                "the exact-id row for {id} must rank first"
            );
            if only_importable {
                for returned in entries {
                    assert_eq!(
                        returned["kind"], "kit",
                        "only_importable=true leaked a non-kit row for {id}"
                    );
                }
            }
            let entry = &entries[0];
            assert_eq!(entry["id"], id);
            assert_eq!(entry["kind"], "kit");
            assert_eq!(entry["import"], module);
            assert_eq!(entry["stage"], stage);
            assert_eq!(
                entry["reuse_mode"], "reference_or_request_import",
                "importable reuse mode for {id}"
            );
            assert_eq!(
                entry["symbols"].as_array().map(Vec::len),
                Some(symbols),
                "symbol count for {id}"
            );
            assert!(entry["path"]
                .as_str()
                .is_some_and(|path| path.ends_with(&format!("{id}.lean"))));
            assert_eq!(
                result["barrier_hits"].as_array().map(Vec::len).unwrap_or(0),
                0,
                "exact kit lookup must not report barrier hits ({id})"
            );
        }
    }

    // Unfiltered broad searches must see the real non-kit rows in the fixture,
    // otherwise the isolation assertions below would be vacuous.
    let mut unfiltered_non_kit_seen = false;
    for query in ["parity", "sieve", "Vaughan"] {
        let unfiltered = loaded
            .search(
                query,
                None,
                None,
                &SignatureIndex::default(),
                None,
                None,
                None,
                false,
                20,
                0,
            )
            .unwrap_or_else(|error| panic!("unfiltered search for {query} failed: {error}"));
        let entries = unfiltered["entries"].as_array().expect("entries");
        unfiltered_non_kit_seen |= entries.iter().any(|entry| entry["kind"] != "kit");
    }
    assert!(
        unfiltered_non_kit_seen,
        "unfiltered broad queries must exercise non-kit rows in the fixture"
    );

    // only_importable=true returns kits only: zero research_reference /
    // literature_caveated / barrier_warning leakage across broad queries.
    for query in [
        "parity",
        "sieve",
        "Vaughan",
        "reflected",
        "Mobius",
        "zeta",
        "HeathBrown",
        "dispersion",
    ] {
        let importable = loaded
            .search(
                query,
                None,
                None,
                &SignatureIndex::default(),
                None,
                None,
                None,
                true,
                20,
                0,
            )
            .unwrap_or_else(|error| panic!("importable search for {query} failed: {error}"));
        for entry in importable["entries"].as_array().expect("entries") {
            assert_eq!(
                entry["kind"], "kit",
                "only_importable=true leaked a non-kit row for query '{query}'"
            );
            assert!(
                matches!(
                    entry["reuse_mode"].as_str(),
                    Some("reference_or_request_import") | Some("direct_import")
                ),
                "only_importable=true leaked reuse_mode {:?} for query '{query}'",
                entry["reuse_mode"]
            );
        }
    }
}
