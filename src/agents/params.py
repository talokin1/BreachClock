"""Pipeline parameters from configs/params.yaml (section `pipeline`).

A parameter that is missing or null is "not set". There are no defaults in code.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml


class ParameterNotSet(RuntimeError):
    """A required parameter has no value in configs/params.yaml."""


def load_params(path: Path) -> dict[str, Any]:
    """Return the `pipeline` section of the parameter file."""
    data = yaml.safe_load(Path(path).read_text()) or {}
    return data.get("pipeline") or {}


def get(params: dict[str, Any], dotted: str) -> Any:
    """Value at a dotted path such as "qa.volume_balance_rel_max", or None when not set."""
    node: Any = params
    for key in dotted.split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def require(params: dict[str, Any], dotted: str) -> Any:
    value = get(params, dotted)
    if value is None:
        raise ParameterNotSet(
            f"pipeline.{dotted} is not set in configs/params.yaml. "
            "It is a human decision, see docs/project/04_status.md."
        )
    return value


def config_hash(params: dict[str, Any]) -> str:
    blob = json.dumps(params, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()[:16]
