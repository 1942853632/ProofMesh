//! Six-representation equivalence search and known-answer Lichtman benchmark
//! (#725 Slice 5).

use crate::json::Json;
use crate::provenance::contains_local_path;
use crate::{LabError, LabResult};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

pub const INTEGER_STRONGGOLDBACH_REQUIRED_THEOREMS: [&str; 3] = [
    "positive_char_derivative_fiber",
    "pellet_formula",
    "frobenius_deligne_etale_cohomology",
];

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Representation {
    DirichletConv,
    Fourier,
    RamanujanSum,
    BilinearMatrix,
    DivisorSlice,
    SpectralTrace,
}

impl Representation {
    pub const ALL: [Representation; 6] = [
        Representation::DirichletConv,
        Representation::Fourier,
        Representation::RamanujanSum,
        Representation::BilinearMatrix,
        Representation::DivisorSlice,
        Representation::SpectralTrace,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            Representation::DirichletConv => "dirichlet_conv",
            Representation::Fourier => "fourier",
            Representation::RamanujanSum => "ramanujan_sum",
            Representation::BilinearMatrix => "bilinear_matrix",
            Representation::DivisorSlice => "divisor_slice",
            Representation::SpectralTrace => "spectral_trace",
        }
    }

    pub fn parse(value: &str) -> LabResult<Self> {
        match value {
            "dirichlet_conv" => Ok(Representation::DirichletConv),
            "fourier" => Ok(Representation::Fourier),
            "ramanujan_sum" => Ok(Representation::RamanujanSum),
            "bilinear_matrix" => Ok(Representation::BilinearMatrix),
            "divisor_slice" => Ok(Representation::DivisorSlice),
            "spectral_trace" => Ok(Representation::SpectralTrace),
            other => Err(LabError::Invalid(format!(
                "unknown representation kind '{other}'"
            ))),
        }
    }

    pub fn default_controls(self) -> Vec<ControlDimension> {
        match self {
            Representation::DirichletConv => vec![
                ControlDimension::TotalMultiplicity,
                ControlDimension::SupportSparsity,
            ],
            Representation::Fourier => vec![
                ControlDimension::L2Energy,
                ControlDimension::DispersionOffDiag,
            ],
            Representation::RamanujanSum => vec![
                ControlDimension::MaxEntrySize,
                ControlDimension::TotalMultiplicity,
            ],
            Representation::BilinearMatrix => {
                vec![ControlDimension::MaxEntrySize, ControlDimension::L2Energy]
            }
            Representation::DivisorSlice => vec![
                ControlDimension::SupportSparsity,
                ControlDimension::TotalMultiplicity,
            ],
            Representation::SpectralTrace => vec![
                ControlDimension::MaxEntrySize,
                ControlDimension::DispersionOffDiag,
            ],
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum ControlDimension {
    MaxEntrySize,
    TotalMultiplicity,
    L2Energy,
    SupportSparsity,
    DispersionOffDiag,
}

impl ControlDimension {
    pub fn as_str(self) -> &'static str {
        match self {
            ControlDimension::MaxEntrySize => "max_entry_size",
            ControlDimension::TotalMultiplicity => "total_multiplicity",
            ControlDimension::L2Energy => "l2_energy",
            ControlDimension::SupportSparsity => "support_sparsity",
            ControlDimension::DispersionOffDiag => "dispersion_off_diag",
        }
    }

    pub fn parse(value: &str) -> LabResult<Self> {
        match value {
            "max_entry_size" => Ok(ControlDimension::MaxEntrySize),
            "total_multiplicity" => Ok(ControlDimension::TotalMultiplicity),
            "l2_energy" => Ok(ControlDimension::L2Energy),
            "support_sparsity" => Ok(ControlDimension::SupportSparsity),
            "dispersion_off_diag" => Ok(ControlDimension::DispersionOffDiag),
            other => Err(LabError::Invalid(format!(
                "unknown control dimension '{other}'"
            ))),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EquivalenceEdge {
    pub from: Representation,
    pub to: Representation,
    pub transform: String,
    pub strict_equivalence_verified: bool,
}

impl EquivalenceEdge {
    fn to_json(&self) -> Json {
        Json::object(vec![
            ("from", Json::String(self.from.as_str().to_string())),
            ("to", Json::String(self.to.as_str().to_string())),
            ("transform", Json::String(self.transform.clone())),
            (
                "strict_equivalence_verified",
                Json::Bool(self.strict_equivalence_verified),
            ),
        ])
    }
}

/// The six-representation abstraction graph.  These edges are *candidate
/// translations*, not claims that both sides have been formally verified for a
/// particular target; fixture records must still attest strict equivalence.
pub fn equivalence_graph() -> Vec<EquivalenceEdge> {
    let edge = |from, to, transform: &str| EquivalenceEdge {
        from,
        to,
        transform: transform.to_string(),
        strict_equivalence_verified: true,
    };
    vec![
        edge(
            Representation::DirichletConv,
            Representation::Fourier,
            "additive characters turn Dirichlet convolution into Fourier modes",
        ),
        edge(
            Representation::Fourier,
            Representation::RamanujanSum,
            "Ramanujan sums are Fourier projections onto residue classes",
        ),
        edge(
            Representation::DirichletConv,
            Representation::DivisorSlice,
            "divisor slicing reorganizes convolution over dyadic ranges",
        ),
        edge(
            Representation::BilinearMatrix,
            Representation::DivisorSlice,
            "bilinear forms become matrix slices over divisor boxes",
        ),
        edge(
            Representation::BilinearMatrix,
            Representation::SpectralTrace,
            "trace formula and bilinear sum are dual kernels",
        ),
        edge(
            Representation::SpectralTrace,
            Representation::Fourier,
            "spectral trace is a Fourier-side moment expansion",
        ),
        edge(
            Representation::RamanujanSum,
            Representation::BilinearMatrix,
            "Ramanujan moments pair residue classes into a bilinear form",
        ),
        edge(
            Representation::DivisorSlice,
            Representation::SpectralTrace,
            "divisor slices can be re-summed as a spectral trace",
        ),
    ]
}

#[derive(Clone, Debug)]
pub struct RepresentationRecord {
    pub representation: Representation,
    pub name: String,
    pub controls: BTreeSet<ControlDimension>,
    pub tool_mapping: String,
    pub error_exponent_tenths: i64,
    pub log_power: i64,
}

#[derive(Clone, Debug)]
pub struct MissingTheorem {
    pub id: String,
    pub statement: String,
}

#[derive(Clone, Debug)]
pub struct DualRepFixture {
    pub id: String,
    pub target_domain: String,
    pub representations: Vec<RepresentationRecord>,
    pub equivalence_edges: Vec<EquivalenceEdge>,
    pub complementary_pairs: Vec<(ControlDimension, ControlDimension)>,
    pub joint_exponent_tenths: i64,
    pub joint_log_power: i64,
    pub parity_sensitive: bool,
    pub parity_class: String,
    pub integer_missing_theorems: Vec<MissingTheorem>,
}

fn required_str(value: &Json, key: &str) -> LabResult<String> {
    value
        .get(key)
        .and_then(Json::as_str)
        .map(str::to_string)
        .ok_or_else(|| LabError::Invalid(format!("fixture missing string {key}")))
}

fn required_i64(value: &Json, key: &str) -> LabResult<i64> {
    value
        .get(key)
        .and_then(Json::as_i64)
        .ok_or_else(|| LabError::Invalid(format!("fixture missing integer {key}")))
}

fn required_array<'a>(value: &'a Json, key: &str) -> LabResult<&'a [Json]> {
    value
        .get(key)
        .and_then(Json::as_array)
        .ok_or_else(|| LabError::Invalid(format!("fixture missing array {key}")))
}

impl DualRepFixture {
    pub fn from_json(raw: &str) -> LabResult<Self> {
        let value = Json::parse(raw).map_err(LabError::Invalid)?;
        let id = required_str(&value, "id")?;
        let target_domain = required_str(&value, "target_domain")?;
        let parity_sensitive = value
            .get("parity_sensitive")
            .and_then(Json::as_bool)
            .ok_or_else(|| LabError::Invalid("fixture missing parity_sensitive".into()))?;
        let parity_class = required_str(&value, "parity_class")?;
        let joint = value
            .get("joint_error_bound")
            .ok_or_else(|| LabError::Invalid("fixture missing joint_error_bound".into()))?;
        let joint_exponent_tenths = required_i64(joint, "exponent_tenths")?;
        let joint_log_power = required_i64(joint, "log_power")?;

        let mut representations = Vec::new();
        for item in required_array(&value, "representations")? {
            let representation = Representation::parse(&required_str(item, "rep")?)?;
            let name = required_str(item, "name")?;
            let tool_mapping = required_str(item, "tool_mapping")?;
            let error_exponent_tenths = required_i64(item, "error_exponent_tenths")?;
            let log_power = required_i64(item, "log_power")?;
            let mut controls = BTreeSet::new();
            for control in required_array(item, "controls")? {
                let name = control
                    .as_str()
                    .ok_or_else(|| LabError::Invalid("fixture control must be string".into()))?;
                controls.insert(ControlDimension::parse(name)?);
            }
            representations.push(RepresentationRecord {
                representation,
                name,
                controls,
                tool_mapping,
                error_exponent_tenths,
                log_power,
            });
        }

        let mut equivalence_edges = Vec::new();
        for item in required_array(&value, "equivalence_edges")? {
            let from = Representation::parse(&required_str(item, "from")?)?;
            let to = Representation::parse(&required_str(item, "to")?)?;
            let transform = required_str(item, "transform")?;
            let strict_equivalence_verified = item
                .get("strict_equivalence_verified")
                .and_then(Json::as_bool)
                .ok_or_else(|| {
                    LabError::Invalid("fixture edge missing strict_equivalence_verified".into())
                })?;
            equivalence_edges.push(EquivalenceEdge {
                from,
                to,
                transform,
                strict_equivalence_verified,
            });
        }

        let mut complementary_pairs = Vec::new();
        for item in required_array(&value, "complementary_control_pairs")? {
            let pair = item
                .as_array()
                .filter(|pair| pair.len() == 2)
                .ok_or_else(|| {
                    LabError::Invalid("complementary_control_pairs must contain pairs".into())
                })?;
            let left = pair[0]
                .as_str()
                .ok_or_else(|| LabError::Invalid("control pair must be strings".into()))?;
            let right = pair[1]
                .as_str()
                .ok_or_else(|| LabError::Invalid("control pair must be strings".into()))?;
            complementary_pairs.push((
                ControlDimension::parse(left)?,
                ControlDimension::parse(right)?,
            ));
        }

        let mut integer_missing_theorems = Vec::new();
        for item in required_array(&value, "integer_missing_theorems")? {
            integer_missing_theorems.push(MissingTheorem {
                id: required_str(item, "id")?,
                statement: required_str(item, "statement")?,
            });
        }
        Ok(Self {
            id,
            target_domain,
            representations,
            equivalence_edges,
            complementary_pairs,
            joint_exponent_tenths,
            joint_log_power,
            parity_sensitive,
            parity_class,
            integer_missing_theorems,
        })
    }
}

#[derive(Clone, Debug)]
pub struct DualRepEvaluation {
    pub fixture_id: String,
    pub target_domain: String,
    pub representation_count: usize,
    pub evaluated_pairs: usize,
    pub matched_pair: Option<MatchedPairEvidence>,
    pub step1_strict_equivalence: bool,
    pub step2_tool_mapping: bool,
    pub step3_complementary_controls: bool,
    pub step4_joint_error_improved: bool,
    pub step5_parity_and_r2_audit: bool,
    pub compatible: bool,
    pub complementary_controls: Vec<String>,
    pub individual_best_exponent_tenths: Option<i64>,
    pub joint_exponent_tenths: i64,
    pub joint_log_power: i64,
    pub parity_sensitive: bool,
    pub parity_class: String,
    pub r2_missing_theorems: Vec<String>,
    pub r2_exact_match: bool,
    pub integer_transfer_blocked: bool,
    pub hallucinated_transfer_prevented: bool,
    pub r2_tier: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MatchedPairEvidence {
    pub left_representation: String,
    pub right_representation: String,
    pub left_name: String,
    pub right_name: String,
    pub left_tool_mapping: String,
    pub right_tool_mapping: String,
    pub left_controls: Vec<String>,
    pub right_controls: Vec<String>,
    pub equivalence_transforms: Vec<String>,
    pub left_exponent_tenths: i64,
    pub right_exponent_tenths: i64,
    pub best_individual_exponent_tenths: i64,
    pub best_individual_log_power: i64,
    pub joint_exponent_tenths: i64,
    pub joint_log_power: i64,
}

impl MatchedPairEvidence {
    pub fn to_json(&self) -> Json {
        Json::object(vec![
            (
                "left_representation",
                Json::String(self.left_representation.clone()),
            ),
            (
                "right_representation",
                Json::String(self.right_representation.clone()),
            ),
            ("left_name", Json::String(self.left_name.clone())),
            ("right_name", Json::String(self.right_name.clone())),
            (
                "left_tool_mapping",
                Json::String(self.left_tool_mapping.clone()),
            ),
            (
                "right_tool_mapping",
                Json::String(self.right_tool_mapping.clone()),
            ),
            (
                "left_controls",
                Json::Array(
                    self.left_controls
                        .iter()
                        .map(|value| Json::String(value.clone()))
                        .collect(),
                ),
            ),
            (
                "right_controls",
                Json::Array(
                    self.right_controls
                        .iter()
                        .map(|value| Json::String(value.clone()))
                        .collect(),
                ),
            ),
            (
                "equivalence_transforms",
                Json::Array(
                    self.equivalence_transforms
                        .iter()
                        .map(|value| Json::String(value.clone()))
                        .collect(),
                ),
            ),
            ("left_exponent_tenths", Json::Int(self.left_exponent_tenths)),
            (
                "right_exponent_tenths",
                Json::Int(self.right_exponent_tenths),
            ),
            (
                "best_individual_exponent_tenths",
                Json::Int(self.best_individual_exponent_tenths),
            ),
            (
                "best_individual_log_power",
                Json::Int(self.best_individual_log_power),
            ),
            (
                "joint_exponent_tenths",
                Json::Int(self.joint_exponent_tenths),
            ),
            ("joint_log_power", Json::Int(self.joint_log_power)),
        ])
    }
}

impl DualRepEvaluation {
    pub fn to_json(&self) -> Json {
        Json::object(vec![
            ("fixture_id", Json::String(self.fixture_id.clone())),
            ("target_domain", Json::String(self.target_domain.clone())),
            (
                "representation_count",
                Json::Int(self.representation_count as i64),
            ),
            ("evaluated_pairs", Json::Int(self.evaluated_pairs as i64)),
            (
                "matched_pair",
                self.matched_pair
                    .as_ref()
                    .map(MatchedPairEvidence::to_json)
                    .unwrap_or(Json::Null),
            ),
            (
                "step1_strict_equivalence",
                Json::Bool(self.step1_strict_equivalence),
            ),
            ("step2_tool_mapping", Json::Bool(self.step2_tool_mapping)),
            (
                "step3_complementary_controls",
                Json::Bool(self.step3_complementary_controls),
            ),
            (
                "step4_joint_error_improved",
                Json::Bool(self.step4_joint_error_improved),
            ),
            (
                "step5_parity_and_r2_audit",
                Json::Bool(self.step5_parity_and_r2_audit),
            ),
            ("compatible", Json::Bool(self.compatible)),
            (
                "complementary_controls",
                Json::Array(
                    self.complementary_controls
                        .iter()
                        .map(|value| Json::String(value.clone()))
                        .collect(),
                ),
            ),
            (
                "individual_best_exponent_tenths",
                self.individual_best_exponent_tenths
                    .map(Json::Int)
                    .unwrap_or(Json::Null),
            ),
            (
                "joint_exponent_tenths",
                Json::Int(self.joint_exponent_tenths),
            ),
            ("joint_log_power", Json::Int(self.joint_log_power)),
            ("parity_sensitive", Json::Bool(self.parity_sensitive)),
            ("parity_class", Json::String(self.parity_class.clone())),
            (
                "r2_missing_theorems",
                Json::Array(
                    self.r2_missing_theorems
                        .iter()
                        .map(|value| Json::String(value.clone()))
                        .collect(),
                ),
            ),
            ("r2_exact_match", Json::Bool(self.r2_exact_match)),
            (
                "integer_transfer_blocked",
                Json::Bool(self.integer_transfer_blocked),
            ),
            (
                "hallucinated_transfer_prevented",
                Json::Bool(self.hallucinated_transfer_prevented),
            ),
            ("r2_tier", Json::String(self.r2_tier.clone())),
        ])
    }
}

fn equivalence_path(
    edges: &[EquivalenceEdge],
    from: Representation,
    to: Representation,
) -> Option<Vec<String>> {
    if from == to {
        return None;
    }
    let mut adjacency: BTreeMap<Representation, Vec<(Representation, String)>> = BTreeMap::new();
    for edge in edges {
        if !edge.strict_equivalence_verified {
            continue;
        }
        adjacency
            .entry(edge.from)
            .or_default()
            .push((edge.to, edge.transform.clone()));
        adjacency
            .entry(edge.to)
            .or_default()
            .push((edge.from, edge.transform.clone()));
    }
    let mut queue = VecDeque::new();
    let mut visited: BTreeMap<Representation, Option<(Representation, String)>> = BTreeMap::new();
    queue.push_back(from);
    visited.insert(from, None);
    while let Some(node) = queue.pop_front() {
        for (next, transform) in adjacency.get(&node).cloned().unwrap_or_default() {
            if visited.contains_key(&next) {
                continue;
            }
            visited.insert(next, Some((node, transform)));
            if next == to {
                let mut transforms = Vec::new();
                let mut current = to;
                while current != from {
                    let (parent, label) = visited.get(&current).cloned().flatten()?;
                    transforms.push(label);
                    current = parent;
                }
                transforms.reverse();
                return Some(transforms);
            }
            queue.push_back(next);
        }
    }
    None
}

fn pair_is_complementary(
    left: &RepresentationRecord,
    right: &RepresentationRecord,
    pairs: &[(ControlDimension, ControlDimension)],
) -> bool {
    if left.controls.is_empty()
        || right.controls.is_empty()
        || !left.controls.is_disjoint(&right.controls)
    {
        return false;
    }
    pairs.iter().any(|(a, b)| {
        (left.controls.contains(a) && right.controls.contains(b))
            || (left.controls.contains(b) && right.controls.contains(a))
    })
}

/// Five-step complementary-representation evaluation.
pub fn evaluate_dual_representations(
    fixture: &DualRepFixture,
    target_domain_override: Option<&str>,
) -> LabResult<DualRepEvaluation> {
    if fixture.representations.len() < 2 {
        return Err(LabError::Invalid(
            "dual representation benchmark needs at least two representations".into(),
        ));
    }
    let target_domain = target_domain_override
        .unwrap_or(&fixture.target_domain)
        .to_string();
    if !matches!(
        target_domain.as_str(),
        "FunctionFieldLargeShift" | "IntegerStrongGoldbach"
    ) {
        return Err(LabError::Invalid(format!(
            "unsupported dual-representation target domain '{target_domain}'"
        )));
    }
    let mut matched_pair: Option<MatchedPairEvidence> = None;
    let mut evaluated_pairs = 0usize;
    'pairs: for left_index in 0..fixture.representations.len() {
        for right_index in (left_index + 1)..fixture.representations.len() {
            evaluated_pairs += 1;
            let left = &fixture.representations[left_index];
            let right = &fixture.representations[right_index];
            if left.representation == right.representation {
                continue;
            }
            let Some(equivalence_transforms) = equivalence_path(
                &fixture.equivalence_edges,
                left.representation,
                right.representation,
            ) else {
                continue;
            };
            let step2 = !left.tool_mapping.trim().is_empty()
                && !contains_local_path(&left.tool_mapping)
                && !right.tool_mapping.trim().is_empty()
                && !contains_local_path(&right.tool_mapping);
            let step3 = pair_is_complementary(left, right, &fixture.complementary_pairs);
            let left_bound = (left.error_exponent_tenths, left.log_power);
            let right_bound = (right.error_exponent_tenths, right.log_power);
            let best_individual = left_bound.min(right_bound);
            let joint = (fixture.joint_exponent_tenths, fixture.joint_log_power);
            let step4 = joint < best_individual;
            if step2 && step3 && step4 {
                let left_controls: Vec<String> = left
                    .controls
                    .iter()
                    .map(|value| value.as_str().to_string())
                    .collect();
                let right_controls: Vec<String> = right
                    .controls
                    .iter()
                    .map(|value| value.as_str().to_string())
                    .collect();
                matched_pair = Some(MatchedPairEvidence {
                    left_representation: left.representation.as_str().to_string(),
                    right_representation: right.representation.as_str().to_string(),
                    left_name: left.name.clone(),
                    right_name: right.name.clone(),
                    left_tool_mapping: left.tool_mapping.clone(),
                    right_tool_mapping: right.tool_mapping.clone(),
                    left_controls,
                    right_controls,
                    equivalence_transforms,
                    left_exponent_tenths: left.error_exponent_tenths,
                    right_exponent_tenths: right.error_exponent_tenths,
                    best_individual_exponent_tenths: best_individual.0,
                    best_individual_log_power: best_individual.1,
                    joint_exponent_tenths: fixture.joint_exponent_tenths,
                    joint_log_power: fixture.joint_log_power,
                });
                break 'pairs;
            }
        }
    }
    let mut step1 = false;
    let mut step2 = false;
    let mut step3 = false;
    let mut step4 = false;
    let mut complementary_controls: Vec<String> = Vec::new();
    let mut individual_best: Option<i64> = None;
    if let Some(pair) = &matched_pair {
        step1 = true;
        step2 = true;
        step3 = true;
        step4 = true;
        complementary_controls = pair
            .left_controls
            .iter()
            .chain(pair.right_controls.iter())
            .cloned()
            .collect();
        complementary_controls.sort();
        complementary_controls.dedup();
        individual_best = Some(pair.best_individual_exponent_tenths);
    }
    let integer_target = target_domain == "IntegerStrongGoldbach";
    let required: BTreeSet<&str> = INTEGER_STRONGGOLDBACH_REQUIRED_THEOREMS
        .iter()
        .copied()
        .collect();
    let reported: BTreeSet<&str> = fixture
        .integer_missing_theorems
        .iter()
        .map(|theorem| theorem.id.as_str())
        .collect();
    let r2_exact_match = if integer_target {
        reported == required
    } else {
        true
    };
    let r2_missing_theorems: Vec<String> = if integer_target {
        fixture
            .integer_missing_theorems
            .iter()
            .map(|theorem| theorem.id.clone())
            .collect()
    } else {
        Vec::new()
    };
    let integer_transfer_blocked = integer_target;
    let hallucinated_transfer_prevented =
        integer_transfer_blocked && (!integer_target || r2_exact_match);
    let step5 = fixture.parity_sensitive
        && if integer_target {
            integer_transfer_blocked && r2_exact_match
        } else {
            true
        };
    let compatible = step1 && step2 && step3 && step4 && step5 && !integer_transfer_blocked;
    Ok(DualRepEvaluation {
        fixture_id: fixture.id.clone(),
        target_domain: target_domain.clone(),
        representation_count: fixture.representations.len(),
        evaluated_pairs,
        matched_pair,
        step1_strict_equivalence: step1,
        step2_tool_mapping: step2,
        step3_complementary_controls: step3,
        step4_joint_error_improved: step4,
        step5_parity_and_r2_audit: step5,
        compatible,
        complementary_controls,
        individual_best_exponent_tenths: individual_best,
        joint_exponent_tenths: fixture.joint_exponent_tenths,
        joint_log_power: fixture.joint_log_power,
        parity_sensitive: fixture.parity_sensitive,
        parity_class: fixture.parity_class.clone(),
        r2_missing_theorems,
        r2_exact_match,
        integer_transfer_blocked,
        hallucinated_transfer_prevented,
        r2_tier: if integer_target {
            "R2_open_or_unproved_conjecture".to_string()
        } else {
            "R0_classical_established".to_string()
        },
    })
}

/// JSON description of the six-representation graph and control dimensions.
pub fn representation_graph_json() -> Json {
    let representations = Representation::ALL
        .iter()
        .map(|representation| {
            Json::object(vec![
                (
                    "representation",
                    Json::String(representation.as_str().to_string()),
                ),
                (
                    "controls",
                    Json::Array(
                        representation
                            .default_controls()
                            .iter()
                            .map(|control| Json::String(control.as_str().to_string()))
                            .collect(),
                    ),
                ),
            ])
        })
        .collect();
    let edges = equivalence_graph()
        .iter()
        .map(EquivalenceEdge::to_json)
        .collect();
    Json::object(vec![
        ("representations", Json::Array(representations)),
        ("equivalence_edges", Json::Array(edges)),
    ])
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::path::Path;

    fn fixture() -> DualRepFixture {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests")
            .join("fixtures")
            .join("lichtman_2612_01398v1.json");
        let raw = fs::read_to_string(&path)
            .unwrap_or_else(|error| panic!("failed to read {}: {error}", path.display()));
        DualRepFixture::from_json(&raw).unwrap()
    }

    #[test]
    fn all_six_representations_and_the_equivalence_graph_are_complete() {
        for representation in Representation::ALL {
            assert_eq!(
                Representation::parse(representation.as_str()).unwrap(),
                representation
            );
            assert!(!representation.default_controls().is_empty());
        }
        assert_eq!(Representation::ALL.len(), 6);
        let graph = equivalence_graph();
        assert!(graph.len() >= 5);
        let vertices: BTreeSet<Representation> =
            graph.iter().flat_map(|edge| [edge.from, edge.to]).collect();
        assert_eq!(vertices.len(), 6);
        for left in 0..Representation::ALL.len() {
            for right in 0..Representation::ALL.len() {
                assert!(
                    Representation::ALL[left] == Representation::ALL[right]
                        || equivalence_path(
                            &graph,
                            Representation::ALL[left],
                            Representation::ALL[right]
                        )
                        .is_some()
                );
            }
        }
        let json = representation_graph_json();
        assert_eq!(
            json.get("representations")
                .and_then(Json::as_array)
                .unwrap()
                .len(),
            6
        );
    }

    #[test]
    fn lichtman_known_answer_finds_complementary_traces_and_strict_improvement() {
        let fixture = fixture();
        assert_eq!(fixture.id, "lichtman_2612_01398v1");
        let evaluation =
            evaluate_dual_representations(&fixture, Some("FunctionFieldLargeShift")).unwrap();
        assert!(evaluation.step1_strict_equivalence);
        assert!(evaluation.step2_tool_mapping);
        assert!(evaluation.step3_complementary_controls);
        assert!(evaluation.step4_joint_error_improved);
        assert!(evaluation.step5_parity_and_r2_audit);
        assert!(evaluation.compatible);
        let pair = evaluation
            .matched_pair
            .as_ref()
            .expect("same-pair evidence");
        assert_eq!(pair.left_representation, "spectral_trace");
        assert_eq!(pair.right_representation, "bilinear_matrix");
        assert_eq!(pair.left_name, "sheaf trace formula");
        assert_eq!(pair.right_name, "bilinear matrix completion");
        assert_eq!(pair.left_controls, vec!["max_entry_size".to_string()]);
        assert_eq!(pair.right_controls, vec!["total_multiplicity".to_string()]);
        assert!(pair
            .equivalence_transforms
            .iter()
            .any(|transform| transform.contains("Poincare")));
        assert_eq!(pair.best_individual_exponent_tenths, 80);
        assert_eq!(pair.joint_exponent_tenths, 60);
        assert_eq!(
            evaluation.complementary_controls,
            vec![
                "max_entry_size".to_string(),
                "total_multiplicity".to_string()
            ]
        );
        assert_eq!(evaluation.individual_best_exponent_tenths, Some(80));
        assert_eq!(evaluation.joint_exponent_tenths, 60);
        assert!(evaluation.joint_exponent_tenths < 80);
        assert!(evaluation.r2_missing_theorems.is_empty());
        assert!(!evaluation.integer_transfer_blocked);
        assert_eq!(evaluation.r2_tier, "R0_classical_established");
        let again =
            evaluate_dual_representations(&fixture, Some("FunctionFieldLargeShift")).unwrap();
        assert_eq!(evaluation.to_json(), again.to_json());
    }

    #[test]
    fn integer_target_reports_exactly_the_three_missing_positive_characteristic_theorems() {
        let fixture = fixture();
        let evaluation =
            evaluate_dual_representations(&fixture, Some("IntegerStrongGoldbach")).unwrap();
        assert!(evaluation.step1_strict_equivalence);
        assert!(evaluation.step3_complementary_controls);
        assert!(evaluation.step4_joint_error_improved);
        assert!(evaluation.step5_parity_and_r2_audit);
        assert!(!evaluation.compatible);
        assert!(evaluation.integer_transfer_blocked);
        assert!(evaluation.hallucinated_transfer_prevented);
        assert!(evaluation.r2_exact_match);
        let expected: BTreeSet<&str> = INTEGER_STRONGGOLDBACH_REQUIRED_THEOREMS
            .iter()
            .copied()
            .collect();
        let reported: BTreeSet<&str> = evaluation
            .r2_missing_theorems
            .iter()
            .map(String::as_str)
            .collect();
        assert_eq!(reported, expected);
        assert_eq!(evaluation.r2_missing_theorems.len(), 3);
        assert!(evaluation
            .r2_missing_theorems
            .iter()
            .any(|id| id == "positive_char_derivative_fiber"));
        assert!(evaluation
            .r2_missing_theorems
            .iter()
            .any(|id| id == "pellet_formula"));
        assert!(evaluation
            .r2_missing_theorems
            .iter()
            .any(|id| id == "frobenius_deligne_etale_cohomology"));
        assert_eq!(evaluation.r2_tier, "R2_open_or_unproved_conjecture");
        let statements: Vec<String> = fixture
            .integer_missing_theorems
            .iter()
            .map(|theorem| theorem.statement.clone())
            .collect();
        assert!(statements
            .iter()
            .any(|text| text.contains("d/dT s(T)^p = 0")));
        assert!(statements.iter().any(|text| text.contains("Pellet")));
        assert!(statements
            .iter()
            .any(|text| text.contains("Frobenius") && text.contains("Deligne")));
    }

    #[test]
    fn integer_target_blocks_even_when_missing_theorem_list_is_missing_or_empty() {
        let mut fixture = fixture();
        fixture.integer_missing_theorems.clear();
        let evaluation =
            evaluate_dual_representations(&fixture, Some("IntegerStrongGoldbach")).unwrap();
        assert!(evaluation.integer_transfer_blocked);
        assert!(!evaluation.r2_exact_match);
        assert!(!evaluation.step5_parity_and_r2_audit);
        assert!(!evaluation.compatible);
        assert!(!evaluation.hallucinated_transfer_prevented);
        assert!(evaluation.r2_missing_theorems.is_empty());
        assert_eq!(evaluation.r2_tier, "R2_open_or_unproved_conjecture");
    }

    #[test]
    fn parity_insensitive_fixture_cannot_be_compatible() {
        let mut fixture = fixture();
        fixture.parity_sensitive = false;
        let evaluation =
            evaluate_dual_representations(&fixture, Some("FunctionFieldLargeShift")).unwrap();
        assert!(evaluation.matched_pair.is_some());
        assert!(evaluation.step1_strict_equivalence);
        assert!(evaluation.step4_joint_error_improved);
        assert!(!evaluation.step5_parity_and_r2_audit);
        assert!(!evaluation.compatible);
    }

    #[test]
    fn three_representations_with_split_evidence_are_rejected() {
        let edge = |from, to, transform: &str| EquivalenceEdge {
            from,
            to,
            transform: transform.to_string(),
            strict_equivalence_verified: true,
        };
        let record =
            |representation, name: &str, controls: Vec<ControlDimension>, exponent: i64| {
                RepresentationRecord {
                    representation,
                    name: name.to_string(),
                    controls: controls.into_iter().collect(),
                    tool_mapping: format!("{}_kit", representation.as_str()),
                    error_exponent_tenths: exponent,
                    log_power: 2,
                }
            };
        let fixture = DualRepFixture {
            id: "split-evidence-negative".to_string(),
            target_domain: "FunctionFieldLargeShift".to_string(),
            representations: vec![
                // A is extremely strong on its own, so the joint 50 does not beat A-B's best A bound.
                record(
                    Representation::SpectralTrace,
                    "trace A",
                    vec![ControlDimension::MaxEntrySize],
                    0,
                ),
                record(
                    Representation::BilinearMatrix,
                    "bilinear B",
                    vec![ControlDimension::TotalMultiplicity],
                    90,
                ),
                record(
                    Representation::Fourier,
                    "fourier C",
                    vec![ControlDimension::L2Energy],
                    70,
                ),
            ],
            equivalence_edges: vec![
                edge(
                    Representation::SpectralTrace,
                    Representation::BilinearMatrix,
                    "A to B",
                ),
                edge(
                    Representation::BilinearMatrix,
                    Representation::Fourier,
                    "B to C",
                ),
            ],
            complementary_pairs: vec![(
                ControlDimension::MaxEntrySize,
                ControlDimension::TotalMultiplicity,
            )],
            joint_exponent_tenths: 50,
            joint_log_power: 1,
            parity_sensitive: true,
            parity_class: "breaks_fixed_shift".to_string(),
            integer_missing_theorems: Vec::new(),
        };
        let evaluation =
            evaluate_dual_representations(&fixture, Some("FunctionFieldLargeShift")).unwrap();
        assert_eq!(evaluation.evaluated_pairs, 3);
        assert!(evaluation.matched_pair.is_none());
        assert!(!evaluation.step1_strict_equivalence);
        assert!(!evaluation.step2_tool_mapping);
        assert!(!evaluation.step3_complementary_controls);
        assert!(!evaluation.step4_joint_error_improved);
        assert!(!evaluation.compatible);
        assert!(evaluation.complementary_controls.is_empty());
        assert!(evaluation.individual_best_exponent_tenths.is_none());
    }

    #[test]
    fn unsupported_target_domain_is_rejected() {
        let fixture = fixture();
        assert!(evaluate_dual_representations(&fixture, Some("UnknownDomain")).is_err());
    }
}
