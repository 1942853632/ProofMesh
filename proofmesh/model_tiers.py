"""ProofMesh's versioned math-capability rubric and Host routing overrides."""

import fnmatch
import json
import re
from pathlib import Path

NODE_DIFFICULTIES = ("hard", "normal", "chore")
MODEL_TIERS = ("S", "A", "B", "C")
ALL_TIERS = (*MODEL_TIERS, "U")
TIER_RANKS = {"S": 4, "A": 3, "B": 2, "C": 1, "U": 0}
DIFFICULTY_TARGET_RANK = {"hard": 4, "normal": 2, "chore": 1}
SOURCES = ("MathArena (ETH Zurich)", "FrontierMath (Epoch AI)", "Goldbach.tech Lean 4")
LABELS = dict(zip(ALL_TIERS, ("frontier", "strong", "standard", "workhorse", "unknown")))
RUBRIC = {
    "S": "Frontier research, olympiad mathematics and formal-proof leaders",
    "A": "Strong theorem-proving workhorses",
    "B": "Standard provers for intermediate lemmas",
    "C": "Routine chores, mechanical expansions, decide, omega and cleanup",
    "U": "Unknown or unclassified model",
}

_GROUPS = {
    "S": """gpt-6.2-astra gpt-6-astra-pro gpt-6.1-astra gpt-6.2-sol gpt-6.1-sol gpt-6
            gemini-4-neon claude-fable-5-2 claude-mythos-5-2""",
    "A": """gemini-4-carbon gemini-4 claude-opus-5-5 claude-opus-4-6 claude-opus-4-5 claude-opus-4-1
            gpt-6.2 gpt-6.1-terra gpt-5.6-sol gpt-5.4 gpt-5.2-pro o3 o3-pro gemini-3.1-pro
            gemini-3.1-pro-preview gemini-3-pro gemini-2.5-pro kimi-k3.1-pro""",
    "B": """minimax-m78 gemini-4-hydrogen claude-sonnet-5 claude-sonnet-4-6 claude-sonnet-4-5 o4-mini
            deepseek-v4-pro deepseek-r1 deepseek-reasoner qwen3-max glm-5 grok-4""",
    "C": """deepseek-flash deepseek-v4.1-flash deepseek-v3 deepseek-chat minimax-m3.1-flash gemini-2.5-flash
            gemini-2.0-flash claude-haiku-4-5 claude-haiku-3-5 gpt-5-mini gpt-4o-mini doubao-agent
            hy4-flash-free clawsgo-1.5-silicon""",
}
_CATALOG = {name: tier for tier, names in _GROUPS.items() for name in names.split()}
_ALIASES = {"gemini-neon": "gemini-4-neon", "big-fat-fish-v4.1-flash": "deepseek-v4.1-flash",
            "k3.1-pro": "kimi-k3.1-pro"}
_RULES = (
    ("S", re.compile(r"^(?:gpt-6.*(?:astra|sol)|gemini-4-neon|claude-(?:fable|mythos)-5)")),
    ("A", re.compile(r"^(?:claude-opus|gemini-4-carbon|gemini-3.*pro|gpt-5\.[2-9]|kimi-k3.*pro)")),
    ("B", re.compile(r"^(?:claude-sonnet|deepseek-(?:r1|reasoner|v4-pro)|minimax-m78|gemini-4-hydrogen|o4-mini)")),
    ("C", re.compile(r"(?:^|-)(?:flash|mini|haiku)(?:-|$)|^(?:deepseek-(?:chat|v3)|doubao)")),
)


def canonical_model_name(value):
    if not isinstance(value, str):
        raise ValueError("expected a model name")
    name = re.sub(r"[\s_]+", "-", value.strip().lower())
    name = re.sub(r"^(?:(?:openai|codex|anthropic|google|deepseek|moonshot|minimax)/)+", "", name)
    # Preserve catalog names such as qwen3-max when removing effort suffixes.
    while name not in _CATALOG and name.endswith(("-low", "-medium", "-high", "-xhigh", "-max")):
        name = name.rsplit("-", 1)[0]
    return _ALIASES.get(name, name)


def validate_tier_overrides(overrides):
    if not isinstance(overrides, dict):
        raise ValueError("model tier overrides must be a JSON object")
    result = {}
    for key, tier in overrides.items():
        pattern = canonical_model_name(key)
        if (not re.fullmatch(r"[a-z0-9*?][a-z0-9.*?+:/-]{0,95}", pattern)
                or tier not in MODEL_TIERS or pattern in result):
            raise ValueError("invalid or duplicate model tier override")
        result[pattern] = tier
    return result


def load_tier_overrides(path):
    if path is None:
        return {}

    def unique_object(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("duplicate model tier override")
        return data

    return validate_tier_overrides(json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_object))


def classify_model(model_id, overrides=None):
    name = canonical_model_name(model_id)
    tier = (overrides or {}).get(name)
    matched_by = "override"
    if tier is None and overrides:
        tier = next((value for pattern, value in overrides.items() if fnmatch.fnmatchcase(name, pattern)), None)
    if tier is None:
        tier = _CATALOG.get(name)
        matched_by = "catalog"
    if tier is None:
        tier = next((value for value, pattern in _RULES if pattern.search(name)), "U")
        matched_by = "unknown" if tier == "U" else "pattern"
    return dict(model_id=model_id, canonical_model=name, tier=tier, rank=TIER_RANKS[tier],
                label=LABELS[tier], matched_by=matched_by, benchmark_sources=list(SOURCES))


def tier_catalog_payload(overrides=None):
    tiers = {tier: dict(rank=TIER_RANKS[tier], label=LABELS[tier], description=RUBRIC[tier], models=[])
             for tier in ALL_TIERS}
    exact_overrides = [name for name in overrides or {} if "*" not in name and "?" not in name]
    for name in dict.fromkeys([*_CATALOG, *exact_overrides]):
        tier = classify_model(name, overrides)["tier"]
        tiers[tier]["models"].append(name)
    return dict(sources=list(SOURCES), tiers=tiers, difficulty_target_rank=dict(DIFFICULTY_TARGET_RANK))


def tier_distance(caller_tier, difficulty="normal", preferred_tier=None):
    target = TIER_RANKS[preferred_tier] if preferred_tier else DIFFICULTY_TARGET_RANK[difficulty]
    if caller_tier == "U":
        return 2 if difficulty == "hard" or preferred_tier in ("S", "A") else 0
    return abs(TIER_RANKS[caller_tier] - target)
