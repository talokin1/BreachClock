"""Access to configs/params.yaml. A parameter without a value is an error, not a default."""

from __future__ import annotations

from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "configs" / "params.yaml"


class MissingParameter(KeyError):
    """A parameter that has no decision yet was asked for."""


def load_params(path: Path | str | None = None) -> dict:
    p = Path(path) if path is not None else DEFAULT_PATH
    with open(p, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _walk(params: dict, dotted: str):
    node = params
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise MissingParameter(f"{dotted} is not in configs/params.yaml")
        node = node[part]
    return node


def optional(params: dict, dotted: str):
    """A parameter that may legitimately have no decision yet.

    The key still has to be in the file. A configuration that simply does not mention a
    safety limit is not the same as one that states the limit is undecided, and the first
    must not pass silently.
    """
    return _walk(params, dotted)


def require(params: dict, dotted: str):
    """Fetch `a.b.c` and refuse to continue if it is missing or still undecided."""
    node = _walk(params, dotted)
    if node is None:
        raise MissingParameter(
            f"{dotted} has no value in configs/params.yaml. "
            "It is a human decision (see docs/project/04_status.md), not a default."
        )
    return node
