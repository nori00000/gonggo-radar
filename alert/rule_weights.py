"""Validated data-only feedback weights read on each new process run."""

import json
from pathlib import Path


RULE_PATH = Path(__file__).resolve().parent / "rules" / "feedback_weights.json"
CATEGORIES = ("keywords", "domains", "sources")


def validate_weights(data):
    if not isinstance(data, dict) or set(data) != {"version", *CATEGORIES} or data["version"] != 1:
        raise ValueError("feedback weight schema mismatch")
    for category in CATEGORIES:
        values = data[category]
        if not isinstance(values, dict):
            raise ValueError(f"{category} must be a mapping")
        for name, value in values.items():
            if not isinstance(name, str) or not name or not isinstance(value, (int, float)) or isinstance(value, bool) or not 0.5 <= value <= 1.5:
                raise ValueError(f"invalid {category} weight")
    return data


def load_weights(path=RULE_PATH):
    return validate_weights(json.loads(Path(path).read_text(encoding="utf-8")))
