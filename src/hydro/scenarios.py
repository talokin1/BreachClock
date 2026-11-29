"""Breach scenarios and ensemble members for one dam.

Concrete dams follow the FERC Engineering Guidelines (summarised in Wahl 1998, USBR DSO-98-004): F total instantaneous
failure (B = crest length, t_f 0.02 h), P half of the crest (0.1 h), M a few monoliths (0.25 L, 0.3 h). Embankments follow
Froehlich (2008, J. Hydraul. Eng. 134(12)) with the 95 % bounds of Wahl (2004, J. Hydraul. Eng. 130(5)): E central, Ef fast
edge (width x2.4 up to the crest length, time x0.38), Es slow edge (width x0.40, time x7.3). Start level: the DEM water
surface, plus the register's maximum level when known. Manning n x 0.7 / 1.0 / 1.4 on all roughness (Chow 1959).
The member with mode F (concrete) or E (embankment), level dem and n x 1.0 is the single scenario N of the EU batch.
The deadline uses the earliest arrival over all members.
"""
from __future__ import annotations

import math

G = 9.81

N_MULTS = (0.7, 1.0, 1.4)

CONCRETE = (("F", 1.0, 0.02, "total instantaneous failure (B = crest length L, t_f 0.02 h; FERC: arch, entire dam, t_f <= 0.1 h)"),
            ("P", 0.5, 0.10, "partial breach B = 0.5 L, t_f 0.1 h (FERC: gravity, several monoliths, <= 1/2 L, t_f 0.1 to 0.3 h)"),
            ("M", 0.25, 0.30, "a few monoliths B = 0.25 L, t_f 0.3 h (upper FERC t_f for gravity dams), slow edge"))

WAHL_B = (0.40, 2.4)

WAHL_T = (0.38, 7.3)

ROLE = {"F": "fastest (deadline)", "P": "intermediate", "M": "slow edge",
        "Ef": "fastest (deadline)", "E": "central", "Es": "slow edge"}



def froehlich08(V_m3, hb, k_o=1.3):
    """Froehlich (2008): mean breach width (m) and formation time (h). k_o = 1.3 for overtopping, 1.0 otherwise."""
    B = 0.27 * k_o * V_m3 ** 0.32 * hb ** 0.04
    tf = 63.2 * math.sqrt(V_m3 / (G * hb ** 2)) / 3600.0
    return B, tf



def levels(c):
    """Reservoir start levels: the DEM water surface, plus the maximum regulated level of a register when it is
    more than 0.5 m higher and not above the crest.
    """
    out = [("dem", float(c["h_full_m"]), "reservoir level from the DEM")]
    ml = c.get("max_level_m")
    if ml is not None and float(ml) > float(c["h_full_m"]) + 0.5:
        ce = c.get("crest_elev_m")
        if ce is None or float(ml) <= float(ce):
            out.append(("max", float(ml), "maximum regulated level from the register"))
    return out



def breach_modes(c):
    """[(mode, B, t_f, description, source)] by dam type: FERC F / P / M for concrete, Froehlich 2008 with the
    Wahl 2004 95 % bounds (Ef / E / Es) for embankments.
    """
    L = float(c["L_crest_m"])
    if c.get("kind") == "concrete":
        return [(m, f * L, tf, d, "FERC Engineering Guidelines (Wahl 1998, USBR DSO-98-004)") for m, f, tf, d in CONCRETE]
    B, tf = froehlich08(float(c["V_mcm"]) * 1e6, float(c["D_m"]))
    src = "Froehlich 2008; 95 % bounds: Wahl 2004 (table 1, Froehlich 1995a)"
    return [("Ef", min(B * WAHL_B[1], L) if L > 0 else B * WAHL_B[1], tf * WAHL_T[0],
             f"Froehlich 2008 x{WAHL_B[1]} width, x{WAHL_T[0]} time (fast 95 % edge)", src),
            ("E", B, tf, f"Froehlich 2008 overtopping: B = {B:.0f} m, t_f = {tf:.2f} h", src),
            ("Es", B * WAHL_B[0], tf * WAHL_T[1], f"Froehlich 2008 x{WAHL_B[0]} width, x{WAHL_T[1]} time (slow 95 % edge)", src)]



def build_members(dam_cfg):
    """Ensemble members of one dam: breach mode x start level x Manning multiplier (0.7 / 1.0 / 1.4).
    dam_cfg keys: kind, L_crest_m, D_m, V_mcm, h_full_m, z_toe_m, A_km2, q_base_m3s, area_exp_m, optional
    max_level_m, crest_elev_m, c_weir, n_mults. Each member is a dict with label, mode, level, n_mult, role, desc, the
    BreachParams keywords in bp, and source. n_mult is applied by the caller to all roughness (apply_n_mult).
    """
    c = dam_cfg
    base = dict(area_res_km2=float(c["A_km2"]), q_base_m3s=float(c["q_base_m3s"]), area_exp_m=float(c["area_exp_m"]),
                res_bed_m=float(c["z_toe_m"]), c_weir=float(c.get("c_weir", 1.7)))
    out = []
    for mode, B, tf, d, src in breach_modes(c):
        for lv, h0, ldesc in levels(c):
            for nm in c.get("n_mults", N_MULTS):
                bp = dict(base, h_res0_m=h0, b_final_m=float(B), z_breach_m=float(c["z_toe_m"]), t_form_h=float(tf))
                out.append({"label": f"{mode}_{lv}_n{nm:.1f}", "mode": mode, "level": lv, "n_mult": float(nm),
                            "role": ROLE[mode], "desc": f"{d}; {ldesc} {h0:.1f} m; Manning x{nm:g}", "bp": bp, "source": src})
    return out



def apply_n_mult(nman, n_pix=None, n_ch=None, n_mult=1.0):
    """A member's Manning multiplier applied to all roughness: (nman k, n_pix k, n_ch k); None stays None."""
    k = float(n_mult)
    return (nman * k, None if n_pix is None else n_pix * k, None if n_ch is None else n_ch * k)
