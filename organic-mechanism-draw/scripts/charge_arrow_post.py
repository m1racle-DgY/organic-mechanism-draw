#!/usr/bin/env python3
"""Preventive post-processor (v3) for reaction-draw:
For every negatively charged 2e- arrow-source atom (with CircleMinus):
  1. Remove redundant LonePair dots (keep lone pairs ONLY on neutral atoms).
  2. Read exact target semantics (atom vs bond midpoint) from .state.json.
  3. Account for double/triple bond parallel-line thickness (+1.6 pt) in obstacle checks.
  4. Jointly optimize (CircleMinus seat, launch T, landing H, arc angle):
     - First try the original CircleMinus seat.
     - If blocked, awkward (|ang| > 110 deg), or poorly aimed (aim_err > 18 deg),
       automatically relocate CircleMinus to an open, collision-free seat around
       its own atom (updating BOTH CDXML and SVG!) so the arrow never crosses a bond.
  5. Enforce HARD arrowhead aiming constraint (aim_err <= 22 deg) and full
     shaft + arrowhead clearance, then synchronize CDXML, SVG, and 300-DPI PNG.
"""
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from playwright.sync_api import sync_playwright

NUM = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?', re.I)
CIRCLE_R = 3.7


def _nums(s):
    return [float(v) for v in NUM.findall(s or '')]


def _fmt(vals):
    return ' '.join(f'{v:.2f}' for v in vals)


def _seg_dist(p, a, b):
    px, py = p
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _bond_dist(p, a, b, order=1):
    """Exact geometric distance from point p to a single, double, or triple bond.
    Accounts for parallel offset lines along the bond interior without falsely
    shrinking clearance behind atom vertices."""
    d = _seg_dist(p, a, b)
    if order < 2:
        return d
    dx, dy = b[0] - a[0], b[1] - a[1]
    blen = math.hypot(dx, dy)
    if blen < 1e-6:
        return d
    ux, uy = dx / blen, dy / blen
    nx, ny = -uy, ux
    trim = min(1.4, blen * 0.12)
    a_in = (a[0] + ux * trim, a[1] + uy * trim)
    b_in = (b[0] - ux * trim, b[1] - uy * trim)
    off = 1.35 if order == 2 else 1.85
    for sgn in (1.0, -1.0):
        pa = (a_in[0] + nx * sgn * off, a_in[1] + ny * sgn * off)
        pb = (b_in[0] + nx * sgn * off, b_in[1] + ny * sgn * off)
        d = min(d, _seg_dist(p, pa, pb))
    return d


def _box_dist(p, box):
    px, py = p
    x0, y0, x1, y1 = box
    dx = max(x0 - px, 0.0, px - x1)
    dy = max(y0 - py, 0.0, py - y1)
    return math.hypot(dx, dy)


def _angle_deg(v1, v2):
    l1 = math.hypot(*v1) or 1.0
    l2 = math.hypot(*v2) or 1.0
    c = (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _arc_from_chord_angle(T, H, ang_deg):
    """Build circular arc from T to H with signed CDXML AngularSize ang_deg.
    CDXML AngularSize > 0 => CCW on screen (y down => delta_screen < 0).
    Returns (center, R, theta_T, delta_screen, pts, head_tangent).
    """
    delta_screen = -math.radians(ang_deg)
    tx, ty = T
    hx, hy = H
    mx, my = (tx + hx) / 2.0, (ty + hy) / 2.0
    dx, dy = hx - tx, hy - ty
    chord = math.hypot(dx, dy)
    if chord < 1e-6 or abs(delta_screen) < 1e-4 or abs(delta_screen) > 2 * math.pi - 0.1:
        return None
    half = abs(delta_screen) / 2.0
    R = (chord / 2.0) / math.sin(half)
    h_off = (chord / 2.0) / math.tan(half)
    if delta_screen > 0:
        nx, ny = -dy / chord, dx / chord
    else:
        nx, ny = dy / chord, -dx / chord
    if abs(delta_screen) > math.pi:
        nx, ny = -nx, -ny
        h_off = -h_off
    cx = mx + nx * h_off
    cy = my + ny * h_off
    th_t = math.atan2(ty - cy, tx - cx)
    th_h = th_t + delta_screen
    pts = []
    n_steps = 32
    for k in range(n_steps + 1):
        th = th_t + delta_screen * (k / n_steps)
        pts.append((cx + R * math.cos(th), cy + R * math.sin(th)))
    if delta_screen > 0:
        ht = (-math.sin(th_h), math.cos(th_h))
    else:
        ht = (math.sin(th_h), -math.cos(th_h))
    return (cx, cy), R, th_t, delta_screen, pts, ht


def _fit_affine(pairs):
    n = len(pairs)
    mx = sum(p[0] for p in pairs) / n
    my = sum(p[1] for p in pairs) / n
    sxx = sum((p[0] - mx) ** 2 for p in pairs)
    a = sum((p[0] - mx) * (p[1] - my) for p in pairs) / sxx if sxx > 1e-9 else 1.0
    return a, my - a * mx


def _path_bbox(d_str):
    vals = _nums(d_str)
    if len(vals) < 2:
        return None
    xs, ys = vals[0::2], vals[1::2]
    return (min(xs), min(ys), max(xs), max(ys))


def _translate_subpath(sp, dx, dy):
    """Translate all x,y coordinate pairs in a simple M/L/Z polygon subpath."""
    out = []
    tokens = re.findall(r'[MLZmlz]|[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?', sp)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ('M', 'L'):
            x = float(tokens[i + 1]) + dx
            y = float(tokens[i + 2]) + dy
            out.append(f'{tok}{x:.2f} {y:.2f}')
            i += 3
        elif tok in ('Z', 'z'):
            out.append('Z')
            i += 1
        else:
            # Implicit pair after M/L
            x = float(tok) + dx
            y = float(tokens[i + 1]) + dy
            out.append(f' {x:.2f} {y:.2f}')
            i += 2
    return ''.join(out)


def _render_svg_to_png(svg_text, png_path, dpi=300):
    m_vb = re.search(r'viewBox="\s*([-\d.eE]+)[ ,]+([-\d.eE]+)[ ,]+([\d.eE]+)[ ,]+([\d.eE]+)\s*"', svg_text)
    m_w = re.search(r'<svg[^>]*?\bwidth="([\d.]+)pt"', svg_text)
    vw, vh = float(m_vb.group(3)), float(m_vb.group(4))
    w_pt = float(m_w.group(1))
    px_w = max(100, int(round(w_pt * dpi / 72.0)))
    px_h = max(100, int(round(px_w * vh / vw)))
    html = (
        '<!DOCTYPE html><html><body style="margin:0;padding:0;background:#ffffff;overflow:hidden;">'
        + svg_text
        + '</body></html>'
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox', '--disable-lcd-text'])
        page = browser.new_page(viewport={'width': px_w, 'height': px_h}, device_scale_factor=1)
        page.set_content(html)
        page.evaluate(f'''() => {{
            const s = document.querySelector("svg");
            s.style.width = "{px_w}px";
            s.style.height = "{px_h}px";
            s.style.display = "block";
        }}''')
        page.locator('svg').screenshot(path=str(png_path))
        browser.close()


def _atom_landing_candidates(center, label_box, attached_bond_dirs):
    ax, ay = center
    cands = []
    for deg in range(0, 360, 15):
        rad = math.radians(deg)
        ux, uy = math.cos(rad), math.sin(rad)
        if any(_angle_deg((ux, uy), bd) < 25.0 for bd in attached_bond_dirs):
            continue
        if label_box is not None:
            r = 3.0
            while r < 14.0:
                px, py = ax + ux * r, ay + uy * r
                if _box_dist((px, py), label_box) >= 2.0:
                    break
                r += 0.4
            cands.append((ax + ux * r, ay + uy * r))
        else:
            cands.append((ax + ux * 2.9, ay + uy * 2.9))
            cands.append((ax + ux * 3.5, ay + uy * 3.5))
    return cands


def _bond_landing_candidates(p1, p2, bond_order=1):
    mx, my = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    blen = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / blen, dx / blen
    off_n = 3.0 if bond_order == 1 else 4.2
    cands = []
    for side in (1.0, -1.0):
        for off_along in (0.0, 0.12, -0.12):
            bx = mx + dx * off_along
            by = my + dy * off_along
            cands.append(((bx + nx * side * off_n, by + ny * side * off_n), (bx, by)))
    return cands


def _seat_min_clear(nid, cand, label_boxes, bonds, other_circles, other_arrow_pts):
    """Minimum surface clearance (pt) from a CircleMinus circle centered at cand to all obstacles."""
    mc = 1e9
    for b1, b2, p1, p2, order in bonds:
        mc = min(mc, _bond_dist(cand, p1, p2, order) - CIRCLE_R)
    for lnid, box in label_boxes.items():
        pad = 0.2 if lnid == nid else 0.6
        mc = min(mc, _box_dist(cand, box) - CIRCLE_R - pad)
    for cnid, cpos, crad in other_circles:
        if cnid == nid:
            continue
        mc = min(mc, math.dist(cand, cpos) - CIRCLE_R - crad)
    for opt in other_arrow_pts:
        mc = min(mc, math.dist(cand, opt) - CIRCLE_R)
    return mc


def _charge_seat_candidates(nid, apos, orig_ch_pos, label_boxes, bonds, other_circles, other_arrow_pts):
    """Generate clean, collision-free candidate seats for CircleMinus around atom nid."""
    seats = [orig_ch_pos]
    ax, ay = apos
    own_box = label_boxes.get(nid)
    for deg in range(0, 360, 20):
        rad = math.radians(deg)
        ux, uy = math.cos(rad), math.sin(rad)
        if own_box is not None:
            r = 5.0
            while r < 16.0:
                px, py = ax + ux * r, ay + uy * r
                if _box_dist((px, py), own_box) >= CIRCLE_R + 1.4:
                    break
                r += 0.4
            cand_list = [(ax + ux * r, ay + uy * r)]
        else:
            cand_list = [(ax + ux * 6.2, ay + uy * 6.2), (ax + ux * 7.2, ay + uy * 7.2)]

        for cand in cand_list:
            if _seat_min_clear(nid, cand, label_boxes, bonds, other_circles, other_arrow_pts) >= 1.3:
                seats.append(cand)
                break
    return seats


def apply_charge_arrows(in_dir, out_dir, dpi=300):
    in_dir = Path(in_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cdxml_raw = (in_dir / 'figure.cdxml').read_text(encoding='utf-8')
    svg_raw = (in_dir / 'figure.svg').read_text(encoding='utf-8')
    state = json.loads((in_dir / '.state.json').read_text(encoding='utf-8'))

    at = cdxml_raw.find('<CDXML')
    head = cdxml_raw[:at]
    root = ET.fromstring(cdxml_raw[at:])

    nodes_by_id = {}
    node_pos = {}
    for n in root.iter('n'):
        nid = n.get('id')
        pts = _nums(n.get('p'))
        if nid and len(pts) >= 2:
            nodes_by_id[nid] = n
            node_pos[nid] = (pts[0], pts[1])

    bonds = []
    bond_order_map = {}
    node_bond_dirs = {nid: [] for nid in node_pos}
    for b in root.iter('b'):
        if b.get('Visible') == 'no':
            continue
        b1, b2 = b.get('B'), b.get('E')
        p1, p2 = node_pos.get(b1), node_pos.get(b2)
        try:
            order = int(float(b.get('Order') or 1))
        except ValueError:
            order = 1
        if p1 and p2:
            bonds.append((b1, b2, p1, p2, order))
            bond_order_map[frozenset((b1, b2))] = order
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            l = math.hypot(dx, dy) or 1.0
            node_bond_dirs[b1].append((dx / l, dy / l))
            node_bond_dirs[b2].append((-dx / l, -dy / l))

    label_boxes = {}
    for n in root.iter('n'):
        t = n.find('t')
        if t is not None:
            bb = _nums(t.get('BoundingBox'))
            if len(bb) == 4:
                x0, y0, x1, y1 = min(bb[0], bb[2]), min(bb[1], bb[3]), max(bb[0], bb[2]), max(bb[1], bb[3])
                label_boxes[n.get('id')] = (x0, y0, x1, y1)

    parent_map = {c: p for p in root.iter() for c in p}
    minus_by_node = {}
    lone_pairs = []
    other_circles = []
    for g in list(root.iter('graphic')):
        st = g.get('SymbolType')
        bb = _nums(g.get('BoundingBox'))
        if len(bb) < 4:
            continue
        if st == 'CircleMinus':
            cx, cy = bb[0], bb[1]
            rep_el = g.find('represent')
            obj = rep_el.get('object') if rep_el is not None else None
            if obj:
                minus_by_node[obj] = (g, (cx, cy))
            other_circles.append([obj, (cx, cy), CIRCLE_R])
        elif st == 'LonePair':
            lx, ly = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
            lone_pairs.append((g, (lx, ly)))
        elif st == 'CirclePlus':
            other_circles.append([None, (bb[0], bb[1]), CIRCLE_R])

    curved_arrows = [a for a in root.iter('arrow') if a.get('AngularSize')]

    rep = state['report']
    m_scale = re.search(r'<g transform="scale\(([\d.eE+-]+)\)"', svg_raw)
    svg_scale = float(m_scale.group(1)) if m_scale else 1.0

    rep_atoms = rep['atoms']
    rep_atom_pts = [(a['x_pt'], a['y_pt']) for a in rep_atoms.values() if 'x_pt' in a]
    rx_min = min(p[0] for p in rep_atom_pts)
    ry_min = min(p[1] for p in rep_atom_pts)
    cx_min = min(p[0] for p in node_pos.values())
    cy_min = min(p[1] for p in node_pos.values())
    dx0, dy0 = cx_min - rx_min, cy_min - ry_min
    pairs_x, pairs_y = [], []
    for rp in rep_atom_pts:
        best = min(node_pos.values(), key=lambda cp: math.hypot(cp[0] - (rp[0] + dx0), cp[1] - (rp[1] + dy0)))
        if math.hypot(best[0] - (rp[0] + dx0), best[1] - (rp[1] + dy0)) < 2.0:
            pairs_x.append((best[0], rp[0]))
            pairs_y.append((best[1], rp[1]))
    ax, bx = _fit_affine(pairs_x)
    ay, by = _fit_affine(pairs_y)
    rep_to_cdx = lambda p: ((p[0] - bx) / ax, (p[1] - by) / ay)
    cdx_to_svg_u = lambda p: ((ax * p[0] + bx) / svg_scale, (ay * p[1] + by) / svg_scale)

    ref_to_nid = {}
    for ref, ainfo in rep_atoms.items():
        if 'x_pt' not in ainfo:
            continue
        cp = rep_to_cdx((ainfo['x_pt'], ainfo['y_pt']))
        best_nid = min(node_pos, key=lambda k: math.dist(node_pos[k], cp))
        if math.dist(node_pos[best_nid], cp) < 2.0:
            ref_to_nid[ref] = best_nid

    arrow_meta = {}
    arrow_from_nid = {}
    resolved = state.get('resolved') or {}
    for pan in resolved.get('panels') or []:
        pid = pan.get('id')
        for ar in (pan.get('curved') or pan.get('arrows') or []):
            aid = ar.get('id')
            frm = ar.get('from')
            if isinstance(frm, dict) and frm.get('kind') == 'atom' and len(frm.get('refs') or []) == 1:
                fr0 = frm['refs'][0] if '.' in frm['refs'][0] else f'{pid}.{frm["refs"][0]}'
                if fr0 in ref_to_nid:
                    arrow_from_nid[aid] = ref_to_nid[fr0]
            elif isinstance(frm, str) and not any(sep in frm for sep in ('-', '=', '#', '~')):
                fr0 = frm if '.' in frm else f'{pid}.{frm}'
                if fr0 in ref_to_nid:
                    arrow_from_nid[aid] = ref_to_nid[fr0]

            to = ar.get('to')
            if isinstance(to, dict):
                kind = to.get('kind')
                refs = to.get('refs') or []
                if kind == 'atom' and len(refs) == 1:
                    r0 = refs[0] if '.' in refs[0] else f'{pid}.{refs[0]}'
                    if r0 in ref_to_nid:
                        arrow_meta[aid] = ('atom', ref_to_nid[r0])
                elif kind == 'bond' and len(refs) == 2:
                    r0 = refs[0] if '.' in refs[0] else f'{pid}.{refs[0]}'
                    r1 = refs[1] if '.' in refs[1] else f'{pid}.{refs[1]}'
                    if r0 in ref_to_nid and r1 in ref_to_nid:
                        arrow_meta[aid] = ('bond', (ref_to_nid[r0], ref_to_nid[r1]))
            elif isinstance(to, str):
                if any(sep in to for sep in ('-', '=', '#', '~')):
                    sp, bond_s = to.split(':', 1)
                    m1, m2 = re.split(r'[-=#~]', bond_s, 1)
                    r0, r1 = f'{pid}.{sp}:{m1}', f'{pid}.{sp}:{m2}'
                    if r0 in ref_to_nid and r1 in ref_to_nid:
                        arrow_meta[aid] = ('bond', (ref_to_nid[r0], ref_to_nid[r1]))
                else:
                    r0 = to if '.' in to else f'{pid}.{to}'
                    if r0 in ref_to_nid:
                        arrow_meta[aid] = ('atom', ref_to_nid[r0])
            elif isinstance(to, list) and len(to) == 2:
                frm_s = frm if isinstance(frm, str) else ''
                other = to[1] if to[0] == frm_s else to[0]
                r0 = other if '.' in other else f'{pid}.{other}'
                if r0 in ref_to_nid:
                    arrow_meta[aid] = ('atom', ref_to_nid[r0])

    cdx_arrow_to_aid = {}
    for a in curved_arrows:
        aT = tuple(_nums(a.get('Tail3D'))[:2])
        aH = tuple(_nums(a.get('Head3D'))[:2])
        best_aid, best_d = None, 1e9
        for rc in rep.get('curved') or []:
            if not rc.get('start_pt') or not rc.get('end_pt'):
                continue
            rT = rep_to_cdx(rc['start_pt'])
            rH = rep_to_cdx(rc['end_pt'])
            d = math.dist(aT, rT) + math.dist(aH, rH)
            if d < best_d:
                best_d = d
                best_aid = rc.get('id')
        if best_aid and best_d < 8.0:
            cdx_arrow_to_aid[a.get('id')] = best_aid

    removed_lp_svg_centers = []
    moved_charges_svg = []  # (old_center_u, new_center_u)
    rerouted_arrows = []
    audit_issues = []

    def evaluate_from_seat(nid, ch_pos, landing_cands, target_info, other_arrow_pts, seat_moved=False):
        R_LAUNCH = 5.2
        best_score = (1e9, 1e9, 1e9)
        best_arc = None
        cand_angles = []
        for mag in (25, 40, 55, 70, 85, 100, 115, 130, 145, 165, 185):
            cand_angles.append(mag)
            cand_angles.append(-mag)

        for H_cand, aim_center, exempt_nodes in landing_cands:
            for ang in cand_angles:
                T = ch_pos
                ok_t = True
                for _ in range(3):
                    res0 = _arc_from_chord_angle(T, H_cand, ang)
                    if not res0:
                        ok_t = False
                        break
                    pts0 = res0[4]
                    vx, vy = pts0[1][0] - pts0[0][0], pts0[1][1] - pts0[0][1]
                    vl = math.hypot(vx, vy) or 1.0
                    T = (ch_pos[0] + R_LAUNCH * vx / vl, ch_pos[1] + R_LAUNCH * vy / vl)
                if not ok_t:
                    continue
                res = _arc_from_chord_angle(T, H_cand, ang)
                if not res:
                    continue
                C, R, th_t, delta_s, pts, ht = res

                to_target = (aim_center[0] - H_cand[0], aim_center[1] - H_cand[1])
                aim_err = _angle_deg(ht, to_target)
                if aim_err > 24.0:
                    continue

                tail_vec = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
                ch_out = (T[0] - ch_pos[0], T[1] - ch_pos[1])
                if _angle_deg(tail_vec, ch_out) > 45.0:
                    continue

                chord = math.dist(T, H_cand)
                arc_len = R * abs(delta_s)
                if chord < 4.5 or arc_len > max(58.0, 2.8 * chord):
                    continue

                nx_h, ny_h = -ht[1], ht[0]
                head_pts = [
                    H_cand,
                    (H_cand[0] - ht[0] * 4.2 + nx_h * 1.6, H_cand[1] - ht[1] * 4.2 + ny_h * 1.6),
                    (H_cand[0] - ht[0] * 4.2 - nx_h * 1.6, H_cand[1] - ht[1] * 4.2 - ny_h * 1.6),
                ]

                min_clear = 1e9
                for idx_p, pt in enumerate(pts[1:-1]):
                    for b1, b2, p1, p2, order in bonds:
                        d = _bond_dist(pt, p1, p2, order)
                        if target_info[0] == 'bond' and {b1, b2} == set(target_info[1]) and math.dist(pt, aim_center) < 5.2:
                            continue
                        if target_info[0] == 'atom' and target_info[1] in (b1, b2) and math.dist(pt, H_cand) < 2.2:
                            continue
                        min_clear = min(min_clear, d)
                    for lnid, box in label_boxes.items():
                        if lnid in exempt_nodes and math.dist(pt, H_cand) < 2.5:
                            continue
                        min_clear = min(min_clear, _box_dist(pt, box))
                    for cnid, cpos, crad in other_circles:
                        pos_use = ch_pos if cnid == nid else cpos
                        d = math.dist(pt, pos_use) - crad
                        if cnid == nid and idx_p <= 1:
                            continue
                        min_clear = min(min_clear, d)
                    for opt in other_arrow_pts:
                        min_clear = min(min_clear, math.dist(pt, opt))

                for hp in head_pts:
                    for b1, b2, p1, p2, order in bonds:
                        if target_info[0] == 'bond' and {b1, b2} == set(target_info[1]):
                            continue
                        min_clear = min(min_clear, _bond_dist(hp, p1, p2, order))
                    for lnid, box in label_boxes.items():
                        if lnid in exempt_nodes:
                            continue
                        min_clear = min(min_clear, _box_dist(hp, box))

                seat_clear = _seat_min_clear(nid, ch_pos, label_boxes, bonds, other_circles, other_arrow_pts)
                coll_pen = max(0.0, 2.5 - min_clear) * 140.0 + max(0.0, 1.3 - seat_clear) * 260.0
                aim_pen = max(0.0, aim_err - 10.0) * 2.0
                curve_pen = abs(abs(ang) - 65.0) * 0.14 + (arc_len / max(chord, 1.0)) * 3.0 + (1.5 if seat_moved else 0.0)
                score = (round(coll_pen, 1), round(aim_pen, 1), round(curve_pen, 2))
                if score < best_score:
                    best_score = score
                    best_arc = (ch_pos, T, H_cand, C, R, ang, delta_s, pts, min_clear, aim_err)
        return best_score, best_arc

    for nid, (g_minus, orig_ch_pos) in minus_by_node.items():
        apos = node_pos.get(nid)
        if not apos:
            continue
        near_lps = [(g_lp, lp_pos) for g_lp, lp_pos in lone_pairs if math.dist(apos, lp_pos) < 10.5]
        if not near_lps:
            continue
        g_lp, lp_pos = min(near_lps, key=lambda x: math.dist(apos, x[1]))

        near_arrs = [
            a for a in curved_arrows
            if arrow_from_nid.get(cdx_arrow_to_aid.get(a.get('id'))) == nid
        ]
        if not near_arrs:
            near_arrs = [
                a for a in curved_arrows
                if min(math.dist(_nums(a.get('Tail3D'))[:2], lp_pos), math.dist(_nums(a.get('Tail3D'))[:2], apos)) < 9.5
            ]
        if not near_arrs:
            # Even without a matched arrow, remove redundant LonePair on a negatively charged atom
            parent_map[g_lp].remove(g_lp)
            lone_pairs.remove((g_lp, lp_pos))
            removed_lp_svg_centers.append(cdx_to_svg_u(lp_pos))
            continue
        arr = near_arrs[0]
        aid = cdx_arrow_to_aid.get(arr.get('id'))
        old_T = tuple(_nums(arr.get('Tail3D'))[:2])
        old_H = tuple(_nums(arr.get('Head3D'))[:2])

        target_info = arrow_meta.get(aid)
        if target_info is None:
            near_n = min(node_pos, key=lambda k: math.dist(node_pos[k], old_H))
            dn = math.dist(node_pos[near_n], old_H)
            near_b = min(bonds, key=lambda b: math.dist(((b[2][0]+b[3][0])/2, (b[2][1]+b[3][1])/2), old_H))
            db = math.dist(((near_b[2][0]+near_b[3][0])/2, (near_b[2][1]+near_b[3][1])/2), old_H)
            if db + 1.0 < dn and (near_b[0] == nid or near_b[1] == nid):
                target_info = ('bond', (near_b[0], near_b[1]))
            else:
                target_info = ('atom', near_n)

        # Remove the LonePair graphic
        parent_map[g_lp].remove(g_lp)
        lone_pairs.remove((g_lp, lp_pos))
        removed_lp_svg_centers.append(cdx_to_svg_u(lp_pos))

        other_arrow_pts = []
        for oa in curved_arrows:
            if oa is arr:
                continue
            oT = tuple(_nums(oa.get('Tail3D'))[:2])
            oH = tuple(_nums(oa.get('Head3D'))[:2])
            oang = float(oa.get('AngularSize'))
            res = _arc_from_chord_angle(oT, oH, oang)
            if res:
                other_arrow_pts.extend(res[4])

        landing_cands = []
        if target_info[0] == 'atom':
            tnid = target_info[1]
            tpos = node_pos[tnid]
            tbox = label_boxes.get(tnid)
            for h_pt in _atom_landing_candidates(tpos, tbox, node_bond_dirs.get(tnid, [])):
                landing_cands.append((h_pt, tpos, {tnid}))
            landing_cands.append((old_H, tpos, {tnid}))
        else:
            b1, b2 = target_info[1]
            p1, p2 = node_pos[b1], node_pos[b2]
            bo = bond_order_map.get(frozenset((b1, b2)), 1)
            for h_pt, bmid in _bond_landing_candidates(p1, p2, bo):
                landing_cands.append((h_pt, bmid, {b1, b2}))

        # Step 1: Try original CircleMinus seat first
        orig_seat_clear = _seat_min_clear(nid, orig_ch_pos, label_boxes, bonds, other_circles, other_arrow_pts)
        best_score, best_arc = evaluate_from_seat(nid, orig_ch_pos, landing_cands, target_info, other_arrow_pts, seat_moved=False)

        # Step 2: If original seat collides, or arc is blocked/awkward (>110 deg)/high aim error (>16 deg), search open seats!
        need_relocate = (
            orig_seat_clear < 1.2
            or best_arc is None
            or best_arc[8] < 2.35
            or best_arc[9] > 16.0
            or abs(best_arc[5]) > 110.0
        )
        if need_relocate:
            seats = _charge_seat_candidates(nid, apos, orig_ch_pos, label_boxes, bonds, other_circles, other_arrow_pts)
            for seat in seats[1:]:
                sc, arc = evaluate_from_seat(nid, seat, landing_cands, target_info, other_arrow_pts, seat_moved=True)
                if arc is not None and sc < best_score:
                    best_score, best_arc = sc, arc

        if best_arc is None:
            audit_issues.append(f'arrow {aid or arr.get("id")}: no valid zero-collision aimed arc found')
            continue

        chosen_ch_pos, T, H, C, R, ang, delta_s, pts, min_clear, aim_err = best_arc
        moved = math.dist(chosen_ch_pos, orig_ch_pos) > 0.2
        if moved:
            # Update CDXML CircleMinus BoundingBox ("cx cy (cx - 7.5) cy")
            bb = _nums(g_minus.get('BoundingBox'))
            dx_c = chosen_ch_pos[0] - orig_ch_pos[0]
            dy_c = chosen_ch_pos[1] - orig_ch_pos[1]
            g_minus.set('BoundingBox', _fmt((bb[0] + dx_c, bb[1] + dy_c, bb[2] + dx_c, bb[3] + dy_c)))
            for oc in other_circles:
                if oc[0] == nid:
                    oc[1] = chosen_ch_pos
            moved_charges_svg.append((cdx_to_svg_u(orig_ch_pos), cdx_to_svg_u(chosen_ch_pos)))

        status_tag = 'OK' if (min_clear >= 2.0 and aim_err <= 22.0) else 'WARN'
        mv_s = ' [charge-relocated]' if moved else ''
        print(f"  [{status_tag}] {aid or arr.get('id')} ({target_info[0]}): ang={ang:+.0f}deg, aim_err={aim_err:.1f}deg, min_clear={min_clear:.2f}pt{mv_s}")
        if min_clear < 1.9 or aim_err > 22.0:
            audit_issues.append(f'{aid or arr.get("id")}: min_clear={min_clear:.2f}pt, aim_err={aim_err:.1f}deg')

        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        arr.set('Tail3D', f'{T[0]:.2f} {T[1]:.2f} 0')
        arr.set('Head3D', f'{H[0]:.2f} {H[1]:.2f} 0')
        arr.set('Center3D', f'{C[0]:.2f} {C[1]:.2f} 0')
        arr.set('MajorAxisEnd3D', f'{C[0] + R:.2f} {C[1]:.2f} 0')
        arr.set('MinorAxisEnd3D', f'{C[0]:.2f} {C[1] + R:.2f} 0')
        arr.set('AngularSize', f'{ang:.1f}')
        arr.set('BoundingBox', _fmt((min(xs) - 1.5, min(ys) - 1.5, max(xs) + 1.5, max(ys) + 1.5)))
        if 'Octet' in arr.attrib:
            del arr.attrib['Octet']

        rerouted_arrows.append((aid, old_T, old_H, T, H, C, R, delta_s))

    # Write updated CDXML
    (out_dir / 'figure.cdxml').write_text(head + ET.tostring(root, encoding='unicode'), encoding='utf-8')

    # Update SVG: remove lone-pair dots, translate any relocated CircleMinus, replace curved arrows
    ET.register_namespace('', 'http://www.w3.org/2000/svg')
    svg_root = ET.fromstring(svg_raw)
    SVG_NS = '{http://www.w3.org/2000/svg}'
    main_g = next((g for g in svg_root.iter(f'{SVG_NS}g') if (g.get('transform') or '').startswith('scale(')), svg_root)

    # 1. Remove lone-pair dots & translate moved CircleMinus rings+bars inside data-role="mark"
    lp_radius_u = 4.2 / svg_scale
    ch_radius_u = 5.2 / svg_scale
    for p_elem in list(main_g.findall(f'{SVG_NS}path')):
        if p_elem.get('data-role') not in ('mark', None):
            continue
        d = p_elem.get('d') or ''
        subpaths = [sp + 'Z' for sp in d.split('Z') if sp.strip()]
        if not subpaths:
            continue
        kept = []
        changed = False
        for sp in subpaths:
            bb = _path_bbox(sp)
            if bb is None:
                kept.append(sp)
                continue
            w, h = bb[2] - bb[0], bb[3] - bb[1]
            cx, cy = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
            is_dot = (w < 3.0 / svg_scale and h < 3.0 / svg_scale and
                      any(math.hypot(cx - lx, cy - ly) < lp_radius_u for lx, ly in removed_lp_svg_centers))
            if is_dot:
                changed = True
                continue
            # Check if this subpath belongs to a relocated CircleMinus (all coords inside old CircleMinus radius)
            moved_sp = False
            for old_cu, new_cu in moved_charges_svg:
                if (max(abs(bb[0] - old_cu[0]), abs(bb[2] - old_cu[0])) < ch_radius_u and
                        max(abs(bb[1] - old_cu[1]), abs(bb[3] - old_cu[1])) < ch_radius_u):
                    kept.append(_translate_subpath(sp, new_cu[0] - old_cu[0], new_cu[1] - old_cu[1]))
                    changed = True
                    moved_sp = True
                    break
            if not moved_sp:
                kept.append(sp)
        if changed:
            if kept:
                p_elem.set('d', ''.join(kept))
            else:
                main_g.remove(p_elem)

    # 2. Replace re-routed curved arrows in SVG
    curved_elems = [
        p for p in main_g.findall(f'{SVG_NS}path')
        if p.get('data-role') == 'arrow' and not (p.get('data-id') or '').startswith('R')
    ]
    for aid, old_T, old_H, new_T, new_H, C, R, delta_s in rerouted_arrows:
        best_p = next((p for p in curved_elems if aid and p.get('data-id') == aid), None)
        if best_p is None:
            old_Tu = cdx_to_svg_u(old_T)
            old_Hu = cdx_to_svg_u(old_H)
            best_d = 1e9
            for p_elem in curved_elems:
                vals = _nums(p_elem.get('d'))
                if len(vals) < 6:
                    continue
                pts_u = list(zip(vals[0::2], vals[1::2]))
                d_t = min(math.hypot(x - old_Tu[0], y - old_Tu[1]) for x, y in pts_u)
                d_h = min(math.hypot(x - old_Hu[0], y - old_Hu[1]) for x, y in pts_u)
                if d_t + d_h < best_d:
                    best_d = d_t + d_h
                    best_p = p_elem
        arrow_did = aid
        if best_p is not None:
            arrow_did = best_p.get('data-id') or aid
            main_g.remove(best_p)
            curved_elems.remove(best_p)

        Tu = cdx_to_svg_u(new_T)
        Cu = cdx_to_svg_u(C)
        Ru = R / svg_scale
        stroke_w = 0.60 / svg_scale
        head_len = 4.5 / svg_scale
        head_w = 1.60 / svg_scale
        head_inset = 0.85 * head_len

        d_ang_head = (head_inset / Ru) * (1.0 if delta_s > 0 else -1.0)
        th_t = math.atan2(Tu[1] - Cu[1], Tu[0] - Cu[0])
        th_h = th_t + delta_s
        th_end = th_h - d_ang_head
        Ex = Cu[0] + Ru * math.cos(th_end)
        Ey = Cu[1] + Ru * math.sin(th_end)
        Hx = Cu[0] + Ru * math.cos(th_h)
        Hy = Cu[1] + Ru * math.sin(th_h)

        if delta_s > 0:
            tx_dir, ty_dir = -math.sin(th_h), math.cos(th_h)
        else:
            tx_dir, ty_dir = math.sin(th_h), -math.cos(th_h)
        nx_dir, ny_dir = -ty_dir, tx_dir

        large_arc = 1 if abs(delta_s - d_ang_head) > math.pi else 0
        sweep = 1 if delta_s > 0 else 0

        arc_d = f'M {Tu[0]:.2f} {Tu[1]:.2f} A {Ru:.2f} {Ru:.2f} 0 {large_arc} {sweep} {Ex:.2f} {Ey:.2f}'
        attrs_arc = {
            'd': arc_d, 'fill': 'none', 'stroke': '#000000',
            'stroke-width': f'{stroke_w:.2f}', 'stroke-linecap': 'butt', 'data-role': 'arrow'
        }
        if arrow_did:
            attrs_arc['data-id'] = arrow_did
        ET.SubElement(main_g, f'{SVG_NS}path', attrs_arc)

        bx_h = Hx - tx_dir * head_len
        by_h = Hy - ty_dir * head_len
        cx_h = Hx - tx_dir * head_inset
        cy_h = Hy - ty_dir * head_inset
        p1x, p1y = bx_h + nx_dir * head_w, by_h + ny_dir * head_w
        p2x, p2y = bx_h - nx_dir * head_w, by_h - ny_dir * head_w
        head_d = f'M {Hx:.2f} {Hy:.2f} L {p1x:.2f} {p1y:.2f} L {cx_h:.2f} {cy_h:.2f} L {p2x:.2f} {p2y:.2f} Z'
        ET.SubElement(main_g, f'{SVG_NS}path', {
            'd': head_d, 'fill': '#000000', 'data-role': 'arrow'
        })

    new_svg = ET.tostring(svg_root, encoding='unicode')
    (out_dir / 'figure.svg').write_text(new_svg, encoding='utf-8')
    _render_svg_to_png(new_svg, out_dir / 'figure.png', dpi=dpi)

    if audit_issues:
        print('POST-AUDIT ISSUES:', '; '.join(audit_issues))
        return 1
    print(f'POST-AUDIT OK ({len(rerouted_arrows)} charge arrows verified, 0 issues)')
    return 0


if __name__ == '__main__':
    rc = apply_charge_arrows(sys.argv[1], sys.argv[2], dpi=int(sys.argv[3]) if len(sys.argv) > 3 else 300)
    sys.exit(rc)
