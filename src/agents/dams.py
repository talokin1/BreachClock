"""Dam description, configs/dams/{dam_id}.yaml.

The pipeline reads only the fields below. The full format belongs to the geodata module; until it is
agreed, these fields are a proposal (see the module report).

    dam_id: salto
    name: Diga del Salto
    country: IT                          # ISO 3166-1 alpha-2
    gdw_id: 1234                         # Global Dam Watch id, optional
    reservoir_bbox: [lon_min, lat_min, lon_max, lat_max]   # WGS84, box around the reservoir
    reservoir_area_km2: 10.0             # from the dam register, for quality control
    reservoir_level_m: 535.0             # normal water level, optional
    reservoir_outline: salto_outline.geojson   # reservoir at full level, GeoJSON in WGS84,
                                               # path relative to configs/dams/
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

# Constraint C-09 and invariant INV-6: no breach scenarios for operating Ukrainian dams.
# Kakhovka exists only as a 2023 hindcast, which the pipeline never refreshes.
REFUSED_COUNTRIES = {"UA"}


class DamNotAllowed(RuntimeError):
    pass


@dataclass(frozen=True)
class Dam:
    dam_id: str
    name: str
    country: str
    reservoir_bbox: tuple[float, float, float, float]
    reservoir_area_km2: float | None = None
    reservoir_level_m: float | None = None
    gdw_id: int | None = None
    reservoir_outline: dict | None = None   # GeoJSON geometry, WGS84


def dam_from_dict(d: dict, base_dir: Path | None = None) -> Dam:
    bbox = tuple(float(v) for v in d["reservoir_bbox"])
    if len(bbox) != 4 or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
        raise ValueError(f"reservoir_bbox must be [lon_min, lat_min, lon_max, lat_max], got {d['reservoir_bbox']}")
    dam = Dam(
        dam_id=str(d["dam_id"]),
        name=str(d.get("name", d["dam_id"])),
        country=str(d["country"]).upper(),
        reservoir_bbox=bbox,  # type: ignore[arg-type]
        reservoir_area_km2=_opt_float(d.get("reservoir_area_km2")),
        reservoir_level_m=_opt_float(d.get("reservoir_level_m")),
        gdw_id=int(d["gdw_id"]) if d.get("gdw_id") is not None else None,
        reservoir_outline=read_outline(d.get("reservoir_outline"), base_dir),
    )
    check_allowed(dam)
    return dam


def load_dam(dam_id: str, configs_dir: Path) -> Dam:
    """Only dams listed in configs/dams/ can be processed (C-09)."""
    path = Path(configs_dir) / "dams" / f"{dam_id}.yaml"
    if not path.exists():
        raise DamNotAllowed(f"{dam_id} is not in the list of allowed dams ({path} does not exist)")
    return dam_from_dict(yaml.safe_load(path.read_text()), base_dir=path.parent)


def check_allowed(dam: Dam) -> None:
    if dam.country in REFUSED_COUNTRIES:
        raise DamNotAllowed(
            f"{dam.dam_id}: the pipeline does not compute scenarios for dams in {dam.country} "
            "(constraint C-09, invariant INV-6)"
        )


def read_outline(value, base_dir: Path | None) -> dict | None:
    """A GeoJSON file name, or the geometry itself. A Feature or FeatureCollection gives its geometry."""
    if value is None:
        return None
    if isinstance(value, str):
        value = json.loads((Path(base_dir or ".") / value).read_text())
    if value.get("type") == "FeatureCollection":
        geoms = [f["geometry"] for f in value["features"]]
        value = geoms[0] if len(geoms) == 1 else {"type": "GeometryCollection", "geometries": geoms}
    elif value.get("type") == "Feature":
        value = value["geometry"]
    if value.get("type") not in ("Polygon", "MultiPolygon", "GeometryCollection"):
        raise ValueError(f"reservoir_outline must be a polygon, got {value.get('type')}")
    return value


def _opt_float(v) -> float | None:
    return None if v is None else float(v)
