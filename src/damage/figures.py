"""Figures of a damage run: per town, the Sentinel-2 image after the flood with every building coloured
by how our flag compares with the reference.

    PYTHONPATH=src .venv/bin/python -m damage.figures --root data/damage/poland --signal combined
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import rasterio  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

from .__main__ import load_protocol, scene_paths  # noqa: E402

COLOURS = {"found": "#1b9e77", "missed": "#d95f02", "false alarm": "#7570b3", "not affected": "#bdbdbd"}


def outcome(units: gpd.GeoDataFrame, signal: str) -> np.ndarray:
    t, p = units["affected"].to_numpy(bool), units[signal].to_numpy(bool)
    out = np.full(len(units), "not affected", object)
    out[t & p], out[t & ~p], out[~t & p] = "found", "missed", "false alarm"
    return out


def rgb(path: Path):
    with rasterio.open(path) as ds:
        a = ds.read([3, 2, 1]).astype(np.float32) / 10000.0
        b = ds.bounds
    img = np.clip(np.transpose(a, (1, 2, 0)) / 0.25, 0, 1) ** 0.8
    return img, (b.left, b.right, b.bottom, b.top)


def town_figure(root: Path, aoi: int, units: gpd.GeoDataFrame, area: dict, signal: str, proto: dict, out: Path,
                zoom: bool = False, dpi: int = 150) -> Path:
    u = units[units["aoi"] == aoi].copy()
    u["outcome"] = outcome(u, signal)
    img, extent = rgb(scene_paths(root, aoi, proto)["s2_post"])
    fig, ax = plt.subplots(figsize=(8, 8.4), dpi=dpi)
    ax.imshow(img, extent=extent)
    for name in ("not affected", "false alarm", "missed", "found"):
        part = u[u["outcome"] == name]
        if len(part):
            part.plot(ax=ax, color=COLOURS[name], edgecolor=COLOURS[name], linewidth=0.3)
    # Frame the part of the town where the reference or our flag found something.
    focus = u[u["outcome"] != "not affected"]
    x0, y0, x1, y1 = (focus if len(focus) else u).total_bounds
    pad = 300
    if zoom and u["affected"].any():
        # The central 80 % of the affected buildings, where most of the damage is.
        c = u[u["affected"]].representative_point()
        x0, x1 = np.quantile(c.x, [0.1, 0.9])
        y0, y1 = np.quantile(c.y, [0.1, 0.9])
        pad = 250
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    half = max(x1 - x0, y1 - y0) / 2                     # square frame around the centre
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    ax.set_xlim(cx - half, cx + half)
    ax.set_ylim(cy - half, cy + half)
    ax.set_axis_off()
    s = area["signals"][signal]["building"]
    ax.set_title(f"{area['name']}: {s['reference_affected']} affected buildings in the Copernicus EMS grading\n"
                 f"found {s['hits']} (POD {s['POD']:.2f}), false alarms {s['false_alarms']} (FAR {s['FAR']:.2f})",
                 fontsize=10, loc="left")
    ax.legend(handles=[Patch(color=c, label=k) for k, c in COLOURS.items()], loc="lower right", fontsize=8)
    fig.text(0.01, 0.01, f"Signal: {signal}, protocol version {proto.get('version', 1)}. Sentinel-2 L2A 21.09.2024. "
             "Contains modified Copernicus Sentinel data 2024.\nReference: Copernicus Emergency Management Service "
             "(© 2024 European Union), EMSR756. Buildings: © OpenStreetMap contributors, ODbL.", fontsize=6)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"aoi{aoi}_{signal}{'_zoom' if zoom else ''}.png"
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="damage.figures")
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--protocol", type=Path, default=Path("configs/damage_protocol.yaml"))
    ap.add_argument("--signal", default="combined")
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--aoi", type=int, nargs="*", help="only these areas")
    ap.add_argument("--out", type=Path, help="folder for the figures (default: the results folder)")
    args = ap.parse_args(argv)
    proto = load_protocol(args.protocol)
    res = args.root / "results" / f"v{proto.get('version', 1)}"
    summary = json.loads((res / "summary.json").read_text())
    units = gpd.read_file(res / "buildings.gpkg")
    for area in summary["areas"]:
        if args.aoi and area["aoi"] not in args.aoi:
            continue
        for zoom in (False, True):
            print(town_figure(args.root, area["aoi"], units, area, args.signal, proto, args.out or res / "figures",
                              zoom, args.dpi))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
