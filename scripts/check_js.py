"""Parse the page scripts, so a typo cannot reach the browser unnoticed.

A missing brace or a name declared twice kills the whole file at parse time: the map then
shows nothing at all, with the panel still saying "loading the plan". That is a slow way to
find out, so the scripts are parsed here instead.

The parser is esprima, which stops at ES2017. The two newer things these pages use, `?.` and
`??`, are rewritten before parsing: that keeps the check honest about structure, which is
what breaks a file, and silent about those two operators, which do not.

    PYTHONPATH=src python scripts/check_js.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = [ROOT / "site/js/routes.js"]
PAGES = [ROOT / "site/live.html", ROOT / "web/console/routes_preview.html"]
INLINE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S)


def parseable(source: str) -> str:
    """Rewrite what the parser is too old to read, without changing the structure."""
    return source.replace("?.", ".").replace("??", "||")


def _walk_block(body: list, problems: list) -> None:
    """Names a block declares with let or const. Twice in one block is a parse error in a
    browser, and esprima does not raise on it, so it is checked here."""
    seen: dict[str, int] = {}
    for statement in body:
        if not isinstance(statement, dict):
            continue
        if statement.get("type") == "VariableDeclaration" and statement.get("kind") in ("let", "const"):
            for declaration in statement.get("declarations", []):
                target = (declaration or {}).get("id") or {}
                name = target.get("name")
                if name is None:
                    continue
                if name in seen:
                    line = (statement.get("loc") or {}).get("start", {}).get("line")
                    problems.append((name, line))
                seen[name] = 1


def _walk(node, problems: list) -> None:
    if isinstance(node, dict):
        if node.get("type") in ("BlockStatement", "Program"):
            _walk_block(node.get("body") or [], problems)
        for value in node.values():
            _walk(value, problems)
    elif isinstance(node, list):
        for item in node:
            _walk(item, problems)


def check(name: str, source: str, offset: int = 0) -> str | None:
    import esprima

    try:
        tree = esprima.parseScript(parseable(source), options={"loc": True})
    except Exception as error:  # esprima raises its own error type
        message = str(error)
        line = re.search(r"Line (\d+)", message)
        where = f"{name}:{int(line.group(1)) + offset}" if line else name
        return f"{where}: {message}"

    problems: list = []
    _walk(tree.toDict(), problems)
    if problems:
        declared, line = problems[0]
        where = f"{name}:{line + offset}" if line else name
        return f"{where}: {declared!r} is declared twice in the same block"
    return None


def main() -> int:
    problems = []
    for path in SCRIPTS:
        problems.append(check(str(path.relative_to(ROOT)), path.read_text()))
    for path in PAGES:
        text = path.read_text()
        for block in INLINE.finditer(text):
            offset = text[: block.start(1)].count("\n")
            problems.append(check(str(path.relative_to(ROOT)), block.group(1), offset))

    failed = [p for p in problems if p]
    for problem in failed:
        print(problem)
    print("checked", len(SCRIPTS) + len(PAGES), "files:", "ok" if not failed else f"{len(failed)} broken")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
