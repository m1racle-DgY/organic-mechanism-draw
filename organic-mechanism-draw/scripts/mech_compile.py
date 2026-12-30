#!/usr/bin/env python3
"""Compact DSL -> reaction-draw v2 JSON compiler.

Reduces LLM spec token usage by ~50-60% by supporting shared `macros`,
shared `abbrevs`, concise arrow shorthand, and concise reaction-arrow tuples,
while passing through all standard reaction-draw format-2 fields cleanly.
"""
import re


def _parse_arrow_shorthand(expr: str, panel_id: str, idx: int) -> dict:
    """Parse shorthand curved arrow strings:
      "base:11 -> est1:10"              (2e- arrow)
      "rad:1 -1> sub:2"                 (1e- fishhook arrow)
      "ox:1-2 -> [ox:1, ox:4]"          (1,2-migration to new bond)
      "aryl:2#3 -> aryl:2 @-0.45"       (optional @bend)
    """
    bend = None
    if "@" in expr:
        expr, bstr = expr.rsplit("@", 1)
        bend = float(bstr.strip())

    electrons = 2
    if "-1>" in expr:
        src, dst = [x.strip() for x in expr.split("-1>", 1)]
        electrons = 1
    elif "->" in expr:
        src, dst = [x.strip() for x in expr.split("->", 1)]
    else:
        raise ValueError(f"Invalid arrow shorthand in panel {panel_id}: {expr!r}")

    if dst.startswith("[") and dst.endswith("]"):
        dst_val = [x.strip() for x in dst[1:-1].split(",") if x.strip()]
    else:
        dst_val = dst

    arr = {"id": f"{panel_id}_A{idx}", "from": src, "to": dst_val}
    if electrons != 2:
        arr["electrons"] = electrons
    if bend is not None:
        arr["bend"] = bend
    return arr


def compile_compact(spec_in: dict) -> dict:
    """Expand a compact DSL or pass through an already-standard format-2 JSON spec."""
    # If already standard format-2 with no compact shorthands/macros, normalize gently
    abbrevs = spec_in.get("abbrevs", {})
    macros = spec_in.get("macros", {})

    panels = []
    for p in spec_in["panels"]:
        species = []
        for sp in p["species"]:
            smi = sp["smiles"]
            for mk, mv in macros.items():
                smi = smi.replace(mk, mv)
            entry = {"id": sp["id"], "smiles": smi}

            auto_ab = {}
            for m_str, val in abbrevs.items():
                if f"[*:{m_str}]" in smi:
                    auto_ab[str(m_str)] = val
            if sp.get("abbrev"):
                auto_ab.update(sp["abbrev"])
            if auto_ab:
                entry["abbrev"] = auto_ab

            passthrough_sp = (
                "show", "label", "keep_h", "bond_style", "conformation",
                "offset", "rotate", "flip", "xy", "near", "radicals",
                "radical_angles", "ts", "geometry", "oxidation", "cut",
                "residue", "intra_hbonds", "expected_stereo", "independent",
                "projection", "polymer", "polymer_ends",
            )
            for k in passthrough_sp:
                if k in sp:
                    entry[k] = sp[k]
            species.append(entry)

        arrows = []
        for idx, a in enumerate(p.get("arrows", []), 1):
            if isinstance(a, str):
                arrows.append(_parse_arrow_shorthand(a, p["id"], idx))
            else:
                arrows.append(a)

        panel = {"id": p["id"], "species": species}
        if arrows:
            panel["arrows"] = arrows
        for k in ("title", "plus", "texts", "boxes", "hbonds", "angle_exceptions"):
            if k in p and p[k]:
                panel[k] = p[k]
        panels.append(panel)

    rxn_arrows = []
    for ra in spec_in.get("reaction_arrows", []):
        if isinstance(ra, (list, tuple)):
            # ["S1", "S2", "-EtOH", "", "equilibrium"]
            item = {"from": ra[0], "to": ra[1]}
            if len(ra) > 2 and ra[2]:
                item["above"] = ra[2]
            if len(ra) > 3 and ra[3]:
                item["below"] = ra[3]
            if len(ra) > 4 and ra[4]:
                item["kind"] = ra[4]
            rxn_arrows.append(item)
        else:
            item = dict(ra)
            for skey in ("above_species", "below_species"):
                if skey in item and item[skey]:
                    raw_list = item[skey] if isinstance(item[skey], list) else [item[skey]]
                    norm_list = []
                    for rs in raw_list:
                        rs_obj = {"smiles": rs} if isinstance(rs, str) else dict(rs)
                        smi = rs_obj["smiles"]
                        for mk, mv in macros.items():
                            smi = smi.replace(mk, mv)
                        rs_obj["smiles"] = smi
                        auto_ab = {}
                        for m_str, val in abbrevs.items():
                            if f"[*:{m_str}]" in smi:
                                auto_ab[str(m_str)] = val
                        if rs_obj.get("abbrev"):
                            auto_ab.update(rs_obj["abbrev"])
                        if auto_ab:
                            rs_obj["abbrev"] = auto_ab
                        norm_list.append(rs_obj)
                    item[skey] = norm_list
            rxn_arrows.append(item)

    out = {
        "format": 2,
        "name": spec_in.get("name", "mechanism"),
        "source": spec_in.get("source", "User organic reaction mechanism"),
        "colors": spec_in.get("colors", {"element": True}),
        "panels": panels,
        "reaction_arrows": rxn_arrows,
    }
    if "rows" in spec_in:
        out["rows"] = spec_in["rows"]
    else:
        # Single-row-first default unless explicitly wrapped
        out["rows"] = [[p["id"] for p in panels]]

    for k in ("expected_stereo", "drawing", "numbers", "style"):
        if k in spec_in:
            out[k] = spec_in[k]
    return out
