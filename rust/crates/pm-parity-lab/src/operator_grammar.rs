//! Arithmetic-operator grammar and separator-driven CEGIS expansion (#725 Slice 5).
//!
//! The mask projection is the same 3×3 nine-cell bookkeeping used by Slice 2's
//! symbolic dictionary.  A separator certificate `y` from a failed dictionary
//! is reused as a hard constraint: only candidates with `⟨y, a_new⟩ ≠ 0`
//! survive, and equivalent rewrites are merged by canonical `family_id`.

use crate::json::Json;
use crate::sha256::sha256_hex;
use crate::symbolic_dict::DictTerm;
use crate::{LabError, LabResult};
use std::collections::BTreeSet;

pub const MASK_CELLS: usize = 9;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum BaseOp {
    Mu,
    Lambda,
    One,
    Log,
    Liouville,
    DivisorK(u8),
    DirichletChar(u32),
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum Expr {
    Base(BaseOp),
    Conv(Box<Expr>, Box<Expr>),
    Trunc(u32, Box<Expr>),
    Rough(u32, Box<Expr>),
    Smooth(u32, Box<Expr>),
    Reflect(u32, Box<Expr>),
    Sub(Box<Expr>, Box<Expr>),
    WeightedShift(i32, Box<Expr>),
}

impl BaseOp {
    pub fn canonical(self) -> String {
        match self {
            BaseOp::Mu => "mu".to_string(),
            BaseOp::Lambda => "lambda".to_string(),
            BaseOp::One => "one".to_string(),
            BaseOp::Log => "log".to_string(),
            BaseOp::Liouville => "liouville".to_string(),
            BaseOp::DivisorK(k) => format!("divisor_k({k})"),
            BaseOp::DirichletChar(modulus) => format!("dirichlet_char({modulus})"),
        }
    }

    pub fn mask(self) -> [i64; MASK_CELLS] {
        match self {
            BaseOp::Mu => [1, 0, 0, 1, 0, 0, 0, 0, 0],
            BaseOp::Lambda => [0, 1, 0, 0, 1, 0, 0, 0, 0],
            BaseOp::One => [1; MASK_CELLS],
            BaseOp::Log => [0, 0, 1, 0, 0, 1, 0, 0, 0],
            BaseOp::Liouville => [0, 0, 0, 0, 0, 0, 1, 1, 1],
            BaseOp::DivisorK(k) => {
                let mut mask = [0i64; MASK_CELLS];
                for (index, cell) in mask.iter_mut().enumerate() {
                    if (index as u64 + u64::from(k)).is_multiple_of(2) {
                        *cell = 1;
                    }
                }
                mask
            }
            BaseOp::DirichletChar(modulus) => {
                let mut mask = [0i64; MASK_CELLS];
                for (index, cell) in mask.iter_mut().enumerate() {
                    if (index as u64 + u64::from(modulus)).is_multiple_of(2) {
                        *cell = 1;
                    }
                }
                mask
            }
        }
    }
}

impl Expr {
    pub fn canonical(&self) -> String {
        match self {
            Expr::Base(base) => base.canonical(),
            Expr::Conv(left, right) => {
                let mut operands = [left.canonical(), right.canonical()];
                operands.sort();
                format!("conv({}, {})", operands[0], operands[1])
            }
            Expr::Trunc(cut, inner) => format!("trunc({cut}, {})", inner.canonical()),
            Expr::Rough(z_id, inner) => format!("rough({z_id}, {})", inner.canonical()),
            Expr::Smooth(y_id, inner) => format!("smooth({y_id}, {})", inner.canonical()),
            Expr::Reflect(n, inner) => format!("reflect({n}, {})", inner.canonical()),
            Expr::Sub(left, right) => format!("sub({}, {})", left.canonical(), right.canonical()),
            Expr::WeightedShift(shift, inner) => {
                format!("weighted_shift({shift}, {})", inner.canonical())
            }
        }
    }

    pub fn mask(&self) -> [i64; MASK_CELLS] {
        match self {
            Expr::Base(base) => base.mask(),
            Expr::Conv(left, right) => {
                let a = left.mask();
                let b = right.mask();
                let mut out = [0i64; MASK_CELLS];
                for (index, slot) in out.iter_mut().enumerate() {
                    let mut total = 0i64;
                    for (i, value) in a.iter().enumerate() {
                        let j = (index + MASK_CELLS - i % MASK_CELLS) % MASK_CELLS;
                        total = total.saturating_add(value.saturating_mul(b[j]));
                    }
                    *slot = total;
                }
                out
            }
            Expr::Trunc(cut, inner) => {
                let a = inner.mask();
                let mut out = [0i64; MASK_CELLS];
                let keep = (*cut as usize).min(MASK_CELLS);
                for (index, slot) in out.iter_mut().enumerate() {
                    if index < keep {
                        *slot = a[index];
                    }
                }
                out
            }
            Expr::Rough(z_id, inner) => {
                let a = inner.mask();
                let mut out = [0i64; MASK_CELLS];
                for (index, slot) in out.iter_mut().enumerate() {
                    if (index as u64 + u64::from(*z_id)).is_multiple_of(2) {
                        *slot = a[index];
                    }
                }
                out
            }
            Expr::Smooth(y_id, inner) => {
                let a = inner.mask();
                let mut out = [0i64; MASK_CELLS];
                for (index, slot) in out.iter_mut().enumerate() {
                    if !(index as u64 + u64::from(*y_id)).is_multiple_of(2) {
                        *slot = a[index];
                    }
                }
                out
            }
            Expr::Reflect(n, inner) => {
                let a = inner.mask();
                let mut out = [0i64; MASK_CELLS];
                for (index, slot) in out.iter_mut().enumerate() {
                    let source = ((u64::from(*n) + MASK_CELLS as u64
                        - (index as u64 % MASK_CELLS as u64))
                        % MASK_CELLS as u64) as usize;
                    *slot = a[source];
                }
                out
            }
            Expr::Sub(left, right) => {
                let a = left.mask();
                let b = right.mask();
                let mut out = [0i64; MASK_CELLS];
                for (index, slot) in out.iter_mut().enumerate() {
                    *slot = a[index].saturating_sub(b[index]);
                }
                out
            }
            Expr::WeightedShift(shift, inner) => {
                let a = inner.mask();
                let mut out = [0i64; MASK_CELLS];
                let offset = shift.rem_euclid(MASK_CELLS as i32) as usize;
                for (index, slot) in out.iter_mut().enumerate() {
                    let target = (index + offset) % MASK_CELLS;
                    *slot = a[target];
                }
                out
            }
        }
    }
}

pub fn family_id_for_expr(expr: &Expr) -> String {
    let digest = sha256_hex(expr.canonical().as_bytes());
    format!("parity725-op-{}", &digest[..16])
}

fn dot(left: &[i64; MASK_CELLS], right: &[i64; MASK_CELLS]) -> i64 {
    let mut total: i128 = 0;
    for (a, b) in left.iter().zip(right) {
        total += i128::from(*a) * i128::from(*b);
    }
    if total > i128::from(i64::MAX) {
        i64::MAX
    } else if total < i128::from(i64::MIN) {
        i64::MIN
    } else {
        total as i64
    }
}

#[derive(Clone, Debug)]
pub struct OperatorCandidate {
    pub expression: Expr,
    pub canonical_expr: String,
    pub mask: [i64; MASK_CELLS],
    pub dot_with_separator: i64,
    pub family_id: String,
}

impl OperatorCandidate {
    pub fn to_json(&self) -> Json {
        Json::object(vec![
            ("canonical_expr", Json::String(self.canonical_expr.clone())),
            ("family_id", Json::String(self.family_id.clone())),
            (
                "mask",
                Json::Array(self.mask.iter().map(|value| Json::Int(*value)).collect()),
            ),
            ("dot_with_separator", Json::Int(self.dot_with_separator)),
        ])
    }
}

#[derive(Clone, Debug)]
pub struct ExpansionReport {
    pub candidates: Vec<OperatorCandidate>,
    pub new_families: Vec<String>,
    pub duplicate_families: Vec<String>,
    pub separator_y: Vec<i64>,
    pub budget: usize,
    pub explored_expressions: usize,
    pub pruned_expressions: usize,
    pub budget_exhausted: bool,
    pub exhausted: bool,
    pub stop_reason: Option<String>,
    pub lean_scaffold: String,
}

impl ExpansionReport {
    pub fn to_json(&self) -> Json {
        Json::object(vec![
            (
                "candidates",
                Json::Array(
                    self.candidates
                        .iter()
                        .map(OperatorCandidate::to_json)
                        .collect(),
                ),
            ),
            (
                "new_families",
                Json::Array(
                    self.new_families
                        .iter()
                        .map(|value| Json::String(value.clone()))
                        .collect(),
                ),
            ),
            (
                "duplicate_families",
                Json::Array(
                    self.duplicate_families
                        .iter()
                        .map(|value| Json::String(value.clone()))
                        .collect(),
                ),
            ),
            (
                "separator_y",
                Json::Array(
                    self.separator_y
                        .iter()
                        .map(|value| Json::Int(*value))
                        .collect(),
                ),
            ),
            ("budget", Json::Int(self.budget as i64)),
            (
                "explored_expressions",
                Json::Int(self.explored_expressions as i64),
            ),
            (
                "pruned_expressions",
                Json::Int(self.pruned_expressions as i64),
            ),
            ("budget_exhausted", Json::Bool(self.budget_exhausted)),
            ("exhausted", Json::Bool(self.exhausted)),
            (
                "stop_reason",
                self.stop_reason
                    .as_ref()
                    .map(|value| Json::String(value.clone()))
                    .unwrap_or(Json::Null),
            ),
            ("lean_scaffold", Json::String(self.lean_scaffold.clone())),
        ])
    }
}

fn base_expressions() -> Vec<Expr> {
    let bases = [
        BaseOp::Mu,
        BaseOp::Lambda,
        BaseOp::One,
        BaseOp::Log,
        BaseOp::Liouville,
        BaseOp::DivisorK(2),
        BaseOp::DivisorK(3),
        BaseOp::DirichletChar(3),
        BaseOp::DirichletChar(4),
        BaseOp::DirichletChar(5),
        BaseOp::DirichletChar(8),
    ];
    let mut expressions: Vec<Expr> = bases.iter().map(|base| Expr::Base(*base)).collect();
    for base in bases {
        for cut in [0u32, 2, 4, 9] {
            expressions.push(Expr::Trunc(cut, Box::new(Expr::Base(base))));
        }
        for z_id in [10u32, 12] {
            expressions.push(Expr::Rough(z_id, Box::new(Expr::Base(base))));
        }
        for y_id in [8u32, 10] {
            expressions.push(Expr::Smooth(y_id, Box::new(Expr::Base(base))));
        }
        for n in [1u32, 2, 3] {
            expressions.push(Expr::Reflect(n, Box::new(Expr::Base(base))));
        }
        for shift in [-2i32, 0, 2] {
            expressions.push(Expr::WeightedShift(shift, Box::new(Expr::Base(base))));
        }
    }
    expressions.push(Expr::Sub(
        Box::new(Expr::Base(BaseOp::Mu)),
        Box::new(Expr::Base(BaseOp::One)),
    ));
    expressions.push(Expr::Sub(
        Box::new(Expr::Base(BaseOp::Lambda)),
        Box::new(Expr::Base(BaseOp::One)),
    ));
    expressions.push(Expr::Conv(
        Box::new(Expr::Base(BaseOp::Mu)),
        Box::new(Expr::Base(BaseOp::Log)),
    ));
    expressions.push(Expr::Conv(
        Box::new(Expr::Base(BaseOp::Mu)),
        Box::new(Expr::Base(BaseOp::One)),
    ));
    expressions.push(Expr::Conv(
        Box::new(Expr::Base(BaseOp::Lambda)),
        Box::new(Expr::Base(BaseOp::Log)),
    ));
    expressions
}

fn split_top_level_comma(text: &str) -> Option<(&str, &str)> {
    let mut depth = 0i32;
    for (index, character) in text.char_indices() {
        match character {
            '(' => depth += 1,
            ')' => depth -= 1,
            ',' if depth == 0 => return Some((&text[..index], &text[index + 1..])),
            _ => {}
        }
    }
    None
}

fn canonicalize_expression_text(text: &str) -> String {
    let trimmed = text.trim();
    if let Some(inner) = trimmed
        .strip_prefix("conv(")
        .and_then(|rest| rest.strip_suffix(')'))
    {
        if let Some((left, right)) = split_top_level_comma(inner) {
            let mut operands = [
                canonicalize_expression_text(left),
                canonicalize_expression_text(right),
            ];
            operands.sort();
            return format!("conv({}, {})", operands[0], operands[1]);
        }
    }
    trimmed.to_string()
}

fn existing_family_ids(current_dict: &[DictTerm]) -> BTreeSet<String> {
    current_dict
        .iter()
        .map(|term| {
            let digest = sha256_hex(canonicalize_expression_text(&term.expr).as_bytes());
            format!("parity725-op-{}", &digest[..16])
        })
        .collect()
}

fn lean_scaffold(candidates: &[OperatorCandidate]) -> String {
    let mut lines = vec![
        "import Std".to_string(),
        "namespace Parity725Extended".to_string(),
    ];
    for (index, candidate) in candidates.iter().enumerate() {
        lines.push(format!("-- family {}", candidate.family_id));
        lines.push(format!(
            "-- canonical expression: {}",
            candidate.canonical_expr
        ));
        lines.push("-- syntax placeholder only; no analytic theorem is claimed".to_string());
        lines.push(format!(
            "theorem op_{index} {{R : Type}} [Lean.Grind.CommRing R] (x : R) : x * 1 = x := by"
        ));
        lines.push("  grind".to_string());
        lines.push(format!("#print axioms op_{index}"));
    }
    lines.push("end Parity725Extended".to_string());
    lines.push(String::new());
    lines.join("\n")
}

/// Grammar-bounded, separator-filtered expansion.  Only candidates with
/// `⟨y, a_new⟩ ≠ 0` are emitted; duplicates and already-known `family_id`s are
/// discarded, and an expansion with no new families reports
/// `stop_reason = "equivalent_rewrites_only"`.
pub fn expand_dictionary_from_separator(
    current_dict: &[DictTerm],
    separator_y: &[i64],
    budget: usize,
) -> LabResult<ExpansionReport> {
    if separator_y.len() != MASK_CELLS {
        return Err(LabError::Invalid(format!(
            "separator must have {MASK_CELLS} entries"
        )));
    }
    let mut separator = [0i64; MASK_CELLS];
    separator.copy_from_slice(separator_y);
    let existing = existing_family_ids(current_dict);
    let mut seen_families = BTreeSet::new();
    let mut candidates = Vec::new();
    let mut new_families = Vec::new();
    let mut duplicate_families = Vec::new();
    let mut explored_expressions = 0usize;
    let mut pruned_expressions = 0usize;
    let mut budget_exhausted = false;
    let expressions = base_expressions();
    let mut index = 0usize;
    while index < expressions.len() {
        if candidates.len() >= budget {
            budget_exhausted = true;
            break;
        }
        let expression = &expressions[index];
        index += 1;
        explored_expressions += 1;
        let mask = expression.mask();
        let dot_value = dot(&separator, &mask);
        if dot_value == 0 {
            pruned_expressions += 1;
            continue;
        }
        let family_id = family_id_for_expr(expression);
        if existing.contains(&family_id) || !seen_families.insert(family_id.clone()) {
            pruned_expressions += 1;
            if !duplicate_families.contains(&family_id) {
                duplicate_families.push(family_id);
            }
            continue;
        }
        new_families.push(family_id.clone());
        candidates.push(OperatorCandidate {
            canonical_expr: expression.canonical(),
            mask,
            dot_with_separator: dot_value,
            family_id,
            expression: expression.clone(),
        });
    }
    let exhausted = !budget_exhausted && index >= expressions.len();
    let stop_reason = if budget == 0 {
        Some("budget_zero".to_string())
    } else if budget_exhausted {
        Some("budget_exhausted".to_string())
    } else if new_families.is_empty() {
        Some("equivalent_rewrites_only".to_string())
    } else if exhausted {
        Some("grammar_exhausted".to_string())
    } else {
        None
    };
    let scaffold = lean_scaffold(&candidates);
    Ok(ExpansionReport {
        candidates,
        new_families,
        duplicate_families,
        separator_y: separator.to_vec(),
        budget,
        explored_expressions,
        pruned_expressions,
        budget_exhausted,
        exhausted,
        stop_reason,
        lean_scaffold: scaffold,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::symbolic_dict::{
        build_dictionary, separator_vector, target_vector, verify_separator,
    };

    #[test]
    fn separator_driven_expansion_keeps_only_nonzero_candidates() {
        let terms = build_dictionary();
        let y = separator_vector();
        verify_separator(&terms, &target_vector(), &y).unwrap();
        let report = expand_dictionary_from_separator(&terms, &y, 24).unwrap();
        assert!(!report.candidates.is_empty());
        assert!(report.candidates.len() <= 24);
        for candidate in &report.candidates {
            assert_ne!(candidate.dot_with_separator, 0);
            assert!(candidate.family_id.starts_with("parity725-op-"));
        }
        let unique: BTreeSet<&str> = report.new_families.iter().map(String::as_str).collect();
        assert_eq!(unique.len(), report.new_families.len());
        assert!(report.lean_scaffold.contains("#print axioms op_0"));
        assert!(report
            .lean_scaffold
            .contains("syntax placeholder only; no analytic theorem is claimed"));
        assert!(report
            .lean_scaffold
            .contains(&report.candidates[0].canonical_expr));
        let json = report.to_json();
        assert_eq!(
            json.get("stop_reason").and_then(Json::as_str),
            Some("budget_exhausted")
        );
    }

    #[test]
    fn repeated_expansion_reaches_equivalent_rewrites_only_stop() {
        let terms = build_dictionary();
        let y = separator_vector();
        let first = expand_dictionary_from_separator(&terms, &y, usize::MAX / 2).unwrap();
        assert!(!first.new_families.is_empty());
        assert_eq!(first.stop_reason.as_deref(), Some("grammar_exhausted"));
        assert!(first.exhausted);
        assert!(!first.budget_exhausted);

        let mut extended = terms.clone();
        for candidate in &first.candidates {
            extended.push(DictTerm {
                expr: candidate.canonical_expr.clone(),
                kind: crate::symbolic_dict::TermKind::Short,
                mask: [0i8; 9],
            });
        }
        let second = expand_dictionary_from_separator(&extended, &y, usize::MAX / 2).unwrap();
        assert!(second.new_families.is_empty());
        assert!(second.candidates.is_empty());
        assert_eq!(
            second.stop_reason.as_deref(),
            Some("equivalent_rewrites_only")
        );
    }

    #[test]
    fn grammar_masks_and_canonical_forms_are_deterministic() {
        for base in [
            BaseOp::Mu,
            BaseOp::Lambda,
            BaseOp::One,
            BaseOp::Log,
            BaseOp::Liouville,
            BaseOp::DivisorK(2),
            BaseOp::DirichletChar(3),
        ] {
            assert_eq!(base.mask(), base.mask());
            assert!(!base.canonical().is_empty());
        }
        let expr = Expr::Conv(
            Box::new(Expr::Base(BaseOp::Log)),
            Box::new(Expr::Base(BaseOp::Mu)),
        );
        let swapped = Expr::Conv(
            Box::new(Expr::Base(BaseOp::Mu)),
            Box::new(Expr::Base(BaseOp::Log)),
        );
        assert_eq!(expr.canonical(), swapped.canonical());
        assert_eq!(family_id_for_expr(&expr), family_id_for_expr(&swapped));
        assert_eq!(expr.mask(), swapped.mask());
    }

    #[test]
    fn budget_zero_exact_cap_exhaustion_and_overflow_are_explicit() {
        let terms = build_dictionary();
        let y = separator_vector();
        let all = expand_dictionary_from_separator(&terms, &y, usize::MAX / 2).unwrap();
        let accepted = all.candidates.len();
        assert!(accepted > 0);
        assert_eq!(all.explored_expressions, accepted + all.pruned_expressions);
        assert!(all.pruned_expressions > 0);

        let zero = expand_dictionary_from_separator(&terms, &y, 0).unwrap();
        assert!(zero.candidates.is_empty());
        assert_eq!(zero.explored_expressions, 0);
        assert_eq!(zero.pruned_expressions, 0);
        assert!(zero.budget_exhausted);
        assert!(!zero.exhausted);
        assert_eq!(zero.stop_reason.as_deref(), Some("budget_zero"));

        let exact = expand_dictionary_from_separator(&terms, &y, accepted).unwrap();
        assert_eq!(exact.candidates.len(), accepted);
        assert!(exact.budget_exhausted);
        assert!(!exact.exhausted);
        assert_eq!(exact.stop_reason.as_deref(), Some("budget_exhausted"));

        let cap = expand_dictionary_from_separator(&terms, &y, accepted - 1).unwrap();
        assert_eq!(cap.candidates.len(), accepted - 1);
        assert!(cap.budget_exhausted);
        assert!(!cap.exhausted);
        assert_eq!(cap.stop_reason.as_deref(), Some("budget_exhausted"));

        let over = expand_dictionary_from_separator(&terms, &y, accepted + 1000).unwrap();
        assert!(over.exhausted);
        assert!(!over.budget_exhausted);
        assert_eq!(over.candidates.len(), accepted);
        assert_eq!(over.stop_reason.as_deref(), Some("grammar_exhausted"));

        // High parameters must not overflow the mask arithmetic.
        let expand = Expr::Conv(
            Box::new(Expr::Base(BaseOp::DivisorK(u8::MAX))),
            Box::new(Expr::Base(BaseOp::DirichletChar(u32::MAX))),
        );
        let _ = expand.mask();
        let rough = Expr::Rough(
            u32::MAX,
            Box::new(Expr::WeightedShift(
                i32::MIN,
                Box::new(Expr::Base(BaseOp::Log)),
            )),
        );
        let _ = rough.mask();
        let smooth = Expr::Smooth(
            u32::MAX,
            Box::new(Expr::Reflect(u32::MAX, Box::new(Expr::Base(BaseOp::One)))),
        );
        let _ = smooth.mask();
    }

    #[test]
    fn existing_family_ids_use_canonical_conv_order() {
        let terms = build_dictionary();
        let y = separator_vector();
        let all = expand_dictionary_from_separator(&terms, &y, usize::MAX / 2).unwrap();
        let conv_mu_log = all
            .candidates
            .iter()
            .find(|candidate| candidate.canonical_expr == "conv(log, mu)")
            .expect("conv(log, mu) candidate");
        let mut extended = terms.clone();
        extended.push(DictTerm {
            expr: "conv(mu, log)".to_string(),
            kind: crate::symbolic_dict::TermKind::Short,
            mask: [0i8; 9],
        });
        for candidate in &all.candidates {
            if candidate.family_id == conv_mu_log.family_id {
                continue;
            }
            extended.push(DictTerm {
                expr: candidate.canonical_expr.clone(),
                kind: crate::symbolic_dict::TermKind::Short,
                mask: [0i8; 9],
            });
        }
        let report = expand_dictionary_from_separator(&extended, &y, usize::MAX / 2).unwrap();
        assert!(report.candidates.is_empty());
        assert!(report.new_families.is_empty());
        assert!(report.duplicate_families.contains(&conv_mu_log.family_id));
        assert_eq!(
            report.stop_reason.as_deref(),
            Some("equivalent_rewrites_only")
        );
    }
}
