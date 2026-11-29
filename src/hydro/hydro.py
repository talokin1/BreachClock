"""2D flood model of a dam breach: local inertial scheme on a regular grid, as in LISFLOOD-FP.

Physics in short:
  * The area is a grid of square cells (100 m here). Each cell has a ground elevation z and a water depth h.
  * Water flows between neighbouring cells. The unit flow q (m2/s) is accelerated by the difference of water levels
    and slowed by friction (Manning n: a forest slows the water more than a field).
  * The depth changes by what flows in minus what flows out.
  * The time step is chosen automatically to keep the scheme stable (Courant condition).

References: Bates, Horritt, Fewtrell (2010) J. Hydrology 387; de Almeida et al. (2012) WRR 48.

Breach: the reservoir is either a level pool with a falling level or a 2D basin on the grid. Water leaves through a
breach whose width grows from 0 to b_final_m in t_form_h hours. Flow through the breach faces is capped by the broad
crested weir law q = c * H^1.5, with Fread submergence (NWS DAMBRK).

Public entry point: simulate(). Everything else is a helper of that one code path.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numba import njit

G = 9.81


@dataclass
class BreachParams:
    b_final_m: float = 500.0       # final breach width, m
    t_form_h: float = 2.0          # hours for the breach to widen to its final width
    z_breach_m: float = 2.0        # breach bottom elevation, m
    c_weir: float = 1.7            # weir coefficient (SI, broad crested)
    h_res0_m: float = 16.5         # reservoir level at the breach, m
    area_res_km2: float = 2155.0   # reservoir area at the normal level, km2
    q_base_m3s: float = 1000.0     # flow through the dam before the breach (spin-up), m3/s
    # Optional reservoir area curve A(h) = A0 * ((h - z_bed) / (h0 - z_bed))^m, for deep reservoirs.
    # area_exp_m <= 0 (default): the linear curve of a shallow level pool, see _reservoir_area.
    # With m > 0 the volume above z_bed is A0 * (h0 - z_bed) / (m + 1), so m = A0 * D / V - 1 is set from the volume.
    area_exp_m: float = 0.0
    res_bed_m: float = 0.0         # z_bed: reservoir bed elevation near the dam (only when area_exp_m > 0)


@dataclass
class SimResult:
    arrival_h: np.ndarray            # hours after the breach when the cell first got wet (NaN: never)
    hmax: np.ndarray                 # maximum depth, m
    snaps: np.ndarray                # depths [n_snaps, ny, nx], float16
    snap_hours: np.ndarray
    series: dict = field(default_factory=dict)   # time, breach flow, reservoir level, volumes


@njit(cache=True)
def _reservoir_area(h, a0, h0, m=0.0, zbed=0.0):
    if m > 0.0:
        # power law A0 * ((h - z_bed) / D)^m, floored at 0.1 % of A0 to avoid a division by zero
        x = (h - zbed) / (h0 - zbed)
        if x < 1e-3:
            x = 1e-3
        f = x ** m
        if f < 1e-3:
            f = 1e-3
        return a0 * f
    # level pool area shrinks as the level falls (coarse assumption: linearly to 25 % at 10 m below the start level)
    f = 0.25 + 0.75 * (h - (h0 - 10.0)) / 10.0
    if f < 0.25:
        f = 0.25
    if f > 1.05:
        f = 1.05
    return a0 * f


# ================================================================================================ grid, channel, faces
# * Sub-grid river channel in the style of LISFLOOD-FP subgrid (Neal, Schumann, Bates 2012, WRR 48, W11506): in a cell
#   with a channel dch > 0 the channel bed is zb = z - dch (z is the bank, the cell terrain), and the channel of width wch
#   takes a strip wch * dx of the cell. The state h is the depth above the bed (eta - zb). Volume
#   V(h) = wch * dx * min(h, dch) + dx^2 * max(h - dch, 0).
#   Flow through a face = channel part (width wcx / wcy, depth above the higher bed, roughness n_ch, hydraulic radius of a
#   rectangular channel) + floodplain part (width dx - wc, depth above the higher bank, floodplain roughness).
#   A face without a channel (wc = 0) has only the floodplain part over its full width.
# * Separate Froude limits for breach faces (fr_breach) and for all other faces (fr_max).
# * Output depths (arrival, hmax, snaps) are above the bank (eta - z, >= 0): water inside the channel banks is not a flood.


@njit(cache=True, inline="always")
def _cell_vol(h, d, ac, a):
    if d <= 0.0:
        return h * a
    if h <= d:
        return h * ac
    return d * ac + (h - d) * a


@njit(cache=True, inline="always")
def _cell_depth(v, d, ac, a):
    if d <= 0.0:
        return v / a
    if v <= d * ac:
        return v / ac
    return d + (v - d * ac) / a


@njit(cache=True, inline="always")
def _lim(q, hf, fr):
    ql = fr * hf * np.sqrt(G * hf)
    if q > ql:
        return ql
    if q < -ql:
        return -ql
    return q


@njit(cache=True)
def _wcap_at(q, c_cap, z_b, wd, vh, dh, ach, zbh, vl, dl, acl, zbl, A, eu=-1e300, et=-1e300, use_et=False, subm=0):
    """Weir cap (per unit width) from the levels at the END of the step, when a unit flow q (m2/s) goes through the face from
    the higher cell (h) to the lower one (l). vh / vl are the cell volumes at the end of the step without this face (all
    other faces explicit), wd = face width * dt.
    eu is the level of the approach basin (the reservoir upstream, about 3 H from the opening); head = max(eu, eta_h) - z_b.
    eu = -1e300 takes the head from the neighbouring cell.
    use_et takes the tailwater for submergence from the downstream basin (et; -1e300 = dry, free overflow) instead of the
    breach cell; reversing the level difference across the face (eta_h <= eta_l gives 0) stays local and implicit.
    subm selects the submergence factor with r = tailwater / head: 1 is Fread (NWS DAMBRK / BREACH, broad crested weir and
    breach): k_s = 1 for r <= 0.67, 1 - 27.8 * (r - 0.67)^3 above, clipped to [0, 1]. This is the value simulate() passes.
    0 is Villemonte (1 - r^1.5)^0.385, kept inside the kernel and not used."""
    v1 = vh - wd * q
    if v1 <= 0.0:
        return 0.0                        # nothing flows from the higher cell any more (positivity)
    v2 = vl + wd * q
    v2 = v2 if v2 > 0.0 else 0.0
    eh = zbh + _cell_depth(v1, dh, ach, A)
    el = zbl + _cell_depth(v2, dl, acl, A)
    hw = (eu if eu > eh else eh) - z_b
    if eh <= el or hw <= 0.0:
        return 0.0
    capq = c_cap * hw ** 1.5
    if use_et:
        tw = et - z_b
        if tw >= hw:
            return 0.0
    else:
        tw = el - z_b
    if tw > 0.0:
        if subm == 1:
            rs = tw / hw
            if rs > 0.67:
                ks = 1.0 - 27.8 * (rs - 0.67) ** 3
                capq *= ks if ks > 0.0 else 0.0
        else:
            capq *= (1.0 - (tw / hw) ** 1.5) ** 0.385
    return capq


@njit(cache=True)
def _wcap_solve(c_cap, z_b, wd, vh, dh, ach, zbh, vl, dl, acl, zbl, A, eu=-1e300, et=-1e300, use_et=False, subm=0):
    """q* = cap(levels after a step with q*): implicit (backward Euler) weir; bisection, 60 iterations (q - cap(q) grows).
    eu is the approach basin level (explicit, at the start of the step), see _wcap_at; submergence and positivity are
    implicit."""
    hi = _wcap_at(0.0, c_cap, z_b, wd, vh, dh, ach, zbh, vl, dl, acl, zbl, A, eu, et, use_et, subm)
    lo = 0.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if mid > _wcap_at(mid, c_cap, z_b, wd, vh, dh, ach, zbh, vl, dl, acl, zbl, A, eu, et, use_et, subm):
            hi = mid
        else:
            lo = mid
    return lo


UP_WET = 0.1      # m: a wet cell of the approach basin
UP_MIN = 3        # minimum number of wet cells in the band, otherwise the mean level of the whole connected reservoir


@njit(cache=True)
def _band_med(k, zb, h, ptr, rr, cc):
    """Median eta of the wet (h > UP_WET) cells of band k (CSR ptr / rr / cc); NaN when fewer than UP_MIN are wet."""
    n = ptr[k + 1] - ptr[k]
    buf = np.empty(n)
    m = 0
    for p in range(ptr[k], ptr[k + 1]):
        r_, c_ = rr[p], cc[p]
        if h[r_, c_] > UP_WET:
            buf[m] = zb[r_, c_] + h[r_, c_]
            m += 1
    if m < UP_MIN:
        return np.nan
    s = np.sort(buf[:m])
    if m % 2 == 1:
        return s[m // 2]
    return 0.5 * (s[m // 2 - 1] + s[m // 2])


@njit(cache=True)
def _up_level(k, zb, h, cu_ptr, cu_r, cu_c, cr_ptr, cr_r, cr_c):
    """Approach basin level for face k: median eta of the wet (h > UP_WET) cells of the reservoir band at a distance of
    about max(3 H, 3 cells) from the opening (cu_*); when fewer than UP_MIN are wet, the mean eta of the wet cells of the
    connected reservoir (cr_*); when none is wet, -1e300 (head from the neighbouring cell)."""
    v = _band_med(k, zb, h, cu_ptr, cu_r, cu_c)
    if not np.isnan(v):
        return v
    acc = 0.0
    m = 0
    for p in range(cr_ptr[k], cr_ptr[k + 1]):
        r_, c_ = cr_r[p], cr_c[p]
        if h[r_, c_] > UP_WET:
            acc += zb[r_, c_] + h[r_, c_]
            m += 1
    if m > 0:
        return acc / m
    return -1e300


@njit(cache=True)
def _net_other(i, j, od, oi, oj, wx, wy, qx, qy, qcx, qcy, wcx, wcy, dx):
    """Net inflow (m3/s) into cell (i, j) through its faces except face (od, oi, oj); same order as the volume update."""
    acc = 0.0
    if not (od == 0 and oi == i and oj == j):
        acc += wx[i, j] * (qx[i, j] * (dx - wcx[i, j]) + qcx[i, j] * wcx[i, j])
    if not (od == 0 and oi == i and oj == j + 1):
        acc -= wx[i, j + 1] * (qx[i, j + 1] * (dx - wcx[i, j + 1]) + qcx[i, j + 1] * wcx[i, j + 1])
    if not (od == 1 and oi == i and oj == j):
        acc += wy[i, j] * (qy[i, j] * (dx - wcy[i, j]) + qcy[i, j] * wcy[i, j])
    if not (od == 1 and oi == i + 1 and oj == j):
        acc -= wy[i + 1, j] * (qy[i + 1, j] * (dx - wcy[i + 1, j]) + qcy[i + 1, j] * wcy[i + 1, j])
    return acc


def _geo_dist(mask, c0, dx):
    """Distance from a face to the cells of mask along mask (Dijkstra, 8 neighbours), starting at c0 = 0.5 dx from the face."""
    import heapq
    ny, nx = mask.shape
    nb = [(-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
          (-1, -1, 2 ** 0.5), (-1, 1, 2 ** 0.5), (1, -1, 2 ** 0.5), (1, 1, 2 ** 0.5)]
    dist = np.full(mask.shape, np.inf)
    dist[c0] = 0.5 * dx
    pq = [(dist[c0], c0)]
    while pq:
        dd, (a_, b_) = heapq.heappop(pq)
        if dd > dist[a_, b_]:
            continue
        for da, db, w in nb:
            a2, b2 = a_ + da, b_ + db
            if 0 <= a2 < ny and 0 <= b2 < nx and mask[a2, b2]:
                nd_ = dd + w * dx
                if nd_ < dist[a2, b2]:
                    dist[a2, b2] = nd_
                    heapq.heappush(pq, (nd_, (a2, b2)))
    return dist


def cap_head_cells(bf, res_mask, dx, head0, mode="local", active=None, k_head=3.0, n_min=3, band=2.0):
    """Cells of the approach (and downstream) basin for the weir cap on the opening faces (bf_k = 0). Returns the arrays
    (cu_side, cu_ptr, cu_r, cu_c, cr_ptr, cr_r, cr_c, cd_on, cd_ptr, cd_r, cd_c) of the kernel.
    mode = "pool" (what simulate() uses for a 2D reservoir): for every opening face next to the reservoir on one side, the
    distance from the face along the reservoir (Dijkstra, 8 neighbours, in the connected part of res_mask that touches the
    opening); the band r1 <= d < r1 + band * dx with r1 = max(k_head * head0, n_min * dx) gives the head, measured in the
    approach basin about 3 to 4 H upstream, with the whole connected reservoir as fallback. head0 = start level - z_b.
    The tailwater for submergence comes from the same band below the opening (along active & ~res_mask from the breach
    cell), not from the breach cell itself, which holds the critical depth on the crest.
    mode = "local" (what simulate() uses for a level pool reservoir): empty bands, cu_side = -1, head and tailwater from
    the neighbouring cells. mode = "upstream" (the pool head without the downstream band) is kept and not used."""
    bf = np.asarray(bf, np.float64).reshape(-1, 5)
    n_bf = bf.shape[0]
    side = np.full(n_bf, -1, np.int64)
    cd_on = np.zeros(n_bf, np.int64)
    cu, cr, cd = [[] for _ in range(n_bf)], [[] for _ in range(n_bf)], [[] for _ in range(n_bf)]
    if mode not in ("local", "upstream", "pool"):
        raise ValueError(f"cap_head: {mode!r}")
    if mode != "local" and res_mask is not None and np.any(res_mask):
        from scipy import ndimage
        R = np.asarray(res_mask, bool)
        lab, _ = ndimage.label(R)
        ny, nx = R.shape
        r1 = max(k_head * max(float(head0), 0.0), n_min * dx)
        r2 = r1 + band * dx
        inb = lambda c: 0 <= c[0] < ny and 0 <= c[1] < nx
        for k in range(n_bf):
            d_, i_, j_, kk = int(bf[k, 0]), int(bf[k, 1]), int(bf[k, 2]), int(bf[k, 4])
            if kk != 0:
                continue
            P = (i_, j_ - 1) if d_ == 0 else (i_ - 1, j_)
            Q = (i_, j_)
            rp, rq = bool(inb(P) and R[P]), bool(inb(Q) and R[Q])
            if rp == rq:
                continue
            side[k], c0, c1 = (0, P, Q) if rp else (1, Q, P)
            comp = lab == lab[c0]
            dist = _geo_dist(comp, c0, dx)
            cu[k] = [tuple(x) for x in np.argwhere(comp & (dist >= r1) & (dist < r2))]
            cr[k] = [tuple(x) for x in np.argwhere(comp)]
            if mode == "pool" and active is not None:
                dn = np.asarray(active, bool) & ~R
                if dn[c1]:
                    cd_on[k] = 1
                    dd = _geo_dist(dn, c1, dx)
                    cd[k] = [tuple(x) for x in np.argwhere(dn & (dd >= r1) & (dd < r2))]

    def csr(lst):
        ptr = np.zeros(n_bf + 1, np.int64)
        for k in range(n_bf):
            ptr[k + 1] = ptr[k] + len(lst[k])
        flat = np.asarray([c for l_ in lst for c in l_], np.int64).reshape(-1, 2)
        return ptr, flat[:, 0].copy(), flat[:, 1].copy()
    return (side, *csr(cu), *csr(cr), cd_on, *csr(cd))


# ---------------------------------------------------------------------------------------------------------------------
# ---------------------------------------------------------------------------------------------------------------------
# Sub-grid geometry of faces and cells from 25 m pixels.
# Same idea as HEC-RAS 2D (face property tables and cell level to volume tables) and sub-grid local inertial schemes
# (Casulli 2009; Volp et al. 2013; Defina 2000): a 100 m cell stores water on the real terrain of its 16 pixels
# (V(eta) = sum of a_p * (eta - z_p)+, exactly a box at the mean elevation in deep water), and each face is 4 strips of 25 m
# (the pair of pixels on both sides of the face line), each with its own flow q_s, depth, pixel Manning n and Froude
# limit. The sub-grid river channel stays a separate part; its width is taken off the lowest strips of the face (no
# double counting). Faces and cells of the breach, reservoir, inflows and sea keep the plain cell formula.

FK_K = 17          # nodes of the cell volume to depth table: bed + 16 pixels


@njit(cache=True, inline="always")
def _tseg(h, bz):
    """Segment index of a table: the largest k with bz[k] <= h (bz increasing, bz[0] = 0)."""
    k = bz.shape[0] - 1
    while k > 0 and bz[k] > h:
        k -= 1
    return k


@njit(cache=True, inline="always")
def _tvol(h, bz, ba, bv):
    k = _tseg(h, bz)
    return bv[k] + ba[k] * (h - bz[k])


@njit(cache=True, inline="always")
def _thinv(v, bz, ba, bv):
    k = bv.shape[0] - 1
    while k > 0 and bv[k] > v:
        k -= 1
    if ba[k] > 0.0:
        return bz[k] + (v - bv[k]) / ba[k]
    return bz[k]


@njit(cache=True)
def _run_facek(z, dch, wch, h, qx, qy, qcx, qcy, wcx, wcy, nman, n_ch, active, sea_mask, sea_level, inj_r, inj_c,
              src_r, src_c, src_q, bf_d, bf_i, bf_j, bf_s, bf_k, cf_d, cf_i, cf_j, res_mask, use_tub,
              cas_r, cas_c, cas_z, cas_g, grp_r, grp_c, grp_crest, grp_fail,
              dx, t_start, t_end, snap_times, wet_thresh,
              b_final, t_form, z_b, c_weir, h_res0, a_res0, q_base, alpha, q_series_dt, area_m, res_bed,
              fr_max, fr_breach, cu_side, cu_ptr, cu_r, cu_c, cr_ptr, cr_r, cr_c, cd_on, cd_ptr, cd_r, cd_c,
              rise_thresh, c_cap, subm,
              tb_on, tb_z, tb_a, tb_v, dout, fx_on, fx_z, fx_n, fx_w, fy_on, fy_z, fy_n, fy_w, qsx, qsy,
              zk, nz, zsub, thr_sub):
    """Time stepping kernel with the sub-grid geometry of faces and cells.
    tb_on marks cells with a volume to depth table (tb_z: node depths above the bed zb = z - dout, tb_a: water area above
    the node, tb_v: volume at the node); other cells use the channel and box volume (_cell_vol, bed z - dch). The state h is
    the depth above zb.
    fx_on / fy_on mark faces with strips (both cells have tables): fx_z strip elevation, fx_n Manning n, fx_w width
    (without the channel width); qsx / qsy are the unit flows of the strips (state). Other faces use the plain cell
    formula (z, nman). On faces with strips, qx / qy hold the total floodplain flow / (dx - wc), for the breach face
    balance and _net_other.
    Step: dt = alpha * dx / sqrt(g * h * f), f = min(4, A / a(h)) for cells with a table (a is the water area; a strip of
    width w feeds at least w / 25 m pixels, so the stiffness W * dx / a <= 4), f = 1 for other cells.
    subm: weir submergence factor, simulate() passes 1 (Fread). zk / nz: zones for volume series (nz = 0 off), zsub /
    thr_sub: lowest point of a cell for a sub-grid arrival (size 0 off); simulate() switches both diagnostics off.
    Output depths (arrival, hmax, snaps, rise) are above z (bank or mean elevation)."""
    ny, nx = z.shape
    A = dx * dx
    wx = np.ones((ny, nx + 1))
    wy = np.ones((ny + 1, nx))
    frx = np.full((ny, nx + 1), fr_max)
    fry = np.full((ny + 1, nx), fr_max)
    z = z.copy()
    dch = dch.copy()
    dout = dout.copy()
    zb = z - dout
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
    ser_zv = np.full((n_ser, max(nz, 1)), np.nan)
    n_zs = zsub.shape[0]
    arr_sub = np.full((ny, nx), np.nan)
    eta0 = np.zeros((ny, nx))
    v_sea = 0.0
    v_inj = 0.0
    v_clip = 0.0
    clipmap = np.zeros((ny, nx))
    pfac = np.ones((ny, nx))
    limmap = np.zeros((ny, nx))         # diagnostic: sum of (outflow * dt - V) that the positivity limiter removed (= the clip without it)
    # positivity (see below): for cells with tables and, when there are tables, for all box cells except breach face cells
    pos_all = False
    for i in range(ny):
        for j in range(nx):
            if tb_on[i, j]:
                pos_all = True
    bfc = np.zeros((ny, nx), np.bool_)
    for k in range(n_bf):
        bfc[bf_i[k], bf_j[k]] = True
        if bf_d[k] == 0:
            bfc[bf_i[k], bf_j[k] - 1] = True
        else:
            bfc[bf_i[k] - 1, bf_j[k]] = True
    k_ser = 0
    t = t_start
    h_res = h_res0
    q_now = q_base
    q_br = 0.0
    n2c = n_ch * n_ch
    while t < t_end:
        hm = 0.1
        for i in range(ny):
            for j in range(nx):
                if active[i, j]:
                    hh = h[i, j]
                    if tb_on[i, j] and hh > 0.0:
                        aw = tb_a[i, j, _tseg(hh, tb_z[i, j])]
                        f = A / aw if aw > 0.0 else 4.0
                        f = 4.0 if f > 4.0 else f
                        hh *= f if f > 1.0 else 1.0
                    if hh > hm:
                        hm = hh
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
                        zb[r_, c_] = cas_z[k] - dch[r_, c_]     # cascade cells have no tables (dout = dch)
        # --- faces along x
        for i in range(ny):
            for j in range(1, nx):
                if not (active[i, j - 1] and active[i, j]) or wx[i, j] == 0.0:
                    qx[i, j] = 0.0
                    qcx[i, j] = 0.0
                    for k in range(4):
                        qsx[i, j, k] = 0.0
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
                if fx_on[i, j]:
                    tot = 0.0
                    for k in range(4):
                        ws = fx_w[i, j, k]
                        d = etam - fx_z[i, j, k]
                        if ws <= 0.0 or d <= 1e-3:
                            qsx[i, j, k] = 0.0
                            continue
                        ns = fx_n[i, j, k]
                        q0 = qsx[i, j, k]
                        q1 = (q0 - G * d * dt * s) / (1.0 + G * dt * ns * ns * abs(q0) / d ** (7.0 / 3.0))
                        qsx[i, j, k] = _lim(q1, d, frx[i, j])
                        tot += ws * qsx[i, j, k]
                    qx[i, j] = tot / (dx - wc) if wc < dx else 0.0
                    continue
                hf = etam - max(z[i, j - 1], z[i, j])
                if hf <= 1e-3 or wc >= dx:
                    qx[i, j] = 0.0
                else:
                    nf = 0.5 * (nman[i, j - 1] + nman[i, j])
                    q0 = qx[i, j]
                    q1 = (q0 - G * hf * dt * s) / (1.0 + G * dt * nf * nf * abs(q0) / hf ** (7.0 / 3.0))
                    qx[i, j] = _lim(q1, hf, frx[i, j])
        # --- faces along y
        for i in range(1, ny):
            for j in range(nx):
                if not (active[i - 1, j] and active[i, j]) or wy[i, j] == 0.0:
                    qy[i, j] = 0.0
                    qcy[i, j] = 0.0
                    for k in range(4):
                        qsy[i, j, k] = 0.0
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
                if fy_on[i, j]:
                    tot = 0.0
                    for k in range(4):
                        ws = fy_w[i, j, k]
                        d = etam - fy_z[i, j, k]
                        if ws <= 0.0 or d <= 1e-3:
                            qsy[i, j, k] = 0.0
                            continue
                        ns = fy_n[i, j, k]
                        q0 = qsy[i, j, k]
                        q1 = (q0 - G * d * dt * s) / (1.0 + G * dt * ns * ns * abs(q0) / d ** (7.0 / 3.0))
                        qsy[i, j, k] = _lim(q1, d, fry[i, j])
                        tot += ws * qsy[i, j, k]
                    qy[i, j] = tot / (dx - wc) if wc < dx else 0.0
                    continue
                hf = etam - max(z[i - 1, j], z[i, j])
                if hf <= 1e-3 or wc >= dx:
                    qy[i, j] = 0.0
                else:
                    nf = 0.5 * (nman[i - 1, j] + nman[i, j])
                    q0 = qy[i, j]
                    q1 = (q0 - G * hf * dt * s) / (1.0 + G * dt * nf * nf * abs(q0) / hf ** (7.0 / 3.0))
                    qy[i, j] = _lim(q1, hf, fry[i, j])
        # weir cap on the opening faces (breach cells have no tables, their faces use the plain cell formula)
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
        # positivity: when a cell would give away more than it has in one step, all its outflows (faces where it is the
        # donor) are scaled by (V + inflow * dt) / (sum of outflow * dt). Mass is conserved (the face flow is shared by both
        # cells); otherwise the small water area of a partly wet cell (1 to 2 pixels) would clip. Applies to cells with
        # tables and to box cells next to them (for example the edge of a reservoir draining into a lower sub-grid cell),
        # except the breach face cells (implicit weir cap there). Without tables (tb_on False everywhere) it does nothing.
        for i in range(ny):
            for j in range(nx):
                pfac[i, j] = 1.0
                if not (active[i, j] and (tb_on[i, j] or (pos_all and not bfc[i, j]))):
                    continue
                fl = wx[i, j] * (qx[i, j] * (dx - wcx[i, j]) + qcx[i, j] * wcx[i, j])
                fr_ = wx[i, j + 1] * (qx[i, j + 1] * (dx - wcx[i, j + 1]) + qcx[i, j + 1] * wcx[i, j + 1])
                ft = wy[i, j] * (qy[i, j] * (dx - wcy[i, j]) + qcy[i, j] * wcy[i, j])
                fb = wy[i + 1, j] * (qy[i + 1, j] * (dx - wcy[i + 1, j]) + qcy[i + 1, j] * wcy[i + 1, j])
                o = (-fl if fl < 0.0 else 0.0) + (fr_ if fr_ > 0.0 else 0.0) + (-ft if ft < 0.0 else 0.0) + (fb if fb > 0.0 else 0.0)
                if o > 0.0:
                    inn = (fl if fl > 0.0 else 0.0) + (-fr_ if fr_ < 0.0 else 0.0) + (ft if ft > 0.0 else 0.0) + (-fb if fb < 0.0 else 0.0)
                    if tb_on[i, j]:
                        v = _tvol(h[i, j], tb_z[i, j], tb_a[i, j], tb_v[i, j])
                    else:
                        v = _cell_vol(h[i, j], dch[i, j], ac[i, j], A)
                    v += inn * dt                 # available in the step: volume + inflow (only what would give V < 0 is limited)
                    if o * dt > v:
                        pfac[i, j] = v / (o * dt)
                        limmap[i, j] += o * dt - v
        for i in range(ny):
            for j in range(1, nx):
                f_ = qx[i, j] * (dx - wcx[i, j]) + qcx[i, j] * wcx[i, j]
                c_ = pfac[i, j - 1] if f_ > 0.0 else pfac[i, j]
                if c_ < 1.0:
                    qx[i, j] *= c_
                    qcx[i, j] *= c_
                    for k in range(4):
                        qsx[i, j, k] *= c_
        for i in range(1, ny):
            for j in range(nx):
                f_ = qy[i, j] * (dx - wcy[i, j]) + qcy[i, j] * wcy[i, j]
                c_ = pfac[i - 1, j] if f_ > 0.0 else pfac[i, j]
                if c_ < 1.0:
                    qy[i, j] *= c_
                    qcy[i, j] *= c_
                    for k in range(4):
                        qsy[i, j, k] *= c_
        if not use_tub:
            q_br = 0.0
            for k in range(n_bf):
                if bf_k[k] != 0:
                    continue
                if bf_d[k] == 0:
                    q_br += bf_s[k] * qx[bf_i[k], bf_j[k]] * wx[bf_i[k], bf_j[k]] * dx
                else:
                    q_br += bf_s[k] * qy[bf_i[k], bf_j[k]] * wy[bf_i[k], bf_j[k]] * dx
        # --- new volumes and depths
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
                if tb_on[i, j]:
                    v = _tvol(h[i, j], tb_z[i, j], tb_a[i, j], tb_v[i, j]) + dv
                    if v < 0.0:
                        v_clip -= v
                        clipmap[i, j] -= v
                        v = 0.0
                    h[i, j] = _thinv(v, tb_z[i, j], tb_a[i, j], tb_v[i, j])
                else:
                    v = _cell_vol(h[i, j], dch[i, j], ac[i, j], A) + dv
                    if v < 0.0:
                        v_clip -= v
                        clipmap[i, j] -= v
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
                    ho = h[i, j] - dout[i, j]
                    ho = ho if ho > 0.0 else 0.0
                    dry0[i, j] = ho < 0.05
                    hmax[i, j] = ho
                    h_at0[i, j] = ho
                    eta0[i, j] = zb[i, j] + h[i, j] if h[i, j] > 1e-3 else -1e300
        if t >= 0.0:
            th = t / 3600.0
            for i in range(ny):
                for j in range(nx):
                    ho = h[i, j] - dout[i, j]
                    if ho > hmax[i, j]:
                        hmax[i, j] = ho
                    if dry0[i, j] and ho > wet_thresh and np.isnan(arrival[i, j]):
                        arrival[i, j] = th
                    elif (not dry0[i, j]) and np.isnan(rise[i, j]) and ho >= h_at0[i, j] + rise_thresh:
                        rise[i, j] = th
                    if n_zs > 0 and np.isnan(arr_sub[i, j]) and h[i, j] > 1e-3:
                        et_ = zb[i, j] + h[i, j]
                        if eta0[i, j] <= zsub[i, j] + thr_sub:
                            if et_ > zsub[i, j] + thr_sub:
                                arr_sub[i, j] = th
                        elif et_ >= eta0[i, j] + rise_thresh:
                            arr_sub[i, j] = -th
        while k_snap < n_snap and t >= snap_times[k_snap] * 3600.0:
            for i in range(ny):
                for j in range(nx):
                    ho = h[i, j] - dout[i, j]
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
                        if tb_on[i, j]:
                            vc_ = _tvol(h[i, j], tb_z[i, j], tb_a[i, j], tb_v[i, j])
                        else:
                            vc_ = _cell_vol(h[i, j], dch[i, j], ac[i, j], A)
                        vd += vc_
                        if nz > 0 and zk[i, j] >= 0:
                            if np.isnan(ser_zv[k_ser, zk[i, j]]):
                                ser_zv[k_ser, zk[i, j]] = 0.0
                            ser_zv[k_ser, zk[i, j]] += vc_
            ser_vd[k_ser] = vd
            ser_vs[k_ser] = v_sea
            ser_vi[k_ser] = v_inj
            ser_vc[k_ser] = v_clip
            k_ser += 1
    return (arrival, hmax, snaps, ser_t, ser_q, ser_h, ser_vd, ser_vs, ser_vi, ser_vc, h, qx, qy, qcx, qcy, grp_t, rise,
            h_at0, qsx, qsy, ser_zv, arr_sub, clipmap, limmap)


def facek_exclude(shape, res_mask=None, inj_rc=(), src_rc=(), breach_faces=(), closed_faces=(), sea_mask=None,
                  cascade_cells=(), extra=None):
    """Cells that keep the box geometry (no tables): reservoir, both sides of breach faces and closed faces, the inflow
    cell, sources, sea, cascade cells (+ extra, for example the dam wall). All faces touching them use the plain cell
    formula, so the weir cap, the pool head and the Fread submergence apply unchanged."""
    ex = np.zeros(shape, bool)
    if res_mask is not None:
        ex |= np.asarray(res_mask, bool)
    if sea_mask is not None:
        ex |= np.asarray(sea_mask, bool)
    if extra is not None:
        ex |= np.asarray(extra, bool)
    for r, c in list(inj_rc) + list(src_rc) + [tuple(x) for x in np.asarray(cascade_cells).reshape(-1, 2)]:
        ex[int(r), int(c)] = True
    for f in list(breach_faces) + list(closed_faces):
        d_, i_, j_ = int(f[0]), int(f[1]), int(f[2])
        ex[i_, j_] = True
        ex[(i_, j_ - 1) if d_ == 0 else (i_ - 1, j_)] = True
    return ex


def facek_tables(z, dch, wch, wcx, wcy, active, z_pix, n_pix, exclude=None, dx=100.0, face_z="max"):
    """Sub-grid geometry tables from pixels (16 pixels of 25 m in a 100 m cell, order r * 4 + c).
    z_pix, n_pix: (ny, nx, 16) pixel elevations and Manning n (NaN elevation means the cell z).
    Pixel elevations: in cells where the model z is below the lowest pixel (a burned in channel or cut out water), the
    whole pixel column is shifted down by the difference (lowest pixel = z); in channel cells pixels are not below the
    bank z (below that is the sub-grid channel). A cell with a table has the bed zb = z - dch (channel) or the lowest
    pixel; water area a(eta) = max(w_ch * dx, sum of a_p * [eta > z_p]) above the bank, w_ch * dx in the channel;
    V(eta) = integral of a.
    Face: 4 strips of dx / 4 along the face line; the strip Manning n is the mean of the two pixels on both sides; the
    channel width w_c is taken off the lowest strips. face_z = "mean": strip elevation = mean of the two pixels (terrain
    linearly interpolated onto the face line, like a HEC-RAS face profile); this is what simulate() uses. "max": the
    higher of the two (the max(z) convention of local inertial schemes), kept and not used.
    Returns the dict that simulate() passes to the kernel."""
    z = np.asarray(z, np.float64)
    ny, nx = z.shape
    dch = np.asarray(dch, np.float64)
    wch = np.asarray(wch, np.float64)
    act = np.asarray(active, bool)
    on = act.copy() if exclude is None else act & ~np.asarray(exclude, bool)
    zp = np.asarray(z_pix, np.float64).reshape(ny, nx, 16).copy()
    with np.errstate(all="ignore"):
        on &= ~(z > np.nanmax(np.where(np.isfinite(zp), zp, -np.inf), axis=2) + 1e-6)   # artificially raised cell (wall)
    npx = np.asarray(n_pix, np.float64).reshape(ny, nx, 16).copy()
    bad = ~np.isfinite(zp)
    zp = np.where(bad, z[..., None], zp)
    npx = np.where(np.isfinite(npx) & (npx > 0), npx, 0.05)
    zmn = zp.min(axis=2)
    shift = np.where(z < zmn, zmn - z, 0.0)
    zp = zp - shift[..., None]
    chan = dch > 0
    zp = np.where(chan[..., None], np.maximum(zp, z[..., None]), zp)
    # cells without tables: pixels = flat bed z, n not used (their faces use the plain cell formula)
    zp = np.where(on[..., None], zp, z[..., None])
    zbn = np.where(chan, z - dch, zp.min(axis=2))
    zbn = np.where(on, zbn, z - dch)
    dout = z - zbn
    ap = dx * dx / 16.0
    ac = wch * dx
    e = np.sort(zp, axis=2) - zbn[..., None]
    K = FK_K
    bz = np.zeros((ny, nx, K))
    ba = np.zeros((ny, nx, K))
    bz[..., 1:] = np.maximum(e, 0.0)
    ba[..., 0] = np.where(chan, ac, 0.0)
    ba[..., 1:] = np.maximum(ac[..., None], ap * np.arange(1, 17)[None, None, :])
    bv = np.zeros((ny, nx, K))
    bv[..., 1:] = np.cumsum(ba[..., :-1] * np.diff(bz, axis=2), axis=2)
    zq = zp.reshape(ny, nx, 4, 4)
    nq = npx.reshape(ny, nx, 4, 4)
    w4 = dx / 4.0

    def strips(za, zb_, na, nb, wc, ok, bl, br):
        fz = np.maximum(za, zb_) if face_z == "max" else 0.5 * (za + zb_)
        fz = np.maximum(fz, np.maximum(bl, br)[..., None])   # a strip is not below the bed of either of its two cells
        fn = 0.5 * (na + nb)
        fw = np.full(fz.shape, w4)
        order = np.argsort(fz, axis=-1, kind="stable")
        rem = np.asarray(wc, np.float64).copy()
        for m in range(4):
            idx = order[..., m]
            wcur = np.take_along_axis(fw, idx[..., None], -1)[..., 0]
            take = np.minimum(wcur, rem)
            np.put_along_axis(fw, idx[..., None], (wcur - take)[..., None], -1)
            rem = rem - take
        fw = np.where(ok[..., None], fw, 0.0)
        return fz, fn, fw

    fx_on = np.zeros((ny, nx + 1), bool)
    fx_z = np.zeros((ny, nx + 1, 4))
    fx_n = np.zeros((ny, nx + 1, 4))
    fx_w = np.zeros((ny, nx + 1, 4))
    okx = on[:, :-1] & on[:, 1:]
    fz, fn, fw = strips(zq[:, :-1, :, 3], zq[:, 1:, :, 0], nq[:, :-1, :, 3], nq[:, 1:, :, 0],
                        np.asarray(wcx, np.float64)[:, 1:nx], okx, zbn[:, :-1], zbn[:, 1:])
    fx_on[:, 1:nx], fx_z[:, 1:nx], fx_n[:, 1:nx], fx_w[:, 1:nx] = okx, fz, fn, fw
    fy_on = np.zeros((ny + 1, nx), bool)
    fy_z = np.zeros((ny + 1, nx, 4))
    fy_n = np.zeros((ny + 1, nx, 4))
    fy_w = np.zeros((ny + 1, nx, 4))
    oky = on[:-1, :] & on[1:, :]
    fz, fn, fw = strips(zq[:-1, :, 3, :], zq[1:, :, 0, :], nq[:-1, :, 3, :], nq[1:, :, 0, :],
                        np.asarray(wcy, np.float64)[1:ny, :], oky, zbn[:-1, :], zbn[1:, :])
    fy_on[1:ny], fy_z[1:ny], fy_n[1:ny], fy_w[1:ny] = oky, fz, fn, fw
    return dict(tb_on=on, tb_z=bz, tb_a=ba, tb_v=bv, dout=dout, fx_on=fx_on, fx_z=fx_z, fx_n=fx_n, fx_w=fx_w,
                fy_on=fy_on, fy_z=fy_z, fy_n=fy_n, fy_w=fy_w, zb=zbn, z_pix=zp)


FK_KEYS = ("tb_on", "tb_z", "tb_a", "tb_v", "dout", "fx_on", "fx_z", "fx_n", "fx_w", "fy_on", "fy_z", "fy_n", "fy_w")


def facek_h0(h0, dch, wch, fk, dx=100.0, wet=0.05):
    """Initial state as depths above the new bed. A cell wet above the bank (> wet m) keeps its LEVEL eta (the water
    surface of the spin-up stays continuous with the neighbours; the volume under it follows the table). Other cells (dry
    above the bank, water only in the channel) keep their VOLUME: a dry cell stays dry (h' = 0) instead of being filled up
    to the mean elevation of the cell."""
    h0 = np.asarray(h0, np.float64)
    dch = np.asarray(dch, np.float64)
    out = h0.copy()
    A = dx * dx
    ac = np.asarray(wch, np.float64) * dx
    on = fk["tb_on"]
    for i, j in zip(*np.nonzero(on)):
        if h0[i, j] - dch[i, j] > wet:
            out[i, j] = h0[i, j] - dch[i, j] + fk["dout"][i, j]
        else:
            v = _cell_vol(h0[i, j], dch[i, j], ac[i, j], A)
            out[i, j] = _thinv(v, fk["tb_z"][i, j], fk["tb_a"][i, j], fk["tb_v"][i, j])
    return out


CAP_KEYS = ("cu_side", "cu_ptr", "cu_r", "cu_c", "cr_ptr", "cr_r", "cr_c", "cd_on", "cd_ptr", "cd_r", "cd_c")


def simulate(z, h0, nman, active, sea_mask, inj_rc, dx, t_start_h, hours, bp: BreachParams, face_k,
             dch=None, wch=None, wcx=None, wcy=None, n_ch=0.035,
             src_rc=(), src_q=(), qx0=None, qy0=None, qcx0=None, qcy0=None, tub=True, breach_faces=(),
             closed_faces=(), res_mask=None, cascade=None, snap_hours=None, wet_thresh=0.15, sea_level=0.3, alpha=0.5,
             series_dt_s=600.0, fr_max=1.0, fr_breach=1.0, rise_thresh=0.5, weir_cap=1.70):
    """Run one breach scenario with the facek model.

    Grid inputs, all (ny, nx) on a regular grid of cell size dx (m):
      z          ground elevation of a cell (the bank where the cell has a channel), m
      h0         initial depth above the bed z - dch, m (the spin-up state before the breach)
      nman       Manning n of the floodplain per cell
      active     cells the model computes on
      sea_mask   open boundary cells with a fixed level sea_level (m)
      dch, wch   sub-grid channel depth below z and width in the cell, m (0: no channel)
      wcx, wcy   channel width on the x faces (ny, nx + 1) and y faces (ny + 1, nx), m
      n_ch       Manning n of the channel
    face_k = (z_pix, n_pix[, extra[, face_z]]): elevations and Manning n of the 16 pixels of 25 m in every cell,
      arrays (ny, nx, 16) in the order r * 4 + c; extra marks more cells without tables; face_z = "mean" (default, as in
      all results) sets a face strip elevation to the mean of the two pixels across the face line.
    Reservoir and breach:
      bp            BreachParams: final width, formation time, bottom elevation, weir coefficient, start level,
                    level pool area and the flow through the dam before the breach
      tub           True: the reservoir is a level pool injected at inj_rc; False: a 2D basin on the grid (res_mask)
      breach_faces  faces (d, i, j[, share, kind]) that open; d = 0 for an x face, 1 for a y face
      closed_faces  faces (d, i, j) kept closed (the rest of the dam line)
      cascade       optional dams downstream that fail when the level at their sensor cells passes the crest
      src_rc, src_q tributary inflows (cells and m3/s)
      qx0, qy0, qcx0, qcy0  initial floodplain and channel unit flows from the spin-up
      weir_cap      weir coefficient of the cap on the opening faces (1.70 in all results); 0 switches the cap off
    Time: t_start_h and hours after the breach (h), snap_hours for depth snapshots, series_dt_s for the time series.
    Thresholds: wet_thresh (m) for the arrival of a dry cell, rise_thresh (m) for a cell wet before the breach.

    The weir cap takes its head from the approach basin and its tailwater from the downstream basin ("pool") for a 2D
    reservoir, from the neighbouring cells for a level pool, with Fread submergence. These are fixed.

    Returns (SimResult, h, qx, qy, qcx, qcy). SimResult depths are above z (the bank); series["arrival_rise_h"] gives,
    for cells wet at the breach, the first time the depth rose by rise_thresh above its depth at t = 0, and
    series["depth_at_breach_m"] the depth at t = 0. The returned h is the depth above the sub-grid bed (see facek_tables).
    """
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
                         mode="pool" if (weir_cap > 0.0 and not tub) else "local", active=active)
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
        float(bp.area_exp_m), float(bp.res_bed_m), float(fr_max), float(fr_breach), *chc, float(rise_thresh), float(weir_cap))
    zpix, npix = face_k[0], face_k[1]
    ex = facek_exclude((ny, nx), rm, inj_rc, src_rc, bf[:, :3], cf, sea_mask, cas_cells,
                       face_k[2] if len(face_k) > 2 else None)
    fk = facek_tables(args[0], dch, wch, wcx, wcy, active, zpix, npix, ex, float(dx),
                      face_k[3] if len(face_k) > 3 else "mean")
    args = list(args)
    args[3] = facek_h0(args[3], dch, wch, fk, float(dx))
    ny4 = lambda a: np.zeros(a.shape + (4,))
    # fixed kernel options: subm = 1 (Fread submergence); volume zones and sub-grid arrival diagnostics off
    out = _run_facek(*args, 1, *(fk[k] for k in FK_KEYS), ny4(qx), ny4(qy),
                     np.zeros((ny, nx), np.int64), 0, np.zeros((0, 0)), 0.01)[:18]
    arr, hmax, snaps, st, sq, sh, svd, svs, svi, svc, h, qx, qy, qcx, qcy, grp_t, rise, h_at0 = out
    ok = np.isfinite(st)
    res = SimResult(arr, hmax, snaps.astype(np.float16), snap_hours,
                    {"t_h": st[ok], "q_m3s": sq[ok], "h_res_m": sh[ok],
                     "vol_domain_m3": svd[ok], "vol_open_out_m3": svs[ok],
                     "vol_injected_m3": svi[ok], "vol_clip_m3": svc[ok], "cascade_fail_t_h": grp_t,
                     "arrival_rise_h": rise, "depth_at_breach_m": h_at0})
    return res, h, qx, qy, qcx, qcy
