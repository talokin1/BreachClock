"""Scores of a flag against the reference. POD, FAR and CSI as in flood mapping (Wing et al., 2017)."""
from __future__ import annotations

import numpy as np


def scores(truth: np.ndarray, pred: np.ndarray) -> dict:
    truth, pred = np.asarray(truth, bool), np.asarray(pred, bool)
    hits = int((truth & pred).sum())
    misses = int((truth & ~pred).sum())
    false_alarms = int((~truth & pred).sum())
    negatives = int((~truth & ~pred).sum())

    def div(a, b):
        return round(a / b, 4) if b else None

    return {"n": int(truth.size), "reference_affected": int(truth.sum()), "flagged": int(pred.sum()),
            "hits": hits, "misses": misses, "false_alarms": false_alarms, "correct_negatives": negatives,
            "POD": div(hits, hits + misses), "FAR": div(false_alarms, hits + false_alarms),
            "CSI": div(hits, hits + misses + false_alarms),
            "share_flagged": div(int(pred.sum()), int(truth.size)),
            "share_affected": div(int(truth.sum()), int(truth.size))}


def by_grade(grades, pred) -> dict:
    grades, pred = np.asarray(grades, object), np.asarray(pred, bool)
    out = {}
    for g in ("Destroyed", "Damaged", "Possibly damaged", ""):
        m = grades == g
        if m.any():
            out[g or "not affected"] = {"n": int(m.sum()), "flagged": int(pred[m].sum()),
                                        "rate": round(float(pred[m].mean()), 4)}
    return out


def blocks(x, y, truth, pred, block_m: float) -> dict:
    """Scores on square cells that hold at least one unit: a cell is affected or flagged when any
    unit in it is."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    key = np.floor(x / block_m).astype(np.int64) * 10_000_000 + np.floor(y / block_m).astype(np.int64)
    cells, inv = np.unique(key, return_inverse=True)
    t = np.zeros(cells.size, bool)
    p = np.zeros(cells.size, bool)
    np.logical_or.at(t, inv, np.asarray(truth, bool))
    np.logical_or.at(p, inv, np.asarray(pred, bool))
    return scores(t, p)
