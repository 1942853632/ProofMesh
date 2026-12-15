//! Round-trip compatibility for the catalog exported by `pm-parity-lab` (#727).

use pm_parity_lab::probes::{batch_catalog_payload, load_candidate_bytes, run_probe_with_source};
use pm_parity_lab::provenance::engine_source_sha256;
use pm_parity_lab::sieve::Deadline;
use pm_parity_lab::DataSplit;
use pm_service::mcp::signatures::SignatureIndex;
use pm_service::mcp::toolkit::ToolkitCatalog;

const CANDIDATE: &str =
    include_str!("../../pm-parity-lab/tests/fixtures/reflection_small.v02.json");

#[test]
fn exported_catalog_loads_searches_with_matching_metadata_and_excludes_research_when_importing() {
    let spec = load_candidate_bytes(CANDIDATE.as_bytes()).expect("candidate");
    let report = run_probe_with_source(
        &spec,
        5_000,
        DataSplit::Explore,
        &engine_source_sha256(),
        &Deadline::none(),
    )
    .expect("probe report");
    let report_sha256 = report
        .get("report_sha256")
        .and_then(pm_parity_lab::json::Json::as_str)
        .expect("report digest")
        .to_string();
    let catalog = batch_catalog_payload(
        &[(&report, None)],
        Some(&"c".repeat(40)),
        Some("leanprover/lean4:v4.36.0"),
        None,
        Some("Finset signature"),
    )
    .expect("catalog payload");
    let loaded = ToolkitCatalog::from_json_str(&catalog.to_compact_sorted_string())
        .expect("ToolkitCatalog accepts exported v1 catalog");
    let result = loaded
        .search(
            "reflection_mobius",
            None,
            None,
            &SignatureIndex::default(),
            None,
            Some("research"),
            None,
            false,
            10,
            0,
        )
        .expect("search exported catalog");
    let entries = result["entries"].as_array().expect("entries");
    assert_eq!(entries.len(), 1);
    let entry = &entries[0];
    assert_eq!(entry["id"], "goldbach-reflection-mobius-small");
    assert_eq!(entry["probe_type"], "reflection_mobius");
    assert_eq!(entry["target_node"], "short2_simultaneous_peaks");
    assert_eq!(entry["rough_control_verdict"], "negative_finding");
    assert_eq!(entry["config_sha256"], spec.config_sha256);
    assert_eq!(entry["report_sha256"], report_sha256);
    assert_eq!(entry["reuse_mode"], "research_reference");
    assert!(entry.get("import").is_none());

    let by_config = loaded
        .search(
            &spec.config_sha256,
            None,
            None,
            &SignatureIndex::default(),
            None,
            Some("research"),
            None,
            false,
            10,
            0,
        )
        .expect("search by config digest");
    assert_eq!(
        by_config["entries"][0]["id"],
        "goldbach-reflection-mobius-small"
    );

    let importable = loaded
        .search(
            "reflection_mobius",
            None,
            None,
            &SignatureIndex::default(),
            None,
            None,
            None,
            true,
            10,
            0,
        )
        .expect("only_importable search");
    assert!(importable["entries"].as_array().unwrap().is_empty());
}
