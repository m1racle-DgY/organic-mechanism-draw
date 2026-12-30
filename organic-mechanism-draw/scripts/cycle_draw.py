#!/usr/bin/env python3
"""General circular catalytic cycle drawing engine (CDXML + SVG + 300-DPI PNG).

Produces publication-grade circular catalytic cycles matching ChemDraw / ACS / JACS
conventions:
  - N catalytic intermediates arranged cleanly around a circular main cycle
  - Native ChemDraw curved <arrow> arcs (clockwise or counter-clockwise)
  - Smooth C1-tangent entry, exit, U-exchange, cross-arc, and interior S-curve arrows
  - Real ChemDraw <fragment> molecular structures (<n>, <b>, <t>/<s> with sub/superscripts
    and fragment color coding, plus CircleMinus charge symbols and Rectangle product frames)
  - Exact 1:1 synchronized SVG + 300-DPI PNG rendered via headless Chromium
  - Automated bounding-box collision and CDXML structural self-audit
"""
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from playwright.sync_api import sync_playwright

# Color palette: name -> (hex_svg, cdxml_color_idx, (r, g, b))
PALETTE = {
    "black":  ("#000000", "0",  (0.0, 0.0, 0.0)),
    "blue":   ("#14388e", "10", (0.0784, 0.2196, 0.5569)),
    "red":    ("#b81818", "11", (0.7216, 0.0941, 0.0941)),
    "green":  ("#187818", "12", (0.0941, 0.4706, 0.0941)),
    "purple": ("#6e2fa0", "13", (0.4314, 0.1843, 0.6275)),
    "orange": ("#c45a00", "14", (0.7686, 0.3529, 0.0)),
}

FONT_FAMILY = "Arial, Helvetica, sans-serif"
FONT_SIZE = 10.5
SUB_SIZE = 7.6
CHAR_W_RATIO = 0.56  # average Arial character advance / em
CIRCLE_R = 3.7


class IdGen:
    def __init__(self, start=10):
        self.v = start

    def next(self) -> str:
        self.v += 1
        return str(self.v)


_MARKUP_SPAN_RE = re.compile(r'([_^]\{[^{}]*\})')
_SKIP_COND_TOKEN_RE = re.compile(r'^(?:SN[12]|E[12](?:cb)?|sp[23]|pH\d+(?:\.\d+)?|pKa\d+(?:\.\d+)?)$')
_METAL_CATION_RE = re.compile(
    r'\b(Mg|Ca|Ba|Sr|Zn|Cu|Fe|Co|Ni|Mn|Pd|Pt|Hg|Cd|Pb|Sn|Al|Cr|Ti|Ru|Rh|Ir|Os|Sc|La|Ce|Yb|Sm|Eu|Gd|Au|Bi|In|Ga|Zr|Hf)([2-6])\+'
)
_BARE_CARET_CHARGE_RE = re.compile(r'(?<!\^)\^(\d*[+-])(?=$|[\s,;)\]/])')
_FORMULA_DIGIT_RE = re.compile(r'(?<=[A-Za-z)\]])(\d+)(?!\.\d)')
_TRAILING_CHARGE_RE = re.compile(r'(?<=[A-Za-z}\])])([+-])(?=$|[ \t,;)\]/]|(?:\r?\n(?![a-z])))')


def _format_plain_formula_segment(seg):
    parts = re.split(r'(\s+|[,;])', seg)
    out = []
    for i, tok in enumerate(parts):
        if not tok or _SKIP_COND_TOKEN_RE.match(tok):
            out.append(tok)
            continue
        next_ws = parts[i + 1] if i + 1 < len(parts) else ''
        next_tok = parts[i + 2] if i + 2 < len(parts) else ''
        is_line_wrap = ('\n' in next_ws and bool(next_tok) and next_tok[0].islower())

        t = _BARE_CARET_CHARGE_RE.sub(r'^{\1}', tok)
        t = _METAL_CATION_RE.sub(r'\1^{\2+}', t)
        sub_parts = _MARKUP_SPAN_RE.split(t)
        t = ''.join(
            sp if idx % 2 == 1 else _FORMULA_DIGIT_RE.sub(r'_{\1}', sp)
            for idx, sp in enumerate(sub_parts)
        )
        if not is_line_wrap:
            sub_parts = _MARKUP_SPAN_RE.split(t)
            rebuilt = []
            for idx, sp in enumerate(sub_parts):
                if idx % 2 == 1:
                    rebuilt.append(sp)
                else:
                    prev_is_sub = (idx > 0 and sub_parts[idx - 1].startswith('_{'))
                    if prev_is_sub and re.match(r'^[+-](?=$|[ \t,;)\]/])', sp):
                        sp = '^{' + sp[0] + '}' + sp[1:]
                    sp = _TRAILING_CHARGE_RE.sub(r'^{\1}', sp)
                    rebuilt.append(sp)
            t = ''.join(rebuilt)
        out.append(t)
    return ''.join(out)


def _auto_formula_markup(text: str) -> str:
    """Auto-subscript atom counts and superscript ionic charges in reaction-arrow conditions."""
    if not text or not any(ch.isdigit() or ch in '+-^' for ch in text):
        return text
    parts = _MARKUP_SPAN_RE.split(text)
    return ''.join(
        part if idx % 2 == 1 else _format_plain_formula_segment(part)
        for idx, part in enumerate(parts)
    )

def _parse_rich_tokens(text: str, default_color: str = "black", italic: bool = False):
    """Parse markup string with _{sub} and ^{sup} into list of (str, style, color).
    style in {'plain', 'sub', 'sup', 'italic'}.
    """
    text = _auto_formula_markup(text)
    tokens = []
    i = 0
    n = len(text)
    base_style = "italic" if italic else "plain"
    buf = []

    def flush():
        if buf:
            tokens.append(("".join(buf), base_style, default_color))
            buf.clear()

    while i < n:
        if text[i] in ("_", "^") and i + 1 < n and text[i + 1] == "{":
            flush()
            st = "sub" if text[i] == "_" else "sup"
            j = text.find("}", i + 2)
            if j == -1:
                buf.append(text[i:])
                break
            tokens.append((text[i + 2 : j], st, default_color))
            i = j + 1
        else:
            buf.append(text[i])
            i += 1
    flush()
    return tokens


def _expand_spans(label_spec, italic: bool = False):
    """Accept either a plain string or list of {"t": ..., "c": ...} spans."""
    if isinstance(label_spec, str):
        return _parse_rich_tokens(label_spec, "black", italic=italic)
    out = []
    for sp in label_spec:
        c = sp.get("c", "black")
        it = sp.get("italic", italic)
        out.extend(_parse_rich_tokens(sp["t"], c, italic=it))
    return out


def _char_advance(ch: str, sz: float) -> float:
    if ch in "ilIj.,:;!'|()[]":
        return sz * 0.32
    if ch in "frt-–":
        return sz * 0.40
    if ch in "mwMW":
        return sz * 0.82
    if ch == " ":
        return sz * 0.30
    if ch.isupper():
        return sz * 0.67
    return sz * CHAR_W_RATIO


def _measure_tokens(tokens, font_size=FONT_SIZE) -> tuple[float, float]:
    w = 0.0
    has_sub = False
    has_sup = False
    for s, st, _ in tokens:
        sz = font_size * 0.72 if st in ("sub", "sup") else font_size
        if st == "sub":
            has_sub = True
        if st == "sup":
            has_sup = True
        for ch in s:
            w += _char_advance(ch, sz)
    h = font_size * (1.0 + (0.18 if has_sub else 0.0) + (0.16 if has_sup else 0.0))
    return w, h


def _svg_rich_text(parent, x, y, tokens, anchor="middle", font_size=FONT_SIZE):
    """Emit an SVG <text> element with <tspan> children for sub/sup/color/italic."""
    el = ET.SubElement(parent, "text", {
        "x": f"{x:.2f}",
        "y": f"{y:.2f}",
        "font-family": FONT_FAMILY,
        "font-size": f"{font_size:.2f}",
        "text-anchor": anchor,
        "dominant-baseline": "central",
    })
    for s, st, color_name in tokens:
        hx = PALETTE.get(color_name, PALETTE["black"])[0]
        attrs = {"fill": hx}
        if st == "sub":
            attrs["font-size"] = f"{font_size * 0.72:.2f}"
            attrs["dy"] = f"{font_size * 0.28:.2f}"
        elif st == "sup":
            attrs["font-size"] = f"{font_size * 0.72:.2f}"
            attrs["dy"] = f"{-font_size * 0.32:.2f}"
        elif st == "italic":
            attrs["font-style"] = "italic"
        sp = ET.SubElement(el, "tspan", attrs)
        sp.text = s
        if st in ("sub", "sup"):
            # Reset baseline shift cleanly with a zero-width tspan
            reset_dy = f"{-font_size * 0.28:.2f}" if st == "sub" else f"{font_size * 0.32:.2f}"
            rst = ET.SubElement(el, "tspan", {"dy": reset_dy, "font-size": f"{font_size:.2f}"})
            rst.text = "\u200b"
    return el


def _cdxml_rich_text(parent, idgen: IdGen, x: float, y: float, tokens, just="Center", font_size=FONT_SIZE, is_node_label=False):
    """Emit a native ChemDraw <t> element with <s> spans."""
    w, h = _measure_tokens(tokens, font_size)
    if just == "Center":
        x0, x1 = x - w / 2.0, x + w / 2.0
    elif just == "Right":
        x0, x1 = x - w, x
    else:
        x0, x1 = x, x + w
    y0, y1 = y - h / 2.0, y + h / 2.0
    # ChemDraw baseline y is slightly below vertical center (~ +0.34*font_size)
    p_y = y + font_size * 0.34
    attrs = {
        "p": f"{x:.2f} {p_y:.2f}",
        "BoundingBox": f"{x0:.2f} {y0:.2f} {x1:.2f} {y1:.2f}",
        "CaptionJustification": just,
        "Justification": just,
    }
    if not is_node_label:
        attrs["id"] = idgen.next()
        attrs["Z"] = idgen.next()
    else:
        attrs["LabelJustification"] = just
        attrs["InterpretChemically"] = "no"
    t_el = ET.SubElement(parent, "t", attrs)
    for s, st, color_name in tokens:
        cidx = PALETTE.get(color_name, PALETTE["black"])[1]
        face = {"plain": "0", "italic": "2", "sub": "32", "sup": "64"}.get(st, "0")
        s_attrs = {"font": "1", "size": f"{font_size:.1f}", "face": face}
        if cidx != "0":
            s_attrs["color"] = cidx
        se = ET.SubElement(t_el, "s", s_attrs)
        se.text = s
    return (x0, y0, x1, y1)


def _draw_circle_minus(svg_g, cdx_parent, idgen: IdGen, cx: float, cy: float, color_name="black", rep_obj=None):
    """Draw a crisp circled minus (⊖) in both SVG and native CDXML."""
    hx, cidx, _ = PALETTE.get(color_name, PALETTE["black"])
    r = CIRCLE_R
    ET.SubElement(svg_g, "circle", {
        "cx": f"{cx:.2f}", "cy": f"{cy:.2f}", "r": f"{r:.2f}",
        "fill": "none", "stroke": hx, "stroke-width": "0.75",
    })
    ET.SubElement(svg_g, "line", {
        "x1": f"{cx - r * 0.58:.2f}", "y1": f"{cy:.2f}",
        "x2": f"{cx + r * 0.58:.2f}", "y2": f"{cy:.2f}",
        "stroke": hx, "stroke-width": "0.80",
    })
    g_attrs = {
        "id": idgen.next(),
        "BoundingBox": f"{cx:.2f} {cy:.2f} {cx - 2 * r:.2f} {cy:.2f}",
        "Z": idgen.next(),
        "GraphicType": "Symbol",
        "SymbolType": "CircleMinus",
    }
    if cidx != "0":
        g_attrs["color"] = cidx
    g = ET.SubElement(cdx_parent, "graphic", g_attrs)
    if rep_obj:
        ET.SubElement(g, "represent", {"attribute": "Charge", "object": rep_obj})
    return (cx - r, cy - r, cx + r, cy + r)


def _arc_geometry(cx, cy, R, th1_deg, th2_deg, cw=True):
    """Compute circular arc geometry in screen coords (0=right, +90=down, -90=up).
    cw=True means clockwise on screen => delta_screen > 0 => CDXML AngularSize < 0.
    """
    a1 = math.radians(th1_deg)
    a2 = math.radians(th2_deg)
    if cw:
        delta = (a2 - a1) % (2 * math.pi)
        if delta < 1e-6:
            delta = 2 * math.pi
    else:
        delta = -((a1 - a2) % (2 * math.pi))
        if abs(delta) < 1e-6:
            delta = -2 * math.pi
    p1 = (cx + R * math.cos(a1), cy + R * math.sin(a1))
    p2 = (cx + R * math.cos(a1 + delta), cy + R * math.sin(a1 + delta))
    cdx_ang = -math.degrees(delta)
    # End unit tangent
    end_a = a1 + delta
    if delta > 0:
        t_end = (-math.sin(end_a), math.cos(end_a))
    else:
        t_end = (math.sin(end_a), -math.cos(end_a))
    return p1, p2, a1, delta, cdx_ang, t_end


def _emit_arc_arrow(svg_g, cdx_page, idgen: IdGen, cx, cy, R, th1_deg, th2_deg, cw=True,
                    arrowhead=True, stroke_w=1.10, head_len=6.2, head_w=2.1):
    """Emit a circular arc arrow in both SVG and native ChemDraw CDXML."""
    p1, p2, a1, delta, cdx_ang, t_end = _arc_geometry(cx, cy, R, th1_deg, th2_deg, cw=cw)

    # Trim stroke end by head_inset so arrowhead tip lands cleanly at p2
    head_inset = head_len * 0.80 if arrowhead else 0.0
    d_trim = (head_inset / R) * (1.0 if delta > 0 else -1.0)
    a_stroke_end = a1 + delta - d_trim
    pe = (cx + R * math.cos(a_stroke_end), cy + R * math.sin(a_stroke_end))

    large_arc = 1 if abs(delta - d_trim) > math.pi else 0
    sweep = 1 if delta > 0 else 0
    d_path = f"M {p1[0]:.2f} {p1[1]:.2f} A {R:.2f} {R:.2f} 0 {large_arc} {sweep} {pe[0]:.2f} {pe[1]:.2f}"
    ET.SubElement(svg_g, "path", {
        "d": d_path, "fill": "none", "stroke": "#000000",
        "stroke-width": f"{stroke_w:.2f}", "stroke-linecap": "round",
    })
    if arrowhead:
        nx, ny = -t_end[1], t_end[0]
        bx, by = p2[0] - t_end[0] * head_len, p2[1] - t_end[1] * head_len
        ix, iy = p2[0] - t_end[0] * head_inset, p2[1] - t_end[1] * head_inset
        q1 = (bx + nx * head_w, by + ny * head_w)
        q2 = (bx - nx * head_w, by - ny * head_w)
        hd = f"M {p2[0]:.2f} {p2[1]:.2f} L {q1[0]:.2f} {q1[1]:.2f} L {ix:.2f} {iy:.2f} L {q2[0]:.2f} {q2[1]:.2f} Z"
        ET.SubElement(svg_g, "path", {"d": hd, "fill": "#000000"})

    # Sample bbox for CDXML
    pts = [(cx + R * math.cos(a1 + delta * k / 24.0), cy + R * math.sin(a1 + delta * k / 24.0)) for k in range(25)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    arr_attrs = {
        "id": idgen.next(),
        "BoundingBox": f"{min(xs) - 2:.2f} {min(ys) - 2:.2f} {max(xs) + 2:.2f} {max(ys) + 2:.2f}",
        "Z": idgen.next(),
        "color": "0",
        "FillType": "None",
        "LineWidth": f"{stroke_w:.2f}",
        "AngularSize": f"{cdx_ang:.1f}",
        "Tail3D": f"{p1[0]:.2f} {p1[1]:.2f} 0",
        "Head3D": f"{p2[0]:.2f} {p2[1]:.2f} 0",
        "Center3D": f"{cx:.2f} {cy:.2f} 0",
        "MajorAxisEnd3D": f"{cx + R:.2f} {cy:.2f} 0",
        "MinorAxisEnd3D": f"{cx:.2f} {cy + R:.2f} 0",
    }
    if arrowhead:
        arr_attrs.update({
            "ArrowheadHead": "Full",
            "ArrowheadType": "Solid",
            "HeadSize": "1000",
            "ArrowheadCenterSize": "875",
            "ArrowheadWidth": "250",
        })
    ET.SubElement(cdx_page, "arrow", arr_attrs)
    return p1, p2, pts


def _arc_through_points(p1, p2, bulge_deg):
    """Build circular arc from p1 to p2 with signed angular sweep bulge_deg (+ = CW on screen, - = CCW)."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    chord = math.hypot(dx, dy)
    delta = math.radians(bulge_deg)
    half = abs(delta) / 2.0
    R = (chord / 2.0) / math.sin(half)
    h_off = (chord / 2.0) / math.tan(half)
    mx, my = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
    if delta > 0:
        nx, ny = -dy / chord, dx / chord
    else:
        nx, ny = dy / chord, -dx / chord
    if abs(delta) > math.pi:
        nx, ny = -nx, -ny
        h_off = -h_off
    cx, cy = mx + nx * h_off, my + ny * h_off
    th1 = math.degrees(math.atan2(p1[1] - cy, p1[0] - cx))
    th2 = math.degrees(math.atan2(p2[1] - cy, p2[0] - cx))
    return cx, cy, R, th1, th2, (delta > 0)


def _draw_species_group(svg_g, cdx_page, idgen: IdGen, sp: dict, ox: float, oy: float):
    """Render a species (either rich label or bonded fragment with nodes, bonds, CircleMinus, optional box/subtitle)
    centered around anchor (ox, oy). Returns overall bounding box (x0, y0, x1, y1).
    """
    frag = ET.SubElement(cdx_page, "fragment", {"id": idgen.next()})
    bboxes = []

    if "nodes" in sp:
        node_ids = {}
        node_pos = {}
        node_boxes = {}
        for nd in sp["nodes"]:
            nid_key = nd["id"]
            nx = ox + float(nd["dx"])
            ny = oy + float(nd["dy"])
            node_pos[nid_key] = (nx, ny)
            raw_lbl = nd.get("label", "")
            cdx_nid = idgen.next()
            node_ids[nid_key] = cdx_nid
            if not raw_lbl:
                # Bare skeletal carbon vertex
                node_boxes[nid_key] = (nx, ny, nx, ny)
                bboxes.append((nx - 1.5, ny - 1.5, nx + 1.5, ny + 1.5))
                ET.SubElement(frag, "n", {"id": cdx_nid, "p": f"{nx:.2f} {ny:.2f}", "Z": idgen.next()})
                if nd.get("circle_minus"):
                    cm = nd["circle_minus"]
                    cm_box = _draw_circle_minus(svg_g, frag, idgen, nx + float(cm[0]), ny + float(cm[1]), color_name=nd.get("charge_color", "black"), rep_obj=cdx_nid)
                    bboxes.append(cm_box)
                continue

            tokens = _expand_spans(raw_lbl)
            just = nd.get("align", "Center")
            svg_anchor = {"Center": "middle", "Left": "start", "Right": "end"}[just]
            w, h = _measure_tokens(tokens)
            if just == "Center":
                bx0, bx1 = nx - w / 2.0, nx + w / 2.0
            elif just == "Right":
                bx0, bx1 = nx - w, nx
            else:
                bx0, bx1 = nx, nx + w
            by0, by1 = ny - h / 2.0, ny + h / 2.0
            node_boxes[nid_key] = (bx0, by0, bx1, by1)
            bboxes.append((bx0, by0, bx1, by1))

            n_attrs = {
                "id": cdx_nid,
                "p": f"{nx:.2f} {ny:.2f}",
                "Z": idgen.next(),
                "NodeType": "Nickname" if len(tokens) > 1 else "Element",
            }
            if just != "Center":
                n_attrs["LabelDisplay"] = just
            n_el = ET.SubElement(frag, "n", n_attrs)
            _cdxml_rich_text(n_el, idgen, nx, ny, tokens, just=just, is_node_label=True)
            _svg_rich_text(svg_g, nx, ny, tokens, anchor=svg_anchor)

            if nd.get("circle_minus"):
                cm = nd["circle_minus"]
                cmx = nx + float(cm[0])
                cmy = ny + float(cm[1])
                cm_box = _draw_circle_minus(svg_g, frag, idgen, cmx, cmy, color_name=nd.get("charge_color", "black"), rep_obj=cdx_nid)
                bboxes.append(cm_box)

        # Bonds between nodes (anchor on attached atom center for Left/Right multi-char labels, trimmed outside text boxes!)
        node_align = {nd["id"]: nd.get("align", "Center") for nd in sp["nodes"]}
        node_has_lbl = {nd["id"]: bool(nd.get("label", "")) for nd in sp["nodes"]}

        def _bond_anchor(nid_k):
            px, py = node_pos[nid_k]
            if not node_has_lbl[nid_k]:
                return (px, py)
            box = node_boxes[nid_k]
            w = box[2] - box[0]
            al = node_align[nid_k]
            if al == "Left" and w > 9.0:
                return (px + 3.6, py)
            if al == "Right" and w > 9.0:
                return (px - 3.6, py)
            return (px, py)

        for bd in sp.get("bonds") or []:
            a, b = bd[0], bd[1]
            order = int(bd[2]) if len(bd) > 2 else 1
            pa, pb = _bond_anchor(a), _bond_anchor(b)
            dx, dy = pb[0] - pa[0], pb[1] - pa[1]
            L = math.hypot(dx, dy) or 1.0
            ux, uy = dx / L, dy / L
            nx_b, ny_b = -uy, ux

            def _trim_from_box(p, u, box, has_lbl):
                if not has_lbl:
                    return p
                px, py = p
                x0, y0, x1, y1 = box[0] - 1.8, box[1] - 1.2, box[2] + 1.8, box[3] + 1.2
                ts = []
                if abs(u[0]) > 1e-6:
                    t = ((x1 if u[0] > 0 else x0) - px) / u[0]
                    if t > 0:
                        ts.append(t)
                if abs(u[1]) > 1e-6:
                    t = ((y1 if u[1] > 0 else y0) - py) / u[1]
                    if t > 0:
                        ts.append(t)
                cut = min(ts) if ts else 4.0
                return (px + u[0] * cut, py + u[1] * cut)

            qa = _trim_from_box(pa, (ux, uy), node_boxes[a], node_has_lbl[a])
            qb = _trim_from_box(pb, (-ux, -uy), node_boxes[b], node_has_lbl[b])
            if math.dist(qa, qb) > 1.5:
                if order == 1:
                    offsets = [0.0]
                elif order == 2:
                    offsets = [-1.45, 1.45]
                else:
                    offsets = [-2.1, 0.0, 2.1]
                for off in offsets:
                    ET.SubElement(svg_g, "line", {
                        "x1": f"{qa[0] + nx_b * off:.2f}", "y1": f"{qa[1] + ny_b * off:.2f}",
                        "x2": f"{qb[0] + nx_b * off:.2f}", "y2": f"{qb[1] + ny_b * off:.2f}",
                        "stroke": "#000000", "stroke-width": "0.95", "stroke-linecap": "round",
                    })
            ET.SubElement(frag, "b", {
                "id": idgen.next(),
                "Z": idgen.next(),
                "B": node_ids[a],
                "E": node_ids[b],
                "Order": str(order),
            })
    else:
        tokens = _expand_spans(sp["label"])
        just = sp.get("align", "Center")
        svg_anchor = {"Center": "middle", "Left": "start", "Right": "end"}[just]
        _svg_rich_text(svg_g, ox, oy, tokens, anchor=svg_anchor)
        bb = _cdxml_rich_text(cdx_page, idgen, ox, oy, tokens, just=just, is_node_label=False)
        bboxes.append(bb)
        cdx_page.remove(frag)  # plain text species doesn't need empty fragment

    x0 = min(b[0] for b in bboxes)
    y0 = min(b[1] for b in bboxes)
    x1 = max(b[2] for b in bboxes)
    y1 = max(b[3] for b in bboxes)

    # Optional product frame box
    if sp.get("box"):
        pad_x, pad_y = 6.5, 5.0
        bx0, by0, bx1, by1 = x0 - pad_x, y0 - pad_y, x1 + pad_x, y1 + pad_y
        ET.SubElement(svg_g, "rect", {
            "x": f"{bx0:.2f}", "y": f"{by0:.2f}",
            "width": f"{bx1 - bx0:.2f}", "height": f"{by1 - by0:.2f}",
            "fill": "none", "stroke": "#000000", "stroke-width": "1.35",
        })
        ET.SubElement(cdx_page, "graphic", {
            "id": idgen.next(),
            "BoundingBox": f"{bx0:.2f} {by0:.2f} {bx1:.2f} {by1:.2f}",
            "Z": idgen.next(),
            "GraphicType": "Rectangle",
            "FrameType": "Solid",
            "LineWidth": "1.35",
        })
        x0, y0, x1, y1 = bx0, by0, bx1, by1

    # Optional subtitle below species (only if explicitly requested in spec)
    if sp.get("subtitle"):
        sub_toks = _expand_spans(sp["subtitle"], italic=False)
        sx = (x0 + x1) / 2.0
        sy = y1 + 8.5
        _svg_rich_text(svg_g, sx, sy, sub_toks, anchor="middle", font_size=9.5)
        sbb = _cdxml_rich_text(cdx_page, idgen, sx, sy, sub_toks, just="Center", font_size=9.5, is_node_label=False)
        x0, y0, x1, y1 = min(x0, sbb[0]), min(y0, sbb[1]), max(x1, sbb[2]), max(y1, sbb[3])

    return (x0, y0, x1, y1)


def _render_svg_to_png(svg_text: str, png_path: Path, dpi: int = 300):
    m_vb = re.search(r'viewBox="\s*([-\d.eE]+)[ ,]+([-\d.eE]+)[ ,]+([\d.eE]+)[ ,]+([\d.eE]+)\s*"', svg_text)
    vw, vh = float(m_vb.group(3)), float(m_vb.group(4))
    px_w = max(200, int(round(vw * dpi / 72.0)))
    px_h = max(200, int(round(vh * dpi / 72.0)))
    html = (
        '<!DOCTYPE html><html><body style="margin:0;padding:0;background:#ffffff;overflow:hidden;">'
        + svg_text
        + "</body></html>"
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-lcd-text"])
        page = browser.new_page(viewport={"width": px_w, "height": px_h}, device_scale_factor=1)
        page.set_content(html)
        page.evaluate(f'''() => {{
            const s = document.querySelector("svg");
            s.style.width = "{px_w}px";
            s.style.height = "{px_h}px";
            s.style.display = "block";
        }}''')
        page.locator("svg").screenshot(path=str(png_path))
        browser.close()


def render_cycle(spec_path: Path, out_dir: Path, dpi: int = 300) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)

    R = float(spec.get("radius", 116.0))
    CX = float(spec.get("cx", 250.0))
    CY = float(spec.get("cy", 170.0))
    cw = spec.get("direction", "cw") == "cw"

    idgen = IdGen(100)

    # Build CDXML skeleton (ChemDraw 16-26 compatible)
    cdx_root = ET.Element("CDXML", {
        "CreationProgram": "organic-mechanism-draw 1.0",
        "Name": spec.get("name", "catalytic_cycle"),
        "WindowPosition": "0 0",
        "WindowSize": "0 0",
        "FractionalWidths": "yes",
        "InterpretChemically": "yes",
        "ShowAtomStereo": "no",
        "ShowBondStereo": "no",
        "LabelFont": "1",
        "LabelSize": f"{FONT_SIZE:.1f}",
        "LabelFace": "0",
        "CaptionFont": "1",
        "CaptionSize": f"{FONT_SIZE:.1f}",
        "LineWidth": "0.95",
        "BoldWidth": "2",
        "BondLength": "14.40",
        "BondSpacing": "18",
        "ChainAngle": "120",
        "color": "0",
        "bgcolor": "1",
    })
    ct = ET.SubElement(cdx_root, "colortable")
    base_colors = [
        (1, 1, 1), (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1), (1, 0, 1),
        PALETTE["blue"][2], PALETTE["red"][2], PALETTE["green"][2], PALETTE["purple"][2], PALETTE["orange"][2],
    ]
    for r, g, b in base_colors:
        ET.SubElement(ct, "color", {"r": f"{r:.4f}", "g": f"{g:.4f}", "b": f"{b:.4f}"})

    ft = ET.SubElement(cdx_root, "fonttable")
    ET.SubElement(ft, "font", {"id": "1", "charset": "iso-8859-1", "name": "Arial"})

    cdx_page = ET.SubElement(cdx_root, "page", {
        "id": idgen.next(),
        "BoundingBox": "0 0 540 380",
        "HeaderPosition": "36",
        "FooterPosition": "36",
        "HeightPages": "1",
        "WidthPages": "1",
    })

    svg_root = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg"})
    svg_bg = ET.SubElement(svg_root, "rect", {"fill": "#ffffff"})
    svg_g = ET.SubElement(svg_root, "g")

    all_boxes = []
    species_boxes = {}
    label_boxes = []
    main_arc_pts = []
    side_arc_pts = []

    # 1. Place main-cycle intermediates around circle (CX, CY, R)
    cycle_nodes = spec["cycle_nodes"]
    for cn in cycle_nodes:
        rad = math.radians(float(cn["angle_deg"]))
        ox = CX + R * math.cos(rad) + float(cn.get("dx", 0.0))
        oy = CY + R * math.sin(rad) + float(cn.get("dy", 0.0))
        bb = _draw_species_group(svg_g, cdx_page, idgen, cn, ox, oy)
        species_boxes[cn["id"]] = bb
        all_boxes.append(bb)

    # 2. Place auxiliary / interior / exterior species
    for sp in spec.get("extra_species") or []:
        ox = CX + float(sp["dx"])
        oy = CY + float(sp["dy"])
        bb = _draw_species_group(svg_g, cdx_page, idgen, sp, ox, oy)
        species_boxes[sp["id"]] = bb
        all_boxes.append(bb)

    # 3. Main circular cycle arcs between consecutive cycle_nodes
    for idx_m, ma in enumerate(spec.get("main_arcs") or []):
        a1 = float(ma["start_deg"])
        a2 = float(ma["end_deg"])
        _, _, pts = _emit_arc_arrow(svg_g, cdx_page, idgen, CX, CY, R, a1, a2, cw=cw, arrowhead=True, stroke_w=1.15)
        main_arc_pts.append((f"main_arc_{idx_m}", pts))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        all_boxes.append((min(xs) - 3, min(ys) - 3, max(xs) + 3, max(ys) + 3))

    # 4. Side entry / exit / U-exchange / crossing / S-curve arrows
    for sa in spec.get("side_arrows") or []:
        kind = sa["kind"]
        if kind == "tangent_entry":
            m_rad = math.radians(float(sa["merge_deg"]))
            pm = (CX + R * math.cos(m_rad), CY + R * math.sin(m_rad))
            side = 1.0 if sa.get("side", "out") == "out" else -1.0
            rb = float(sa.get("r", 26.0))
            span = float(sa.get("span_deg", 105.0))
            cbx = pm[0] + side * rb * math.cos(m_rad)
            cby = pm[1] + side * rb * math.sin(m_rad)
            th_merge = math.degrees(math.atan2(pm[1] - cby, pm[0] - cbx))
            arc_cw = (not cw) if side > 0 else cw
            th_start = th_merge + span if not arc_cw else th_merge - span
            _, _, pts = _emit_arc_arrow(svg_g, cdx_page, idgen, cbx, cby, rb, th_start, th_merge, cw=arc_cw, arrowhead=False, stroke_w=1.05)
            side_arc_pts.append((kind, pts))
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            all_boxes.append((min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2))

        elif kind == "tangent_exit":
            s_rad = math.radians(float(sa["split_deg"]))
            pm = (CX + R * math.cos(s_rad), CY + R * math.sin(s_rad))
            side = 1.0 if sa.get("side", "out") == "out" else -1.0
            rb = float(sa.get("r", 26.0))
            span = float(sa.get("span_deg", 105.0))
            cbx = pm[0] + side * rb * math.cos(s_rad)
            cby = pm[1] + side * rb * math.sin(s_rad)
            th_split = math.degrees(math.atan2(pm[1] - cby, pm[0] - cbx))
            arc_cw = (not cw) if side > 0 else cw
            th_end = th_split - span if not arc_cw else th_split + span
            _, _, pts = _emit_arc_arrow(svg_g, cdx_page, idgen, cbx, cby, rb, th_split, th_end, cw=arc_cw, arrowhead=True, stroke_w=1.05)
            side_arc_pts.append((kind, pts))
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            all_boxes.append((min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2))

        elif kind == "tangent_u":
            t_rad = math.radians(float(sa["touch_deg"]))
            pm = (CX + R * math.cos(t_rad), CY + R * math.sin(t_rad))
            side = 1.0 if sa.get("side", "out") == "out" else -1.0
            rb = float(sa.get("r", 30.0))
            span_in = float(sa.get("span_in_deg", 78.0))
            span_out = float(sa.get("span_out_deg", 78.0))
            cbx = pm[0] + side * rb * math.cos(t_rad)
            cby = pm[1] + side * rb * math.sin(t_rad)
            th_touch = math.degrees(math.atan2(pm[1] - cby, pm[0] - cbx))
            arc_cw = (not cw) if side > 0 else cw
            th_start = th_touch + span_in if not arc_cw else th_touch - span_in
            th_end = th_touch - span_out if not arc_cw else th_touch + span_out
            _, _, pts = _emit_arc_arrow(svg_g, cdx_page, idgen, cbx, cby, rb, th_start, th_end, cw=arc_cw, arrowhead=True, stroke_w=1.05)
            side_arc_pts.append((kind, pts))
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            all_boxes.append((min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2))

        elif kind == "arc":
            p1 = (CX + float(sa["p1"][0]), CY + float(sa["p1"][1]))
            p2 = (CX + float(sa["p2"][0]), CY + float(sa["p2"][1]))
            acx, acy, aR, th1, th2, acw = _arc_through_points(p1, p2, float(sa["bulge_deg"]))
            _, _, pts = _emit_arc_arrow(svg_g, cdx_page, idgen, acx, acy, aR, th1, th2, cw=acw, arrowhead=sa.get("arrowhead", True), stroke_w=1.05)
            side_arc_pts.append((kind, pts))
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            all_boxes.append((min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2))

        elif kind == "s_curve":
            p1 = (CX + float(sa["p1"][0]), CY + float(sa["p1"][1]))
            pm = (CX + float(sa["pm"][0]), CY + float(sa["pm"][1]))
            p2 = (CX + float(sa["p2"][0]), CY + float(sa["p2"][1]))
            b1 = float(sa.get("bulge1_deg", 70.0))
            c1x, c1y, r1, t1a, t1b, cw1 = _arc_through_points(p1, pm, b1)
            _, _, _, _, _, t_mid = _arc_geometry(c1x, c1y, r1, t1a, t1b, cw=cw1)
            vx, vy = p2[0] - pm[0], p2[1] - pm[1]
            nx, ny = -t_mid[1], t_mid[0]
            denom = 2.0 * (vx * nx + vy * ny)
            if abs(denom) > 1e-6:
                s_c = (vx * vx + vy * vy) / denom
                c2x, c2y = pm[0] + s_c * nx, pm[1] + s_c * ny
                r2 = abs(s_c)
                t2a = math.degrees(math.atan2(pm[1] - c2y, pm[0] - c2x))
                t2b = math.degrees(math.atan2(p2[1] - c2y, p2[0] - c2x))
                cand_cw = True
                _, _, _, _, _, t_chk = _arc_geometry(c2x, c2y, r2, t2a, t2a + 5.0, cw=True)
                if t_chk[0] * t_mid[0] + t_chk[1] * t_mid[1] < 0:
                    cand_cw = False
                _, _, pts1 = _emit_arc_arrow(svg_g, cdx_page, idgen, c1x, c1y, r1, t1a, t1b, cw=cw1, arrowhead=False, stroke_w=1.05)
                _, _, pts2 = _emit_arc_arrow(svg_g, cdx_page, idgen, c2x, c2y, r2, t2a, t2b, cw=cand_cw, arrowhead=True, stroke_w=1.05)
                pts = pts1 + pts2
                side_arc_pts.append((kind, pts))
                xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                all_boxes.append((min(xs) - 2, min(ys) - 2, max(xs) + 2, max(ys) + 2))

    # 5. Optional step / annotation labels (e.g., italic step names around circle)
    for lbl in spec.get("labels") or []:
        lx = CX + float(lbl["dx"])
        ly = CY + float(lbl["dy"])
        lines = lbl["text"].split("\n")
        it = lbl.get("italic", True)
        fs = float(lbl.get("size", 9.8))
        just = lbl.get("align", "Center")
        svg_anchor = {"Center": "middle", "Left": "start", "Right": "end"}[just]
        line_h = fs * 1.22
        y_top = ly - (len(lines) - 1) * line_h / 2.0
        for idx_l, line_s in enumerate(lines):
            toks = _expand_spans(line_s, italic=it)
            yy = y_top + idx_l * line_h
            _svg_rich_text(svg_g, lx, yy, toks, anchor=svg_anchor, font_size=fs)
            bb = _cdxml_rich_text(cdx_page, idgen, lx, yy, toks, just=just, font_size=fs, is_node_label=False)
            label_boxes.append((line_s, bb))
            all_boxes.append(bb)

    # Compute tight canvas bounds with crisp padding
    pad = 16.0
    min_x = min(b[0] for b in all_boxes) - pad
    min_y = min(b[1] for b in all_boxes) - pad
    max_x = max(b[2] for b in all_boxes) + pad
    max_y = max(b[3] for b in all_boxes) + pad
    vw, vh = max_x - min_x, max_y - min_y

    svg_root.set("width", f"{vw:.2f}pt")
    svg_root.set("height", f"{vh:.2f}pt")
    svg_root.set("viewBox", f"{min_x:.2f} {min_y:.2f} {vw:.2f} {vh:.2f}")
    svg_bg.set("x", f"{min_x:.2f}")
    svg_bg.set("y", f"{min_y:.2f}")
    svg_bg.set("width", f"{vw:.2f}")
    svg_bg.set("height", f"{vh:.2f}")

    cdx_root.set("BoundingBox", f"{min_x:.2f} {min_y:.2f} {max_x:.2f} {max_y:.2f}")
    cdx_page.set("BoundingBox", f"0 0 {max(540.0, max_x + 30):.2f} {max(380.0, max_y + 30):.2f}")

    # Write CDXML, SVG, and 300-DPI PNG
    cdx_header = '<?xml version="1.0" encoding="UTF-8" ?>\n<!DOCTYPE CDXML SYSTEM "http://www.cambridgesoft.com/xml/cdxml.dtd" >\n'
    cdx_path = out_dir / "figure.cdxml"
    svg_path = out_dir / "figure.svg"
    png_path = out_dir / "figure.png"

    cdx_text = cdx_header + ET.tostring(cdx_root, encoding="unicode")
    cdx_path.write_text(cdx_text, encoding="utf-8")

    svg_text = ET.tostring(svg_root, encoding="unicode")
    svg_path.write_text(svg_text, encoding="utf-8")
    _render_svg_to_png(svg_text, png_path, dpi=dpi)

    # Automated overlap & CDXML structural self-audit
    def _pt_box_dist(p, b):
        dx_b = max(b[0] - p[0], 0.0, p[0] - b[2])
        dy_b = max(b[1] - p[1], 0.0, p[1] - b[3])
        return math.hypot(dx_b, dy_b)

    issues = []
    ET.fromstring(cdx_text[cdx_text.find("<CDXML"):])
    sp_ids = list(species_boxes.keys())
    for i in range(len(sp_ids)):
        for j in range(i + 1, len(sp_ids)):
            a, b = species_boxes[sp_ids[i]], species_boxes[sp_ids[j]]
            if min(a[2], b[2]) - max(a[0], b[0]) > 0 and min(a[3], b[3]) - max(a[1], b[1]) > 0:
                issues.append(f"species box overlap between {sp_ids[i]} and {sp_ids[j]}")
    for aname, pts in main_arc_pts:
        for sid, sbox in species_boxes.items():
            if any(_pt_box_dist(p, sbox) < 2.0 for p in pts):
                issues.append(f"{aname} touches/clips species {sid}")
        for ltxt, lbox in label_boxes:
            if any(_pt_box_dist(p, lbox) < 2.5 for p in pts):
                issues.append(f"{aname} touches/clips label {ltxt!r}")
    for sname, pts in side_arc_pts:
        for ltxt, lbox in label_boxes:
            if any(_pt_box_dist(p, lbox) < 2.0 for p in pts):
                issues.append(f"side arrow ({sname}) touches/clips label {ltxt!r}")

    audit = {
        "ok": len(issues) == 0,
        "layout": "cycle",
        "files": {"cdxml": str(cdx_path), "png": str(png_path), "svg": str(svg_path)},
        "canvas_pt": [round(vw, 1), round(vh, 1)],
        "species_count": len(species_boxes),
        "issues": issues,
    }
    (out_dir / "audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    return audit


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.stderr.write("Usage: cycle_draw.py <spec.json> <out_dir> [dpi]\n")
        sys.exit(2)
    res = render_cycle(Path(sys.argv[1]), Path(sys.argv[2]), dpi=int(sys.argv[3]) if len(sys.argv) > 3 else 300)
    print(f"CYCLE {'PASS' if res['ok'] else 'FAIL'} | CDXML: {res['files']['cdxml']} | PNG: {res['files']['png']}")
    sys.exit(0 if res["ok"] else 1)
