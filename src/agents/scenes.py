"""Finding Sentinel scenes over a dam in the CDSE STAC catalogue. Search needs no account."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import requests

STAC_SEARCH_URL = "https://stac.dataspace.copernicus.eu/v1/search"
COLLECTIONS = {"s2": "sentinel-2-l2a", "s1": "sentinel-1-grd"}
SCENE_WINDOW = timedelta(minutes=30)  # slices of one satellite pass fall inside this window


@dataclass(frozen=True)
class Scene:
    scene_id: str
    sensor: str              # "s2" or "s1"
    acquired_at: str         # ISO 8601, UTC
    orbit_state: str | None = None  # "ascending" / "descending"
    relative_orbit: int | None = None   # radar track

    @property
    def baseline_key(self) -> str:
        """Scenes are compared only with scenes of the same sensor, and for radar of the same track:
        backscatter depends on the viewing geometry. Over Salto the median reservoir area of two tracks
        of one orbit direction differed by 4-7 % (research/notes/salto_reservoir_survey.md)."""
        if self.sensor == "s1" and self.orbit_state:
            if self.relative_orbit is not None:
                return f"s1-{self.orbit_state}-{self.relative_orbit}"
            return f"s1-{self.orbit_state}"
        return self.sensor


def search_scenes(bbox, sensor: str, start: str, end: str, session: requests.Session | None = None,
                  page_size: int = 100, max_pages: int = 20) -> list[Scene]:
    """All scenes of one sensor over bbox between start and end (ISO dates), oldest first."""
    if sensor not in COLLECTIONS:
        raise ValueError(f"unknown sensor {sensor!r}, expected one of {sorted(COLLECTIONS)}")
    http = session or requests.Session()
    body: dict | None = {
        "collections": [COLLECTIONS[sensor]],
        "bbox": list(bbox),
        "datetime": f"{_as_datetime(start, 'start')}/{_as_datetime(end, 'end')}",
        "limit": page_size,
    }
    scenes: dict[str, Scene] = {}
    for _ in range(max_pages):
        resp = http.post(STAC_SEARCH_URL, json=body, timeout=60)
        resp.raise_for_status()
        page = resp.json()
        for feat in page.get("features", []):
            p = feat.get("properties", {})
            scenes[feat["id"]] = Scene(
                scene_id=feat["id"], sensor=sensor, acquired_at=p["datetime"],
                orbit_state=p.get("sat:orbit_state"),
                relative_orbit=int(p["sat:relative_orbit"]) if p.get("sat:relative_orbit") is not None else None,
            )
        body = next((link.get("body") for link in page.get("links", [])
                     if link.get("rel") == "next" and link.get("body")), None)
        if body is None:
            break
    return sorted(scenes.values(), key=lambda s: (s.acquired_at, s.scene_id))


def parse_time(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def split_passes(scenes: list[Scene]) -> tuple[list[Scene], list[Scene]]:
    """Consecutive slices of one satellite pass are one image for the reservoir box (the reader
    mosaics the pass). Returns (first slice of every pass, the other slices), oldest first."""
    kept, extra, last = [], [], {}
    for s in sorted(scenes, key=lambda s: (s.acquired_at, s.scene_id)):
        t = parse_time(s.acquired_at)
        if s.baseline_key in last and t - last[s.baseline_key] < SCENE_WINDOW:
            extra.append(s)
            continue
        last[s.baseline_key] = t
        kept.append(s)
    return kept, extra


def _as_datetime(value: str, edge: str) -> str:
    if "T" in value:
        return value
    return f"{value}T00:00:00Z" if edge == "start" else f"{value}T23:59:59Z"
