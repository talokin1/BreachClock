"""The page scripts have to parse. A typo there is invisible to every other test."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("esprima")

ROOT = Path(__file__).resolve().parents[2]


def checker():
    spec = importlib.util.spec_from_file_location("check_js", ROOT / "scripts/check_js.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_map_engine_parses():
    module = checker()
    assert module.check("routes.js", (ROOT / "site/js/routes.js").read_text()) is None


def test_the_pages_parse():
    module = checker()
    for page in (ROOT / "site/live.html", ROOT / "web/console/routes_preview.html"):
        text = page.read_text()
        for block in module.INLINE.finditer(text):
            assert module.check(page.name, block.group(1)) is None


def test_the_checker_catches_a_name_declared_twice():
    """The exact mistake that once took the whole map down."""
    module = checker()
    broken = "function f() { const n = 1; const n = 2; return n; }"

    assert module.check("broken.js", broken) is not None
    assert module.check("fine.js", "function f() { const n = 1; return n; }") is None


def test_the_checker_is_not_upset_by_newer_operators():
    module = checker()
    assert module.check("modern.js", "const a = b?.c ?? d;") is None
