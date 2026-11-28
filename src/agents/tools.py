"""Module tools the pipeline calls, and the call log.

The pipeline itself never writes rasters or deadline tables. Every such file is written inside a
module tool, and the call log records which tool wrote which file (with its hash). The pipeline's
own actions are limited to writing JSON records and moving finished files into place.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from .dams import Dam


class ToolUnavailable(RuntimeError):
    """The module behind a tool is not built yet."""


class ModuleTools(Protocol):
    """What the pipeline needs from the other modules. Every tool writes its outputs under `stage`
    using the same layout as the data root (stage/data/runs/..., stage/data/plans/...), and reads
    shared inputs such as the domain from `data_root`."""

    def scenarios(self, dam: Dam, observation: dict | None, data_root: Path, stage: Path) -> list[str]:
        """src/scenarios: write scenario files for the dam, return their ids."""

    def hydro(self, dam: Dam, scenario_id: str, data_root: Path, stage: Path) -> None:
        """src/hydro: run one scenario into stage/data/runs/{dam_id}/{scenario_id}/."""

    def routing(self, dam: Dam, scenario_ids: list[str], data_root: Path, stage: Path) -> None:
        """src/routing: write edges, nodes, zones into stage/data/plans/{dam_id}/."""

    def geodata(self, gdw_id: int, configs_dir: Path, data_root: Path) -> str:
        """src/geo: create configs/dams/{dam_id}.yaml and data/domains/{dam_id}/, return dam_id."""


class UnbuiltModules:
    """Placeholder until the real modules exist. Each call says which module is missing."""

    def scenarios(self, *a, **k):
        raise ToolUnavailable("src/scenarios is not built yet")

    def hydro(self, *a, **k):
        raise ToolUnavailable("src/hydro is not built yet")

    def routing(self, *a, **k):
        raise ToolUnavailable("src/routing is not built yet")

    def geodata(self, *a, **k):
        raise ToolUnavailable("src/geo is not built yet")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _snapshot(roots: list[Path]) -> dict[str, tuple[int, int]]:
    snap = {}
    for root in roots:
        if not Path(root).exists():
            continue
        for dirpath, _, files in os.walk(root):
            for name in files:
                p = os.path.join(dirpath, name)
                st = os.stat(p)
                snap[p] = (st.st_mtime_ns, st.st_size)
    return snap


class CallLog:
    """Append-only JSONL log of one pipeline run."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.entries: list[dict] = []

    def _append(self, entry: dict) -> None:
        entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
        self.entries.append(entry)
        with open(self.path, "a") as f:
            f.write(json.dumps(entry, default=str) + "\n")

    def tool(self, name: str, module: str, fn: Callable, *args, roots: list[Path] = (), **kw) -> Any:
        before = _snapshot(list(roots))
        t0 = time.perf_counter()
        entry: dict = {"actor": "tool", "tool": name, "module": module}
        try:
            result = fn(*args, **kw)
            entry["ok"] = True
            return result
        except Exception as e:
            entry["ok"] = False
            entry["error"] = f"{type(e).__name__}: {e}"
            if not isinstance(e, ToolUnavailable):
                entry["traceback"] = traceback.format_exc()[-2000:]
            raise
        finally:
            entry["runtime_s"] = round(time.perf_counter() - t0, 4)
            after = _snapshot(list(roots))
            entry["files_written"] = [{"path": p, "sha256": sha256(Path(p))}
                                      for p in sorted(after) if before.get(p) != after[p]]
            self._append(entry)

    def write_json(self, path: Path, data: dict) -> None:
        from .package import write_atomic
        write_atomic(path, data)
        self._append({"actor": "pipeline", "action": "write", "path": str(path)})

    def move(self, src: Path, dst: Path) -> None:
        src, dst = Path(src), Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file())
        hashes = {str(p.relative_to(src) if src.is_dir() else p.name): sha256(p) for p in files}
        os.replace(src, dst)
        self._append({"actor": "pipeline", "action": "move", "src": str(src), "dst": str(dst), "sha256": hashes})

    def tool_runtime(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for e in self.entries:
            if e["actor"] == "tool":
                out[e["tool"]] = round(out.get(e["tool"], 0.0) + e["runtime_s"], 4)
        return out
