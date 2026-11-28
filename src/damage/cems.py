"""Copernicus EMS Rapid Mapping grading products as the reference.

A grading product (GRA) holds a point for every building that photo-interpretation of a very high
resolution image found affected (builtUpP, field damage_gra), and the area that was mapped
(areaOfInterestA). Buildings inside that area without a point were looked at and found unaffected.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd

ACTIVATION_URL = "https://rapidmapping.emergency.copernicus.eu/backend/dashboard-api/public-activations/?code={code}"


@dataclass
class Reference:
    aoi: int
    name: str
    product: str              # e.g. EMSR756_AOI19_GRA_MONIT01_v1
    image: str                # sensor and acquisition time of the graded image
    area: gpd.GeoDataFrame    # mapped area polygon(s)
    points: gpd.GeoDataFrame  # affected buildings with column grade


def product_dirs(root: Path) -> dict[int, list[Path]]:
    out: dict[int, list[Path]] = {}
    for d in sorted(Path(root).glob("EMSR*_AOI*_GRA_*")):
        m = re.search(r"_AOI(\d+)_GRA_(PRODUCT|MONIT\d+)_v\d+$", d.name)
        if m and d.is_dir():
            out.setdefault(int(m.group(1)), []).append(d)
    return out


def pick_product(dirs: list[Path], prefer_monitoring: bool) -> Path:
    """The latest monitoring product if asked and present, otherwise the first grading."""
    def rank(d: Path) -> int:
        m = re.search(r"_MONIT(\d+)_", d.name)
        return int(m.group(1)) if m else 0
    dirs = sorted(dirs, key=rank)
    return dirs[-1] if prefer_monitoring else dirs[0]


def _layer(d: Path, name: str) -> Path:
    hits = sorted(d.rglob(f"*_{name}_v*.shp"))
    if not hits:
        raise FileNotFoundError(f"no {name} layer in {d}")
    return hits[0]


def load_reference(root: Path, aoi: int, activation: dict, prefer_monitoring: bool = True) -> Reference:
    dirs = product_dirs(root).get(aoi)
    if not dirs:
        raise FileNotFoundError(f"no grading product for AOI {aoi} under {root}")
    d = pick_product(dirs, prefer_monitoring)
    area = gpd.read_file(_layer(d, "areaOfInterestA")).to_crs(4326)
    pts = gpd.read_file(_layer(d, "builtUpP")).to_crs(4326)
    pts = pts.rename(columns={"damage_gra": "grade"})[["grade", "obj_type", "geometry"]]
    name, image = str(aoi), ""
    for a in activation.get("aois", []):
        if a.get("number") == aoi:
            name = a.get("name", name)
            for p in a.get("products", []):
                if p.get("downloadPath", "").endswith(d.name + ".zip"):
                    im = (p.get("images") or [{}])[0]
                    image = f"{im.get('sensorName', '')} {im.get('acquisitionTime', '')}".strip()
    return Reference(aoi=aoi, name=name, product=d.name, image=image, area=area, points=pts)


def read_activation(path: Path) -> dict:
    data = json.loads(Path(path).read_text())
    return data["results"][0] if "results" in data else data
