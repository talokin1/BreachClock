"""CDSE scene search and the Sentinel Hub request, with fake HTTP (no network)."""
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from agents.scenes import Scene, search_scenes
from agents.sentinelhub import (MAX_PIXELS, PROCESS_URL, TOKEN_URL, CredentialsMissing, SentinelHubFetcher,
                                build_request, utm_epsg)


class Resp:
    def __init__(self, json_data=None, content=b""):
        self._json, self.content = json_data, content

    def raise_for_status(self):
        pass

    def json(self):
        return self._json


class FakeSession:
    def __init__(self, responses):
        self.responses, self.posts = list(responses), []

    def post(self, url, **kw):
        self.posts.append((url, kw))
        return self.responses.pop(0)


def _feat(i, dt, orbit=None, track=None):
    p = {"datetime": dt}
    if orbit:
        p["sat:orbit_state"] = orbit
    if track is not None:
        p["sat:relative_orbit"] = track
    return {"id": i, "properties": p}


def test_search_follows_pages_and_sorts_oldest_first():
    page1 = {"features": [_feat("B", "2026-11-20T10:00:00Z"), _feat("C", "2026-11-25T10:00:00Z")],
             "links": [{"rel": "next", "body": {"token": "next:B"}}]}
    page2 = {"features": [_feat("A", "2026-11-10T10:00:00Z"), _feat("B", "2026-11-20T10:00:00Z")], "links": []}
    http = FakeSession([Resp(page1), Resp(page2)])
    scenes = search_scenes([13.0, 42.2, 13.1, 42.3], "s2", "2026-11-01", "2026-11-28", session=http)
    assert [s.scene_id for s in scenes] == ["A", "B", "C"]
    first_body = http.posts[0][1]["json"]
    assert first_body["collections"] == ["sentinel-2-l2a"]
    assert first_body["datetime"] == "2026-11-01T00:00:00Z/2026-11-28T23:59:59Z"
    assert http.posts[1][1]["json"] == {"token": "next:B"}


def test_radar_baseline_is_per_track():
    http = FakeSession([Resp({"features": [_feat("R", "2026-11-27T05:00:00Z", "descending", 22),
                                           _feat("Q", "2026-11-28T05:00:00Z", "descending")], "links": []})])
    r, q = search_scenes([13.0, 42.2, 13.1, 42.3], "s1", "2026-11-01", "2026-11-28", session=http)
    assert r.relative_orbit == 22 and r.baseline_key == "s1-descending-22"
    assert q.baseline_key == "s1-descending"      # no track in the catalogue: orbit direction only


def test_request_uses_local_utm_and_respects_pixel_limit():
    s2 = Scene("X", "s2", "2026-11-20T10:03:21Z")
    body, area = build_request(s2, [13.0, 42.2, 13.1, 42.3], 10)
    assert utm_epsg(13.05, 42.25) == 32633
    assert body["input"]["bounds"]["properties"]["crs"].endswith("/32633")
    assert body["input"]["data"][0]["type"] == "sentinel-2-l2a"
    assert body["input"]["data"][0]["dataFilter"]["timeRange"] == {"from": "2026-11-20T09:33:21Z",
                                                                    "to": "2026-11-20T10:33:21Z"}
    assert 80 < area <= 101          # about 10 m x 10 m
    big, big_area = build_request(s2, [12.0, 42.0, 13.5, 43.0], 10)
    assert max(big["output"]["width"], big["output"]["height"]) <= MAX_PIXELS
    assert big_area > 100


def test_radar_request_filters_orbit_and_uses_terrain_correction():
    body, _ = build_request(Scene("R", "s1", "2026-11-27T05:19:10Z", "descending"), [13.0, 42.2, 13.1, 42.3], 10)
    data = body["input"]["data"][0]
    assert data["type"] == "sentinel-1-grd"
    assert data["dataFilter"]["orbitDirection"] == "DESCENDING"
    assert data["processing"]["backCoeff"] == "GAMMA0_TERRAIN"


def _tiff(values, valid):
    mem = MemoryFile()
    with mem.open(driver="GTiff", height=values.shape[0], width=values.shape[1], count=2, dtype="float32",
                  crs="EPSG:32633", transform=from_origin(0, 0, 10, 10)) as ds:
        ds.write(values.astype("float32"), 1)
        ds.write(valid.astype("float32"), 2)
    return mem.read()


def test_fetch_reads_tiff_and_caches_token():
    vals = np.array([[0.5, -0.2], [0.4, -0.3]])
    valid = np.array([[1, 1], [0, 1]])
    http = FakeSession([Resp({"access_token": "tok", "expires_in": 600}),
                        Resp(content=_tiff(vals, valid)), Resp(content=_tiff(vals, valid))])
    f = SentinelHubFetcher("id", "secret", {"s2": 10, "s1": 10}, session=http, clock=lambda: 1000.0)
    idx = f(Scene("X", "s2", "2026-11-20T10:03:21Z"), [13.0, 42.2, 13.1, 42.3])
    f(Scene("Y", "s2", "2026-11-22T10:02:41Z"), [13.0, 42.2, 13.1, 42.3])
    assert [u for u, _ in http.posts] == [TOKEN_URL, PROCESS_URL, PROCESS_URL]
    assert http.posts[1][1]["headers"]["Authorization"] == "Bearer tok"
    np.testing.assert_allclose(idx.values, vals)
    assert idx.valid.tolist() == [[True, True], [False, True]]


def test_missing_credentials_are_reported(monkeypatch):
    monkeypatch.delenv("SH_CLIENT_ID", raising=False)
    monkeypatch.delenv("SH_CLIENT_SECRET", raising=False)
    with pytest.raises(CredentialsMissing):
        SentinelHubFetcher.from_env({"s2": 10})
