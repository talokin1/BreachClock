"""Spin-up kernels: the steady state of the river and the reservoir before a breach.

Every breach run of `hydro.simulate` starts from a steady state: the reservoir at its level and the river at its mean
flow, reached by running the grid without a breach until the domain volume stops changing (`prepare.spinup_plain_state`
then `prepare.spinup_channel_state`). These two stages use the kernels below, on plain 100 m cells: a first stage
without the sub-grid channel, then a second stage with it. They are copied unchanged from the code that produced the
results; the breach kernel itself lives in `hydro.py`.
"""
from __future__ import annotations

import numpy as np
from numba import njit

from hydro import (G, BreachParams, SimResult, _band_med, _cell_depth, _cell_vol, _lim, _net_other, _reservoir_area,
                   _up_level, _wcap_solve, cap_head_cells)


@njit(cache=True)
def _nsub_update(nuse, nman, ns_d, ns_tab, ns_z0, zb, h, active):
    """Spin-up kernel helper: per-cell Manning n at the current level from a sub-grid table (switched off: ns_d is None)."""
    ny, nx = nman.shape
    K = ns_d.shape[0]
    for i in range(ny):
        for j in range(nx):
            if not active[i, j]:
                continue
            z0 = ns_z0[i, j]
            if np.isnan(z0):
                nuse[i, j] = nman[i, j]
                continue
            d = zb[i, j] + h[i, j] - z0
            if d <= ns_d[0]:
                nuse[i, j] = ns_tab[i, j, 0]
            elif d >= ns_d[K - 1]:
                nuse[i, j] = ns_tab[i, j, K - 1]
            else:
                k = 1
                while ns_d[k] < d:
                    k += 1
                w = (d - ns_d[k - 1]) / (ns_d[k] - ns_d[k - 1])
                nuse[i, j] = (1.0 - w) * ns_tab[i, j, k - 1] + w * ns_tab[i, j, k]


@njit(cache=True)
def _spinup_kernel_plain(z, h, qx, qy, nman, active, sea_mask, sea_level, inj_r, inj_c, src_r, src_c, src_q,
            bf_d, bf_i, bf_j, bf_s, bf_k, cf_d, cf_i, cf_j, res_mask, use_tub,
            cas_r, cas_c, cas_z, cas_g, grp_r, grp_c, grp_crest, grp_fail,
            dx, t_start, t_end, snap_times, wet_thresh,
            b_final, t_form, z_b, c_weir, h_res0, a_res0, q_base, alpha, q_series_dt, area_m, res_bed, fr_max=1.0):
    """Spin-up kernel without a sub-grid channel (first spin-up stage). Same scheme as the breach kernel on
    plain cells: floodplain flow through faces, level pool or 2D reservoir, sources, open boundary.
    """
    ny, nx = z.shape
    wx = np.ones((ny, nx + 1))
    wy = np.ones((ny + 1, nx))
    arrival = np.full((ny, nx), np.nan)
    hmax = h.copy()
    dry0 = h < 0.05
    breach_seen = False
    n_snap = snap_times.shape[0]
    snaps = np.zeros((n_snap, ny, nx), dtype=np.float32)
    k_snap = 0
    n_inj = inj_r.shape[0]
    n_src = src_r.shape[0]
    n_bf = bf_i.shape[0]
    n_cas = cas_r.shape[0]
    n_grp = grp_r.shape[0]
    grp_t = np.full(n_grp, np.nan)
    z = z.copy()
    for k in range(cf_i.shape[0]):
        if cf_d[k] == 0:
            wx[cf_i[k], cf_j[k]] = 0.0
        else:
            wy[cf_i[k], cf_j[k]] = 0.0
    n_res = 0
    for i in range(ny):
        for j in range(nx):
            if res_mask[i, j]:
                n_res += 1
    n_ser = int((t_end - t_start) / q_series_dt) + 2
    ser_t = np.full(n_ser, np.nan)
    ser_q = np.full(n_ser, np.nan)
    ser_h = np.full(n_ser, np.nan)
    ser_vd = np.full(n_ser, np.nan)
    ser_vs = np.full(n_ser, np.nan)
    ser_vi = np.full(n_ser, np.nan)
    ser_vc = np.full(n_ser, np.nan)
    v_sea = 0.0
    v_inj = 0.0
    v_clip = 0.0
    k_ser = 0
    t = t_start
    h_res = h_res0
    q_now = q_base
    q_br = 0.0
    while t < t_end:
        hm = 0.1
        for i in range(ny):
            for j in range(nx):
                if active[i, j] and h[i, j] > hm:
                    hm = h[i, j]
        dt = alpha * dx / np.sqrt(G * hm)
        if dt > 30.0:
            dt = 30.0
        if use_tub:
            tw = 0.0
            for k in range(n_inj):
                tw += z[inj_r[k], inj_c[k]] + h[inj_r[k], inj_c[k]]
            tw /= n_inj
            if t < 0.0:
                q_now = q_base
            else:
                b = b_final * min(t / (t_form * 3600.0), 1.0)
                head = h_res - z_b
                q_now = 0.0
                if head > 0.0 and b > 0.0:
                    q_now = c_weir * b * head ** 1.5
                    if tw > z_b:
                        r = (tw - z_b) / head
                        if r >= 1.0:
                            q_now = 0.0
                        else:
                            q_now *= (1.0 - r ** 1.5) ** 0.385
                if q_now < q_base:
                    q_now = q_base
                h_res -= (q_now - q_base) * dt / _reservoir_area(h_res, a_res0, h_res0, area_m, res_bed)
        else:
            q_now = q_base
            wb = 0.0
            if t >= 0.0:
                wb = (b_final / dx) * min(t / (t_form * 3600.0), 1.0)
            for k in range(n_bf):
                w = wb if bf_k[k] == 0 else (max(1.0, wb) if t >= 0.0 else 1.0)
                if bf_d[k] == 0:
                    wx[bf_i[k], bf_j[k]] = w
                else:
                    wy[bf_i[k], bf_j[k]] = w
        for g in range(n_grp):
            if grp_fail[g] and np.isnan(grp_t[g]) and z[grp_r[g], grp_c[g]] + h[grp_r[g], grp_c[g]] >= grp_crest[g]:
                grp_t[g] = t / 3600.0
                for k in range(n_cas):
                    if cas_g[k] == g:
                        z[cas_r[k], cas_c[k]] = cas_z[k]
        for i in range(ny):
            for j in range(1, nx):
                if not (active[i, j - 1] and active[i, j]) or wx[i, j] == 0.0:
                    qx[i, j] = 0.0
                    continue
                el = z[i, j - 1] + h[i, j - 1]
                er = z[i, j] + h[i, j]
                hf = max(el, er) - max(z[i, j - 1], z[i, j])
                if hf <= 1e-3:
                    qx[i, j] = 0.0
                    continue
                nf = 0.5 * (nman[i, j - 1] + nman[i, j])
                q0 = qx[i, j]
                q1 = (q0 - G * hf * dt * (er - el) / dx) / (1.0 + G * dt * nf * nf * abs(q0) / hf ** (7.0 / 3.0))
                qlim = fr_max * hf * np.sqrt(G * hf)
                if q1 > qlim:
                    q1 = qlim
                elif q1 < -qlim:
                    q1 = -qlim
                qx[i, j] = q1
        for i in range(1, ny):
            for j in range(nx):
                if not (active[i - 1, j] and active[i, j]) or wy[i, j] == 0.0:
                    qy[i, j] = 0.0
                    continue
                el = z[i - 1, j] + h[i - 1, j]
                er = z[i, j] + h[i, j]
                hf = max(el, er) - max(z[i - 1, j], z[i, j])
                if hf <= 1e-3:
                    qy[i, j] = 0.0
                    continue
                nf = 0.5 * (nman[i - 1, j] + nman[i, j])
                q0 = qy[i, j]
                q1 = (q0 - G * hf * dt * (er - el) / dx) / (1.0 + G * dt * nf * nf * abs(q0) / hf ** (7.0 / 3.0))
                qlim = fr_max * hf * np.sqrt(G * hf)
                if q1 > qlim:
                    q1 = qlim
                elif q1 < -qlim:
                    q1 = -qlim
                qy[i, j] = q1
        if not use_tub:
            q_br = 0.0
            for k in range(n_bf):
                if bf_k[k] != 0:
                    continue
                if bf_d[k] == 0:
                    q_br += bf_s[k] * qx[bf_i[k], bf_j[k]] * wx[bf_i[k], bf_j[k]] * dx
                else:
                    q_br += bf_s[k] * qy[bf_i[k], bf_j[k]] * wy[bf_i[k], bf_j[k]] * dx
        for i in range(ny):
            for j in range(nx):
                if not active[i, j]:
                    continue
                dh = (qx[i, j] * wx[i, j] - qx[i, j + 1] * wx[i, j + 1]
                      + qy[i, j] * wy[i, j] - qy[i + 1, j] * wy[i + 1, j]) * dt / dx
                hn = h[i, j] + dh
                if hn < 0.0:
                    v_clip -= hn * dx * dx
                    hn = 0.0
                h[i, j] = hn
        add = q_now * dt / (n_inj * dx * dx)
        for k in range(n_inj):
            h[inj_r[k], inj_c[k]] += add
        v_inj += q_now * dt
        for k in range(n_src):
            h[src_r[k], src_c[k]] += src_q[k] * dt / (dx * dx)
            v_inj += src_q[k] * dt
        for i in range(ny):
            for j in range(nx):
                if sea_mask[i, j]:
                    lv = sea_level - z[i, j]
                    lv = lv if lv > 0.0 else 0.0
                    v_sea += (h[i, j] - lv) * dx * dx
                    h[i, j] = lv
        t += dt
        if t >= 0.0 and not breach_seen:
            breach_seen = True
            for i in range(ny):
                for j in range(nx):
                    dry0[i, j] = h[i, j] < 0.05
                    hmax[i, j] = h[i, j]
        if t >= 0.0:
            th = t / 3600.0
            for i in range(ny):
                for j in range(nx):
                    if h[i, j] > hmax[i, j]:
                        hmax[i, j] = h[i, j]
                    if dry0[i, j] and h[i, j] > wet_thresh and np.isnan(arrival[i, j]):
                        arrival[i, j] = th
        while k_snap < n_snap and t >= snap_times[k_snap] * 3600.0:
            for i in range(ny):
                for j in range(nx):
                    snaps[k_snap, i, j] = h[i, j]
            k_snap += 1
        if k_ser < n_ser and t >= t_start + k_ser * q_series_dt:
            ser_t[k_ser] = t / 3600.0
            if use_tub:
                ser_q[k_ser] = q_now
                ser_h[k_ser] = h_res
            else:
                ser_q[k_ser] = q_br
                eta = 0.0
                for i in range(ny):
                    for j in range(nx):
                        if res_mask[i, j]:
                            eta += z[i, j] + h[i, j]
                ser_h[k_ser] = eta / max(n_res, 1)
            vd = 0.0
            for i in range(ny):
                for j in range(nx):
                    if active[i, j]:
                        vd += h[i, j]
            ser_vd[k_ser] = vd * dx * dx
            ser_vs[k_ser] = v_sea
            ser_vi[k_ser] = v_inj
            ser_vc[k_ser] = v_clip
            k_ser += 1
    return arrival, hmax, snaps, ser_t, ser_q, ser_h, ser_vd, ser_vs, ser_vi, ser_vc, h, qx, qy, grp_t


def spinup_run_plain(z, h0, nman, active, sea_mask, inj_rc, dx, t_start_h, hours, bp: BreachParams,
                src_rc=(), src_q=(), qx0=None, qy0=None, tub=True, breach_faces=(), closed_faces=(), res_mask=None,
                cascade=None,
                snap_hours=None, wet_thresh=0.15, sea_level=0.3, alpha=0.7, series_dt_s=600.0, fr_max=1.0):
    """Spin-up run without a sub-grid channel: the first stage of the steady state before the breach.
    Returns (SimResult, h, qx, qy).
    """
    ny, nx = z.shape
    snap_hours = np.asarray(snap_hours if snap_hours is not None else np.arange(0, hours + 1, 1.0), float)
    inj_r = np.asarray([r for r, _ in inj_rc], np.int64)
    inj_c = np.asarray([c for _, c in inj_rc], np.int64)
    src_r = np.asarray([r for r, _ in src_rc], np.int64)
    src_c = np.asarray([c for _, c in src_rc], np.int64)
    bf = [tuple(f) + (0,) * (5 - len(f)) for f in breach_faces]
    bf = np.asarray(bf, np.float64).reshape(-1, 5)
    cs = cascade or {}
    cas_cells = np.asarray(cs.get("cells", []), np.int64).reshape(-1, 2)
    grp_s = np.asarray(cs.get("sensor", []), np.int64).reshape(-1, 2)
    cf = np.asarray(closed_faces, np.int64).reshape(-1, 3)
    qx = np.zeros((ny, nx + 1)) if qx0 is None else np.asarray(qx0, np.float64).copy()
    qy = np.zeros((ny + 1, nx)) if qy0 is None else np.asarray(qy0, np.float64).copy()
    rm = np.zeros((ny, nx), np.bool_) if res_mask is None else np.asarray(res_mask, np.bool_)
    out = _spinup_kernel_plain(
        z.astype(np.float64), h0.astype(np.float64).copy(), qx, qy, nman.astype(np.float64),
        active.astype(np.bool_), sea_mask.astype(np.bool_), sea_level, inj_r, inj_c,
        src_r, src_c, np.asarray(src_q, np.float64).reshape(-1),
        bf[:, 0].astype(np.int64), bf[:, 1].astype(np.int64), bf[:, 2].astype(np.int64), bf[:, 3].copy(),
        bf[:, 4].astype(np.int64), cf[:, 0].copy(), cf[:, 1].copy(), cf[:, 2].copy(), rm, bool(tub),
        cas_cells[:, 0].copy(), cas_cells[:, 1].copy(), np.asarray(cs.get("z_after", []), np.float64).reshape(-1),
        np.asarray(cs.get("group", []), np.int64).reshape(-1), grp_s[:, 0].copy(), grp_s[:, 1].copy(),
        np.asarray(cs.get("crest", []), np.float64).reshape(-1), np.asarray(cs.get("fail", []), np.bool_).reshape(-1),
        float(dx), t_start_h * 3600.0, hours * 3600.0, snap_hours, wet_thresh,
        bp.b_final_m, bp.t_form_h, bp.z_breach_m, bp.c_weir, bp.h_res0_m,
        bp.area_res_km2 * 1e6, bp.q_base_m3s, alpha, float(series_dt_s),
        float(bp.area_exp_m), float(bp.res_bed_m), float(fr_max))
    arr, hmax, snaps, st, sq, sh, svd, svs, svi, svc, h, qx, qy, grp_t = out
    ok = np.isfinite(st)
    res = SimResult(arr, hmax, snaps.astype(np.float16), snap_hours,
                    {"t_h": st[ok], "q_m3s": sq[ok], "h_res_m": sh[ok],
                     "vol_domain_m3": svd[ok], "vol_open_out_m3": svs[ok],
                     "vol_injected_m3": svi[ok], "vol_clip_m3": svc[ok], "cascade_fail_t_h": grp_t})
    return res, h, qx, qy


@njit(cache=True)
def _spinup_kernel_channel(z, dch, wch, h, qx, qy, qcx, qcy, wcx, wcy, nman, n_ch, active, sea_mask, sea_level, inj_r, inj_c,
            src_r, src_c, src_q, bf_d, bf_i, bf_j, bf_s, bf_k, cf_d, cf_i, cf_j, res_mask, use_tub,
            cas_r, cas_c, cas_z, cas_g, grp_r, grp_c, grp_crest, grp_fail,
            dx, t_start, t_end, snap_times, wet_thresh,
            b_final, t_form, z_b, c_weir, h_res0, a_res0, q_base, alpha, q_series_dt, area_m, res_bed,
            fr_max, fr_breach, cu_side, cu_ptr, cu_r, cu_c, cr_ptr, cr_r, cr_c, cd_on, cd_ptr, cd_r, cd_c,
            rise_thresh=0.5, c_cap=0.0, subm=0, ns_d=None, ns_tab=None, ns_z0=None):
    """Spin-up kernel with the sub-grid river channel (second spin-up stage). subm = 0 (Villemonte), c_cap = 0
    (no weir cap) and ns_d = None (no sub-grid Manning table) in every spin-up.
    """
    ny, nx = z.shape
    A = dx * dx
    wx = np.ones((ny, nx + 1))
    wy = np.ones((ny + 1, nx))
    frx = np.full((ny, nx + 1), fr_max)
    fry = np.full((ny + 1, nx), fr_max)
    z = z.copy()
    dch = dch.copy()
    zb = z - dch
    ac = wch * dx
    arrival = np.full((ny, nx), np.nan)
    hmax = np.zeros((ny, nx))
    dry0 = np.ones((ny, nx), np.bool_)
    h_at0 = np.zeros((ny, nx))
    rise = np.full((ny, nx), np.nan)
    breach_seen = False
    n_snap = snap_times.shape[0]
    snaps = np.zeros((n_snap, ny, nx), dtype=np.float32)
    k_snap = 0
    n_inj = inj_r.shape[0]
    n_src = src_r.shape[0]
    n_bf = bf_i.shape[0]
    n_cas = cas_r.shape[0]
    n_grp = grp_r.shape[0]
    grp_t = np.full(n_grp, np.nan)
    for k in range(cf_i.shape[0]):
        if cf_d[k] == 0:
            wx[cf_i[k], cf_j[k]] = 0.0
        else:
            wy[cf_i[k], cf_j[k]] = 0.0
    for k in range(n_bf):
        if bf_d[k] == 0:
            frx[bf_i[k], bf_j[k]] = fr_breach
        else:
            fry[bf_i[k], bf_j[k]] = fr_breach
    n_res = 0
    for i in range(ny):
        for j in range(nx):
            if res_mask[i, j]:
                n_res += 1
    n_ser = int((t_end - t_start) / q_series_dt) + 2
    ser_t = np.full(n_ser, np.nan)
    ser_q = np.full(n_ser, np.nan)
    ser_h = np.full(n_ser, np.nan)
    ser_vd = np.full(n_ser, np.nan)
    ser_vs = np.full(n_ser, np.nan)
    ser_vi = np.full(n_ser, np.nan)
    ser_vc = np.full(n_ser, np.nan)
    v_sea = 0.0
    v_inj = 0.0
    v_clip = 0.0
    k_ser = 0
    t = t_start
    h_res = h_res0
    q_now = q_base
    q_br = 0.0
    n2c = n_ch * n_ch
    if ns_tab is None:
        nuse = nman
    else:
        nuse = nman.copy()
    while t < t_end:
        hm = 0.1
        for i in range(ny):
            for j in range(nx):
                if active[i, j] and h[i, j] > hm:
                    hm = h[i, j]
        dt = alpha * dx / np.sqrt(G * hm)
        if dt > 30.0:
            dt = 30.0
        if use_tub:
            tw = 0.0
            for k in range(n_inj):
                tw += zb[inj_r[k], inj_c[k]] + h[inj_r[k], inj_c[k]]
            tw /= n_inj
            if t < 0.0:
                q_now = q_base
            else:
                b = b_final * min(t / (t_form * 3600.0), 1.0)
                head = h_res - z_b
                q_now = 0.0
                if head > 0.0 and b > 0.0:
                    q_now = c_weir * b * head ** 1.5
                    if tw > z_b:
                        r = (tw - z_b) / head
                        if r >= 1.0:
                            q_now = 0.0
                        else:
                            q_now *= (1.0 - r ** 1.5) ** 0.385
                if q_now < q_base:
                    q_now = q_base
                h_res -= (q_now - q_base) * dt / _reservoir_area(h_res, a_res0, h_res0, area_m, res_bed)
        else:
            q_now = q_base
            wb = 0.0
            if t >= 0.0:
                wb = (b_final / dx) * min(t / (t_form * 3600.0), 1.0)
            for k in range(n_bf):
                w = wb if bf_k[k] == 0 else (max(1.0, wb) if t >= 0.0 else 1.0)
                if bf_d[k] == 0:
                    wx[bf_i[k], bf_j[k]] = w
                else:
                    wy[bf_i[k], bf_j[k]] = w
        for g in range(n_grp):
            if grp_fail[g] and np.isnan(grp_t[g]) and zb[grp_r[g], grp_c[g]] + h[grp_r[g], grp_c[g]] >= grp_crest[g]:
                grp_t[g] = t / 3600.0
                for k in range(n_cas):
                    if cas_g[k] == g:
                        r_, c_ = cas_r[k], cas_c[k]
                        z[r_, c_] = cas_z[k]
                        zb[r_, c_] = cas_z[k] - dch[r_, c_]
        if ns_tab is not None:
            _nsub_update(nuse, nman, ns_d, ns_tab, ns_z0, zb, h, active)
        for i in range(ny):
            for j in range(1, nx):
                if not (active[i, j - 1] and active[i, j]) or wx[i, j] == 0.0:
                    qx[i, j] = 0.0
                    qcx[i, j] = 0.0
                    continue
                el = zb[i, j - 1] + h[i, j - 1]
                er = zb[i, j] + h[i, j]
                etam = max(el, er)
                s = (er - el) / dx
                wc = wcx[i, j]
                if wc > 0.0:
                    hfc = etam - max(zb[i, j - 1], zb[i, j])
                    if hfc > 1e-3:
                        dm = max(dch[i, j - 1], dch[i, j])
                        rh = wc * hfc / (wc + 2.0 * min(hfc, dm))
                        q0 = qcx[i, j]
                        q1 = (q0 - G * hfc * dt * s) / (1.0 + G * dt * n2c * abs(q0) / (rh ** (4.0 / 3.0) * hfc))
                        qcx[i, j] = _lim(q1, hfc, frx[i, j])
                    else:
                        qcx[i, j] = 0.0
                hf = etam - max(z[i, j - 1], z[i, j])
                if hf <= 1e-3 or wc >= dx:
                    qx[i, j] = 0.0
                else:
                    nf = 0.5 * (nuse[i, j - 1] + nuse[i, j])
                    q0 = qx[i, j]
                    q1 = (q0 - G * hf * dt * s) / (1.0 + G * dt * nf * nf * abs(q0) / hf ** (7.0 / 3.0))
                    qx[i, j] = _lim(q1, hf, frx[i, j])
        for i in range(1, ny):
            for j in range(nx):
                if not (active[i - 1, j] and active[i, j]) or wy[i, j] == 0.0:
                    qy[i, j] = 0.0
                    qcy[i, j] = 0.0
                    continue
                el = zb[i - 1, j] + h[i - 1, j]
                er = zb[i, j] + h[i, j]
                etam = max(el, er)
                s = (er - el) / dx
                wc = wcy[i, j]
                if wc > 0.0:
                    hfc = etam - max(zb[i - 1, j], zb[i, j])
                    if hfc > 1e-3:
                        dm = max(dch[i - 1, j], dch[i, j])
                        rh = wc * hfc / (wc + 2.0 * min(hfc, dm))
                        q0 = qcy[i, j]
                        q1 = (q0 - G * hfc * dt * s) / (1.0 + G * dt * n2c * abs(q0) / (rh ** (4.0 / 3.0) * hfc))
                        qcy[i, j] = _lim(q1, hfc, fry[i, j])
                    else:
                        qcy[i, j] = 0.0
                hf = etam - max(z[i - 1, j], z[i, j])
                if hf <= 1e-3 or wc >= dx:
                    qy[i, j] = 0.0
                else:
                    nf = 0.5 * (nuse[i - 1, j] + nuse[i, j])
                    q0 = qy[i, j]
                    q1 = (q0 - G * hf * dt * s) / (1.0 + G * dt * nf * nf * abs(q0) / hf ** (7.0 / 3.0))
                    qy[i, j] = _lim(q1, hf, fry[i, j])
        if (not use_tub) and c_cap > 0.0 and t >= 0.0:
            wq = np.zeros(n_bf)
            wsg = np.zeros(n_bf)
            for k in range(n_bf):
                if bf_k[k] != 0:
                    continue
                d_, i_, j_ = bf_d[k], bf_i[k], bf_j[k]
                if d_ == 0:
                    pa, pb = i_, j_ - 1
                    wf = wx[i_, j_]
                else:
                    pa, pb = i_ - 1, j_
                    wf = wy[i_, j_]
                vp = _cell_vol(h[pa, pb], dch[pa, pb], ac[pa, pb], A) + dt * _net_other(pa, pb, d_, i_, j_, wx, wy, qx, qy, qcx, qcy, wcx, wcy, dx)
                vq = _cell_vol(h[i_, j_], dch[i_, j_], ac[i_, j_], A) + dt * _net_other(i_, j_, d_, i_, j_, wx, wy, qx, qy, qcx, qcy, wcx, wcy, dx)
                ep = zb[pa, pb] + _cell_depth(vp if vp > 0.0 else 0.0, dch[pa, pb], ac[pa, pb], A)
                eq = zb[i_, j_] + _cell_depth(vq if vq > 0.0 else 0.0, dch[i_, j_], ac[i_, j_], A)
                wd = wf * dx * dt
                eu = -1e300
                et = -1e300
                use_et = False
                if cu_side[k] >= 0 and ((cu_side[k] == 0 and ep > eq) or (cu_side[k] == 1 and eq > ep)):
                    eu = _up_level(k, zb, h, cu_ptr, cu_r, cu_c, cr_ptr, cr_r, cr_c)
                    if cd_on[k] != 0:
                        use_et = True
                        et = _band_med(k, zb, h, cd_ptr, cd_r, cd_c)
                        if np.isnan(et):
                            et = -1e300
                if ep > eq:
                    wsg[k] = 1.0
                    wq[k] = _wcap_solve(c_cap, z_b, wd, vp, dch[pa, pb], ac[pa, pb], zb[pa, pb],
                                        vq, dch[i_, j_], ac[i_, j_], zb[i_, j_], A, eu, et, use_et, subm)
                elif eq > ep:
                    wsg[k] = -1.0
                    wq[k] = _wcap_solve(c_cap, z_b, wd, vq, dch[i_, j_], ac[i_, j_], zb[i_, j_],
                                        vp, dch[pa, pb], ac[pa, pb], zb[pa, pb], A, eu, et, use_et, subm)
            for k in range(n_bf):
                if bf_k[k] != 0:
                    continue
                d_, i_, j_ = bf_d[k], bf_i[k], bf_j[k]
                cq = wq[k]
                if wsg[k] > 0.0:
                    lo_, hi_ = 0.0, cq
                else:
                    lo_, hi_ = -cq, 0.0
                if d_ == 0:
                    qx[i_, j_] = min(max(qx[i_, j_], lo_), hi_)
                    qcx[i_, j_] = min(max(qcx[i_, j_], lo_), hi_)
                else:
                    qy[i_, j_] = min(max(qy[i_, j_], lo_), hi_)
                    qcy[i_, j_] = min(max(qcy[i_, j_], lo_), hi_)
        if not use_tub:
            q_br = 0.0
            for k in range(n_bf):
                if bf_k[k] != 0:
                    continue
                if bf_d[k] == 0:
                    q_br += bf_s[k] * qx[bf_i[k], bf_j[k]] * wx[bf_i[k], bf_j[k]] * dx
                else:
                    q_br += bf_s[k] * qy[bf_i[k], bf_j[k]] * wy[bf_i[k], bf_j[k]] * dx
        for i in range(ny):
            for j in range(nx):
                if not active[i, j]:
                    continue
                fl = wx[i, j] * (qx[i, j] * (dx - wcx[i, j]) + qcx[i, j] * wcx[i, j])
                fr_ = wx[i, j + 1] * (qx[i, j + 1] * (dx - wcx[i, j + 1]) + qcx[i, j + 1] * wcx[i, j + 1])
                ft = wy[i, j] * (qy[i, j] * (dx - wcy[i, j]) + qcy[i, j] * wcy[i, j])
                fb = wy[i + 1, j] * (qy[i + 1, j] * (dx - wcy[i + 1, j]) + qcy[i + 1, j] * wcy[i + 1, j])
                dv = (fl - fr_ + ft - fb) * dt
                if dv == 0.0:
                    continue
                v = _cell_vol(h[i, j], dch[i, j], ac[i, j], A) + dv
                if v < 0.0:
                    v_clip -= v
                    v = 0.0
                h[i, j] = _cell_depth(v, dch[i, j], ac[i, j], A)
        add = q_now * dt / n_inj
        for k in range(n_inj):
            r_, c_ = inj_r[k], inj_c[k]
            h[r_, c_] = _cell_depth(_cell_vol(h[r_, c_], dch[r_, c_], ac[r_, c_], A) + add, dch[r_, c_], ac[r_, c_], A)
        v_inj += q_now * dt
        for k in range(n_src):
            r_, c_ = src_r[k], src_c[k]
            h[r_, c_] = _cell_depth(_cell_vol(h[r_, c_], dch[r_, c_], ac[r_, c_], A) + src_q[k] * dt, dch[r_, c_], ac[r_, c_], A)
            v_inj += src_q[k] * dt
        for i in range(ny):
            for j in range(nx):
                if sea_mask[i, j]:
                    lv = sea_level - zb[i, j]
                    lv = lv if lv > 0.0 else 0.0
                    v_sea += _cell_vol(h[i, j], dch[i, j], ac[i, j], A) - _cell_vol(lv, dch[i, j], ac[i, j], A)
                    h[i, j] = lv
        t += dt
        if t >= 0.0 and not breach_seen:
            breach_seen = True
            for i in range(ny):
                for j in range(nx):
                    ho = h[i, j] - dch[i, j]
                    ho = ho if ho > 0.0 else 0.0
                    dry0[i, j] = ho < 0.05
                    hmax[i, j] = ho
                    h_at0[i, j] = ho
        if t >= 0.0:
            th = t / 3600.0
            for i in range(ny):
                for j in range(nx):
                    ho = h[i, j] - dch[i, j]
                    if ho > hmax[i, j]:
                        hmax[i, j] = ho
                    if dry0[i, j] and ho > wet_thresh and np.isnan(arrival[i, j]):
                        arrival[i, j] = th
                    elif (not dry0[i, j]) and np.isnan(rise[i, j]) and ho >= h_at0[i, j] + rise_thresh:
                        rise[i, j] = th
        while k_snap < n_snap and t >= snap_times[k_snap] * 3600.0:
            for i in range(ny):
                for j in range(nx):
                    ho = h[i, j] - dch[i, j]
                    snaps[k_snap, i, j] = ho if ho > 0.0 else 0.0
            k_snap += 1
        if k_ser < n_ser and t >= t_start + k_ser * q_series_dt:
            ser_t[k_ser] = t / 3600.0
            if use_tub:
                ser_q[k_ser] = q_now
                ser_h[k_ser] = h_res
            else:
                ser_q[k_ser] = q_br
                eta = 0.0
                for i in range(ny):
                    for j in range(nx):
                        if res_mask[i, j]:
                            eta += zb[i, j] + h[i, j]
                ser_h[k_ser] = eta / max(n_res, 1)
            vd = 0.0
            for i in range(ny):
                for j in range(nx):
                    if active[i, j]:
                        vd += _cell_vol(h[i, j], dch[i, j], ac[i, j], A)
            ser_vd[k_ser] = vd
            ser_vs[k_ser] = v_sea
            ser_vi[k_ser] = v_inj
            ser_vc[k_ser] = v_clip
            k_ser += 1
    return arrival, hmax, snaps, ser_t, ser_q, ser_h, ser_vd, ser_vs, ser_vi, ser_vc, h, qx, qy, qcx, qcy, grp_t, rise, h_at0


@njit(cache=True)
def _spinup_kernel_channel_villemonte(z, dch, wch, h, qx, qy, qcx, qcy, wcx, wcy, nman, n_ch, active, sea_mask, sea_level, inj_r, inj_c,
            src_r, src_c, src_q, bf_d, bf_i, bf_j, bf_s, bf_k, cf_d, cf_i, cf_j, res_mask, use_tub,
            cas_r, cas_c, cas_z, cas_g, grp_r, grp_c, grp_crest, grp_fail,
            dx, t_start, t_end, snap_times, wet_thresh,
            b_final, t_form, z_b, c_weir, h_res0, a_res0, q_base, alpha, q_series_dt, area_m, res_bed,
            fr_max, fr_breach, cu_side, cu_ptr, cu_r, cu_c, cr_ptr, cr_r, cr_c, cd_on, cd_ptr, cd_r, cd_c,
            rise_thresh=0.5, c_cap=0.0):
    """Spin-up kernel with the sub-grid channel and Villemonte submergence (calls _spinup_kernel_channel with subm = 0)."""
    return _spinup_kernel_channel(z, dch, wch, h, qx, qy, qcx, qcy, wcx, wcy, nman, n_ch, active, sea_mask, sea_level, inj_r,
                    inj_c, src_r, src_c, src_q, bf_d, bf_i, bf_j, bf_s, bf_k, cf_d, cf_i, cf_j, res_mask,
                    use_tub, cas_r, cas_c, cas_z, cas_g, grp_r, grp_c, grp_crest, grp_fail, dx, t_start, t_end,
                    snap_times, wet_thresh, b_final, t_form, z_b, c_weir, h_res0, a_res0, q_base, alpha,
                    q_series_dt, area_m, res_bed, fr_max, fr_breach, cu_side, cu_ptr, cu_r, cu_c, cr_ptr, cr_r,
                    cr_c, cd_on, cd_ptr, cd_r, cd_c, rise_thresh, c_cap, 0)


def spinup_run_channel(z, h0, nman, active, sea_mask, inj_rc, dx, t_start_h, hours, bp: BreachParams,
                dch=None, wch=None, wcx=None, wcy=None, n_ch=0.035,
                src_rc=(), src_q=(), qx0=None, qy0=None, qcx0=None, qcy0=None, tub=True, breach_faces=(),
                closed_faces=(), res_mask=None, cascade=None, snap_hours=None, wet_thresh=0.15, sea_level=0.3, alpha=0.5,
                series_dt_s=600.0, fr_max=1.0, fr_breach=1.0, rise_thresh=0.5):
    """Spin-up run with the sub-grid river channel: the second stage of the steady state before the breach.
    Same inputs as hydro.simulate without face_k; no weir cap (c_cap = 0), Villemonte submergence, plain cells.
    Returns (SimResult, h, qx, qy, qcx, qcy)."""
    ny, nx = z.shape
    dch = np.zeros((ny, nx)) if dch is None else np.asarray(dch, np.float64)
    wch = np.zeros((ny, nx)) if wch is None else np.asarray(wch, np.float64)
    wcx = np.zeros((ny, nx + 1)) if wcx is None else np.asarray(wcx, np.float64)
    wcy = np.zeros((ny + 1, nx)) if wcy is None else np.asarray(wcy, np.float64)
    snap_hours = np.asarray(snap_hours if snap_hours is not None else np.arange(0, hours + 1, 1.0), float)
    inj_r = np.asarray([r for r, _ in inj_rc], np.int64)
    inj_c = np.asarray([c for _, c in inj_rc], np.int64)
    src_r = np.asarray([r for r, _ in src_rc], np.int64)
    src_c = np.asarray([c for _, c in src_rc], np.int64)
    bf = [tuple(f) + (0,) * (5 - len(f)) for f in breach_faces]
    bf = np.asarray(bf, np.float64).reshape(-1, 5)
    cs = cascade or {}
    cas_cells = np.asarray(cs.get("cells", []), np.int64).reshape(-1, 2)
    grp_s = np.asarray(cs.get("sensor", []), np.int64).reshape(-1, 2)
    cf = np.asarray(closed_faces, np.int64).reshape(-1, 3)
    z0 = lambda shp, a: np.zeros(shp) if a is None else np.asarray(a, np.float64).copy()
    qx, qy = z0((ny, nx + 1), qx0), z0((ny + 1, nx), qy0)
    qcx, qcy = z0((ny, nx + 1), qcx0), z0((ny + 1, nx), qcy0)
    rm = np.zeros((ny, nx), np.bool_) if res_mask is None else np.asarray(res_mask, np.bool_)
    chc = cap_head_cells(bf, rm, float(dx), bp.h_res0_m - bp.z_breach_m,
                         mode="local", active=active)
    args = (
        z.astype(np.float64), dch, wch, h0.astype(np.float64).copy(), qx, qy, qcx, qcy, wcx, wcy,
        nman.astype(np.float64), float(n_ch), active.astype(np.bool_), sea_mask.astype(np.bool_), sea_level, inj_r, inj_c,
        src_r, src_c, np.asarray(src_q, np.float64).reshape(-1),
        bf[:, 0].astype(np.int64), bf[:, 1].astype(np.int64), bf[:, 2].astype(np.int64), bf[:, 3].copy(),
        bf[:, 4].astype(np.int64), cf[:, 0].copy(), cf[:, 1].copy(), cf[:, 2].copy(), rm, bool(tub),
        cas_cells[:, 0].copy(), cas_cells[:, 1].copy(), np.asarray(cs.get("z_after", []), np.float64).reshape(-1),
        np.asarray(cs.get("group", []), np.int64).reshape(-1), grp_s[:, 0].copy(), grp_s[:, 1].copy(),
        np.asarray(cs.get("crest", []), np.float64).reshape(-1), np.asarray(cs.get("fail", []), np.bool_).reshape(-1),
        float(dx), t_start_h * 3600.0, hours * 3600.0, snap_hours, wet_thresh,
        bp.b_final_m, bp.t_form_h, bp.z_breach_m, bp.c_weir, bp.h_res0_m,
        bp.area_res_km2 * 1e6, bp.q_base_m3s, alpha, float(series_dt_s),
        float(bp.area_exp_m), float(bp.res_bed_m), float(fr_max), float(fr_breach), *chc, float(rise_thresh), 0.0)
    out = _spinup_kernel_channel_villemonte(*args)
    arr, hmax, snaps, st, sq, sh, svd, svs, svi, svc, h, qx, qy, qcx, qcy, grp_t, rise, h_at0 = out
    ok = np.isfinite(st)
    res = SimResult(arr, hmax, snaps.astype(np.float16), snap_hours,
                    {"t_h": st[ok], "q_m3s": sq[ok], "h_res_m": sh[ok],
                     "vol_domain_m3": svd[ok], "vol_open_out_m3": svs[ok],
                     "vol_injected_m3": svi[ok], "vol_clip_m3": svc[ok], "cascade_fail_t_h": grp_t,
                     "arrival_rise_h": rise, "depth_at_breach_m": h_at0})
    return res, h, qx, qy, qcx, qcy
