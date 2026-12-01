import math
import unicodedata

from .models import ScoredRequirement


WEIGHTS = {"required": 2.0, "preferred": 1.0}
MATCH_VALUES = {"full": 1.0, "partial": 0.5, "missing": 0.0}


def requirement_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def calculate_alignment(requirements: list[ScoredRequirement]) -> float:
    if not requirements:
        raise ValueError("At least one requirement is needed.")
    seen: set[str] = set()
    total = 0.0
    matched = 0.0
    for requirement in requirements:
        key = requirement_key(requirement.normalized_skill)
        if not key or key in seen:
            raise ValueError("Requirements must have unique normalized names.")
        seen.add(key)
        weight = requirement.weight
        if not math.isfinite(weight) or weight <= 0:
            raise ValueError("Requirement weights must be finite and positive.")
        if requirement.importance not in WEIGHTS or weight != WEIGHTS[requirement.importance]:
            raise ValueError("Requirement weight does not match the importance policy.")
        if requirement.classification not in MATCH_VALUES:
            raise ValueError("Invalid classification.")
        total += weight
        matched += weight * MATCH_VALUES[requirement.classification]
    if not math.isfinite(total) or total <= 0:
        raise ValueError("Total weight must be finite and positive.")
    return round(matched / total * 100, 2)
