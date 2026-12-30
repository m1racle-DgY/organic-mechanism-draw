#!/usr/bin/env python3
"""Unified CLI for the organic-mechanism-draw skill.

Subcommands:
  setup   - Verify dependencies, clone/cache t-0hmura/reaction-draw, and apply engine patches.
  compile - Compile compact DSL or v2 JSON to validated reaction-draw format-2 JSON.
  render  - Run patched reaction-draw + v3.1 charge_arrow_post.py with automated retries.
  audit   - Run full CDXML, bond-grid alignment, and charge-arrow clearance/aim audit.
  build   - End-to-end: setup (if needed) -> compile -> render -> audit.

All subcommands write structured outputs to files via --output and print concise status lines.
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
PATCH_FILE = SKILL_ROOT / "references" / "reaction_draw_upgrades.patch.txt"
UPSTREAM_REPO = "https://github.com/t-0hmura/reaction-draw.git"
UPSTREAM_COMMIT = "bcd4b8cc3d0df0798b53314d8ec87e9898875516"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "organic-mechanism-draw" / "reaction-draw"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import charge_arrow_post
import cycle_draw
import mech_compile

NUM_RE = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?', re.I)


def _nums(s: str) -> list[float]:
    return [float(v) for v in NUM_RE.findall(s or "")]


def _resolve_rdraw_dir(cache_dir: str | None) -> Path:
    if cache_dir:
        return Path(cache_dir).expanduser().resolve()
    env_dir = os.environ.get("ORGANIC_MECH_RDRAW_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return DEFAULT_CACHE_DIR


def _is_patched(rdraw_dir: Path) -> bool:
    mol_lay = rdraw_dir / "skills" / "reaction-draw" / "scripts" / "molecule_layout.py"
    spec_d = rdraw_dir / "skills" / "reaction-draw" / "scripts" / "spec_data.py"
    compat = rdraw_dir / "skills" / "reaction-draw" / "scripts" / "octet" / "chemdraw_compat.py"
    octet_d = rdraw_dir / "skills" / "reaction-draw" / "scripts" / "octet" / "octet_draw.py"
    if not all(p.is_file() for p in (mol_lay, spec_d, compat, octet_d)):
        return False
    return (
        "_is_all_linear" in mol_lay.read_text(encoding="utf-8")
        and "_parse_arrow_species" in spec_d.read_text(encoding="utf-8")
        and "flipped_abbrevs" in compat.read_text(encoding="utf-8")
        and "_TRAILING_CHARGE_RE" in octet_d.read_text(encoding="utf-8")
    )


def do_setup(rdraw_dir: Path) -> dict:
    status = {
        "rdraw_dir": str(rdraw_dir),
        "rdkit_ok": False,
        "playwright_ok": False,
        "repo_ready": False,
        "patched": False,
        "notes": [],
    }
    try:
        import rdkit  # noqa: F401
        status["rdkit_ok"] = True
    except ImportError:
        status["notes"].append("rdkit missing: install with `uv pip install --system rdkit` or `pip install rdkit`")

    try:
        import playwright  # noqa: F401
        status["playwright_ok"] = True
    except ImportError:
        status["notes"].append("playwright missing: install with `pip install playwright && playwright install chromium`")

    scripts_dir = rdraw_dir / "skills" / "reaction-draw" / "scripts"
    if not scripts_dir.is_dir():
        rdraw_dir.parent.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(
            ["git", "clone", UPSTREAM_REPO, str(rdraw_dir)],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"git clone failed: {res.stderr.strip()}")
        chk = subprocess.run(
            ["git", "-C", str(rdraw_dir), "checkout", UPSTREAM_COMMIT],
            capture_output=True, text=True,
        )
        if chk.returncode == 0:
            status["notes"].append(f"Pinned upstream reaction-draw to {UPSTREAM_COMMIT[:10]}")
        else:
            status["notes"].append("Using upstream HEAD (commit checkout unavailable)")

    status["repo_ready"] = scripts_dir.is_dir()

    if status["repo_ready"]:
        if _is_patched(rdraw_dir):
            status["patched"] = True
            status["notes"].append("Engine patches already applied")
        else:
            if not PATCH_FILE.is_file():
                raise RuntimeError(f"Missing patch file: {PATCH_FILE}")
            # Reset tracked files first so upgrading from an older patch applies cleanly
            subprocess.run(
                ["git", "-C", str(rdraw_dir), "checkout", "--", "."],
                capture_output=True, text=True,
            )
            ap = subprocess.run(
                ["git", "-C", str(rdraw_dir), "apply", "--whitespace=nowarn", str(PATCH_FILE)],
                capture_output=True, text=True,
            )
            if ap.returncode != 0:
                raise RuntimeError(f"Failed to apply engine patch: {ap.stderr.strip()}")
            status["patched"] = _is_patched(rdraw_dir)
            status["notes"].append("Applied reaction_draw_upgrades.patch.txt cleanly")

    status["ok"] = all((status["rdkit_ok"], status["playwright_ok"], status["repo_ready"], status["patched"]))
    return status


def cmd_setup(args: argparse.Namespace) -> int:
    rdraw_dir = _resolve_rdraw_dir(args.cache_dir)
    info = do_setup(rdraw_dir)
    out = Path(args.output).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Setup {'OK' if info['ok'] else 'INCOMPLETE'}. Status written to: {out}")
    return 0 if info["ok"] else 1


def do_compile(input_path: Path, output_path: Path, rdraw_dir: Path) -> dict:
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    compiled = mech_compile.compile_compact(raw)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(compiled, indent=2, ensure_ascii=False), encoding="utf-8")

    draw_script = rdraw_dir / "skills" / "reaction-draw" / "scripts" / "draw_figure.py"
    chk = subprocess.run(
        [sys.executable, str(draw_script), "--check-input", str(output_path)],
        capture_output=True, text=True,
    )
    return {
        "ok": chk.returncode == 0,
        "spec_path": str(output_path),
        "panels": len(compiled["panels"]),
        "rows": compiled.get("rows"),
        "check_input_stdout": chk.stdout.strip(),
        "check_input_stderr": chk.stderr.strip(),
    }


def cmd_compile(args: argparse.Namespace) -> int:
    rdraw_dir = _resolve_rdraw_dir(args.cache_dir)
    info = do_compile(Path(args.input).expanduser().resolve(), Path(args.output).expanduser().resolve(), rdraw_dir)
    if not info["ok"]:
        sys.stderr.write(f"Spec check failed:\n{info['check_input_stdout']}\n{info['check_input_stderr']}\n")
        return 1
    print(f"Success! Validated spec ({info['panels']} panels) written to: {info['spec_path']}")
    return 0


def _run_rdraw_once(spec_path: Path, raw_dir: Path, rdraw_dir: Path, dpi: int, workers: int, mode: str, step_timeout: int = 180) -> tuple[int, str]:
    scripts_dir = rdraw_dir / "skills" / "reaction-draw" / "scripts"
    if mode == "fast":
        tuning = (
            "draw_figure.ROOM_DRAWS = 0\n"
            "draw_figure.SECOND_ROUNDS = 1\n"
            "draw_figure.FIRST_RANKS = (3, 5)\n"
            "draw_figure.MAX_RETRY_DRAWS = 12\n"
            "draw_figure._near_count = lambda *a, **kw: 0\n"
        )
    elif mode == "thorough":
        tuning = (
            "draw_figure.ROOM_DRAWS = 0\n"
            "draw_figure.SECOND_ROUNDS = 2\n"
            "draw_figure.FIRST_RANKS = (3, 5, 8)\n"
            "draw_figure.MAX_RETRY_DRAWS = 24\n"
            "draw_figure._near_count = lambda *a, **kw: 0\n"
        )
    else:
        tuning = ""

    code = (
        f"import sys\n"
        f"sys.path.insert(0, {str(scripts_dir)!r})\n"
        f"import draw_figure\n"
        f"{tuning}"
        f"status, lines = draw_figure.run({str(spec_path)!r}, {str(raw_dir)!r}, dpi={int(dpi)})\n"
        f"for l in lines:\n"
        f"    print(l)\n"
        f"sys.exit(status)\n"
    )
    env = dict(os.environ, REACTION_DRAW_WORKERS=str(workers))
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
            timeout=step_timeout if step_timeout > 0 else None,
        )
        return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, (
            f"TIMEOUT: reaction-draw mode='{mode}' exceeded {step_timeout}s. "
            "Hint: split dense panels across 'rows' or assign a distinct species.id "
            "when a ring-cleavage/rearrangement shifts substituents sharply."
        )


def do_audit(raw_dir: Path, final_dir: Path) -> dict:
    cdxml_path = final_dir / "figure.cdxml"
    png_path = final_dir / "figure.png"
    svg_path = final_dir / "figure.svg"
    state_path = raw_dir / ".state.json"

    issues = []
    if not cdxml_path.is_file():
        issues.append("missing figure.cdxml")
    if not png_path.is_file():
        issues.append("missing figure.png")
    if not svg_path.is_file():
        issues.append("missing figure.svg")
    if issues:
        return {"ok": False, "issues": issues}

    # 1. CDXML structural & chemical checks
    raw_cdx = cdxml_path.read_text(encoding="utf-8")
    root = ET.fromstring(raw_cdx[raw_cdx.find("<CDXML"):])

    # Build bond connectivity first so we know node degrees and safe bond orders
    node_pos = {}
    for n in root.iter("n"):
        pts = _nums(n.get("p"))
        if n.get("id") and len(pts) >= 2:
            node_pos[n.get("id")] = (pts[0], pts[1])

    cdx_bonds = []
    node_deg: dict[str, int] = {}
    for b in root.iter("b"):
        if b.get("Visible") == "no":
            continue
        b1, b2 = b.get("B"), b.get("E")
        p1, p2 = node_pos.get(b1), node_pos.get(b2)
        try:
            order = int(float(b.get("Order") or 1))
        except ValueError:
            order = 1
        if p1 and p2:
            cdx_bonds.append((p1, p2, order))
            node_deg[b1] = node_deg.get(b1, 0) + 1
            node_deg[b2] = node_deg.get(b2, 0) + 1

    bad_right_labels = []
    for n in root.iter("n"):
        nid = n.get("id")
        t = n.find("t")
        if (
            t is not None
            and n.get("LabelDisplay") == "Right"
            and t.get("InterpretChemically") == "no"
            and node_deg.get(nid, 0) > 0
        ):
            txt = "".join(s.text or "" for s in t.findall("s"))
            if txt in ("OMe", "OEt", "OPr", "OBu", "OBn", "CO2Me", "CO2Et", "NH2", "OH", "OH2"):
                bad_right_labels.append(txt)

    minus_nodes = set()
    minus_positions = []
    lps = []
    for g in root.iter("graphic"):
        st = g.get("SymbolType")
        bb = _nums(g.get("BoundingBox"))
        if st == "CircleMinus" and len(bb) >= 4:
            rep = g.find("represent")
            obj = rep.get("object") if rep is not None else None
            if obj:
                minus_nodes.add(obj)
            minus_positions.append((obj, (bb[0], bb[1])))
        elif st == "LonePair" and len(bb) >= 4:
            lps.append(((bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0))

    overlapping_charges = []
    for obj, cpos in minus_positions:
        min_d = min(
            (charge_arrow_post._bond_dist(cpos, p1, p2, order) - charge_arrow_post.CIRCLE_R for p1, p2, order in cdx_bonds),
            default=99.0,
        )
        if min_d < 0.5:
            overlapping_charges.append({"node": obj, "min_clear_pt": round(min_d, 2)})

    bad_lp_on_minus = sum(
        1 for nid in minus_nodes if nid in node_pos
        for lp in lps if math.dist(node_pos[nid], lp) < 10.5
    )
    curved = [a for a in root.iter("arrow") if a.get("AngularSize")]
    bad_arrows = [
        a.get("id") for a in curved
        if not (a.get("Head3D") and a.get("Tail3D") and a.get("Center3D"))
    ]
    schemes = list(root.iter("scheme"))
    steps = list(root.iter("step"))

    if bad_lp_on_minus > 0:
        issues.append(f"{bad_lp_on_minus} redundant LonePair graphic(s) remain on negatively charged atoms")
    if overlapping_charges:
        issues.append(f"CircleMinus overlaps bond(s) in final CDXML: {overlapping_charges}")
    if bad_arrows:
        issues.append(f"curved arrows missing 3D geometry: {bad_arrows}")
    if not schemes or not steps:
        issues.append("missing <scheme> or <step> elements in CDXML")
    if bad_right_labels:
        issues.append(f"unflipped left-facing ChemDraw abbreviations: {bad_right_labels}")

    # 2. Upstream reaction-draw check status & canonical bond-angle audit
    rdraw_pass = None
    rdraw_fixes = []
    off_grid_species = []
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        summary = state.get("summary") or []
        rdraw_pass = any("RESULT: all checks pass" in line for line in summary)
        rdraw_fixes = [line.strip() for line in summary if line.strip().startswith("FIX ")]
        only_resolved_charge_overlap = (
            not rdraw_pass
            and len(rdraw_fixes) > 0
            and all(f.startswith("FIX overlap_charge:") for f in rdraw_fixes)
            and len(overlapping_charges) == 0
        )
        if not rdraw_pass and not only_resolved_charge_overlap:
            issues.append(f"reaction-draw checks failed: {rdraw_fixes or ['see .state.json']}")

        atoms = (state.get("report") or {}).get("atoms") or {}
        metals = {"Pd", "Pt", "Ni", "Fe", "Ru", "Rh", "Ir", "Cu", "Co", "Mn", "Cr", "Mo", "W", "Ti", "Zr", "Os"}
        geom_species = set()
        for pan in (state.get("resolved") or {}).get("panels") or []:
            for mg in pan.get("metal_geometry") or []:
                c_ref = mg.get("center") or ""
                if ":" in c_ref:
                    geom_species.add(c_ref.split(":")[0])
            for a_item in pan.get("atoms") or []:
                if (a_item.get("el") or a_item.get("symbol") or a_item.get("element")) in metals:
                    ref_s = a_item.get("species") or (a_item.get("ref") or "").split(":")[0]
                    if ref_s:
                        geom_species.add(ref_s)
            sp_bonds: dict[str, list[float]] = {}
            sp_adj: dict[str, dict[str, set[str]]] = {}
            for b in pan.get("bonds") or []:
                a1, a2 = b.get("a") or b.get("from"), b.get("b") or b.get("to")
                if a1 in atoms and a2 in atoms and "x_pt" in atoms[a1] and "x_pt" in atoms[a2]:
                    p1, p2 = atoms[a1], atoms[a2]
                    deg = math.degrees(math.atan2(-(p2["y_pt"] - p1["y_pt"]), p2["x_pt"] - p1["x_pt"])) % 180.0
                    sp = a1.split(":")[0]
                    sp_bonds.setdefault(sp, []).append(deg)
                    sp_adj.setdefault(sp, {}).setdefault(a1, set()).add(a2)
                    sp_adj.setdefault(sp, {}).setdefault(a2, set()).add(a1)
            for sp, degs in sp_bonds.items():
                if sp in geom_species:
                    continue
                adj = sp_adj.get(sp, {})
                has_45 = _has_ring_size(adj, {4, 5})
                if has_45:
                    if not any(min(abs(d - t), 180.0 - abs(d - t)) <= 2.5 for d in degs for t in (0.0, 90.0)):
                        off_grid_species.append({"species": sp, "reason": "4/5-ring missing 0/90 deg edge"})
                else:
                    max_off = max(min(d % 30.0, 30.0 - (d % 30.0)) for d in degs)
                    if max_off > 3.0:
                        off_grid_species.append({"species": sp, "max_off30_deg": round(max_off, 1)})
        if off_grid_species:
            issues.append(f"off-grid tilted species detected: {off_grid_species}")

    return {
        "ok": len(issues) == 0,
        "files": {
            "cdxml": str(cdxml_path),
            "png": str(png_path),
            "svg": str(svg_path),
        },
        "cdxml_stats": {
            "circle_minus": len(minus_nodes),
            "neutral_lone_pairs": len(lps),
            "bad_lp_on_minus": bad_lp_on_minus,
            "overlapping_charges": overlapping_charges,
            "curved_arrows": len(curved),
            "steps": len(steps),
            "bad_right_labels": bad_right_labels,
        },
        "rdraw_all_checks_pass": rdraw_pass,
        "rdraw_fixes": rdraw_fixes,
        "off_grid_species": off_grid_species,
        "issues": issues,
    }


def _has_ring_size(adj: dict[str, set[str]], sizes: set[int]) -> bool:
    nodes = list(adj)
    for start in nodes:
        stack = [(start, [start])]
        while stack:
            cur, path = stack.pop()
            for nb in adj.get(cur, ()):
                if nb == start and len(path) in sizes:
                    return True
                if nb not in path and len(path) < max(sizes):
                    stack.append((nb, path + [nb]))
    return False


def do_render(spec_path: Path, out_dir: Path, rdraw_dir: Path, dpi: int, workers: int, max_retries: int, step_timeout: int = 180) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    modes = ["fast", "thorough", "full"][:max(1, min(max_retries, 3))]
    attempts = []
    t_start = time.time()

    for attempt_idx, mode in enumerate(modes, 1):
        t0 = time.time()
        r_rc, r_log = _run_rdraw_once(spec_path, raw_dir, rdraw_dir, dpi=dpi, workers=workers, mode=mode, step_timeout=step_timeout)
        t1 = time.time()
        fixes = [l.strip() for l in r_log.splitlines() if l.strip().startswith("FIX ")]

        # Run charge_arrow_post whenever figure.cdxml was emitted AND either rdraw passed OR
        # only failed overlap_charge (which post-processing resolves by removing LP & relocating CircleMinus)
        recoverable = (r_rc == 0) or (len(fixes) > 0 and all(f.startswith("FIX overlap_charge:") for f in fixes))
        post_rc = 1
        if recoverable and (raw_dir / "figure.cdxml").is_file():
            post_rc = charge_arrow_post.apply_charge_arrows(raw_dir, out_dir, dpi=dpi)
        t2 = time.time()

        audit_res = do_audit(raw_dir, out_dir) if (recoverable and post_rc == 0) else {"ok": False, "issues": fixes or ["render or post-audit failed"]}
        attempts.append({
            "attempt": attempt_idx,
            "mode": mode,
            "rdraw_rc": r_rc,
            "post_rc": post_rc,
            "audit_ok": audit_res["ok"],
            "rdraw_s": round(t1 - t0, 1),
            "post_s": round(t2 - t1, 1),
            "rdraw_fixes": fixes,
            "timed_out": r_rc == 124,
            "issues": [r_log] if r_rc == 124 else audit_res.get("issues", []),
        })
        if (post_rc == 0 and audit_res["ok"]) or r_rc == 124:
            break

    summary = {
        "ok": bool(attempts and attempts[-1]["audit_ok"]),
        "total_s": round(time.time() - t_start, 1),
        "raw_dir": str(raw_dir),
        "out_dir": str(out_dir),
        "attempts": attempts,
    }
    (out_dir / "render_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def cmd_render(args: argparse.Namespace) -> int:
    rdraw_dir = _resolve_rdraw_dir(args.cache_dir)
    out_dir = Path(args.output).expanduser().resolve()
    summary = do_render(
        Path(args.spec).expanduser().resolve(),
        out_dir,
        rdraw_dir,
        dpi=args.dpi,
        workers=args.workers,
        max_retries=args.max_retries,
        step_timeout=args.step_timeout,
    )
    if not summary["ok"]:
        sys.stderr.write(f"Render failed after {len(summary['attempts'])} attempt(s). See {out_dir / 'render_summary.json'}\n")
        return 1
    print(f"Success! Rendered in {summary['total_s']}s -> {out_dir / 'figure.cdxml'} & {out_dir / 'figure.png'}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    res = do_audit(Path(args.raw_dir).expanduser().resolve(), Path(args.final_dir).expanduser().resolve())
    out = Path(args.output).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Audit {'PASS' if res['ok'] else 'FAIL'}. Report written to: {out}")
    return 0 if res["ok"] else 1


def cmd_cycle(args: argparse.Namespace) -> int:
    res = cycle_draw.render_cycle(
        Path(args.input).expanduser().resolve(),
        Path(args.output).expanduser().resolve(),
        dpi=args.dpi,
    )
    if not res["ok"]:
        sys.stderr.write(f"Cycle FAILED audit: {res['issues']}\n")
        return 1
    print(f"CYCLE PASS | CDXML: {res['files']['cdxml']} | PNG: {res['files']['png']}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    in_path = Path(args.input).expanduser().resolve()
    raw_in = json.loads(in_path.read_text(encoding="utf-8"))
    if raw_in.get("layout") == "cycle":
        return cmd_cycle(args)

    rdraw_dir = _resolve_rdraw_dir(args.cache_dir)
    out_dir = Path(args.output).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Auto-setup if not yet cached/patched
    if not _is_patched(rdraw_dir):
        setup_res = do_setup(rdraw_dir)
        if not setup_res["ok"]:
            sys.stderr.write(f"Setup failed: {setup_res['notes']}\n")
            return 1

    # 2. Compile & validate spec
    compiled_path = out_dir / "compiled_spec.json"
    comp_res = do_compile(in_path, compiled_path, rdraw_dir)
    if not comp_res["ok"]:
        sys.stderr.write(f"Spec validation failed:\n{comp_res['check_input_stdout']}\n{comp_res['check_input_stderr']}\n")
        return 1

    # 3. Render with automated retries + v3.1 charge arrow post-processing
    render_res = do_render(
        compiled_path, out_dir, rdraw_dir,
        dpi=args.dpi, workers=args.workers, max_retries=args.max_retries, step_timeout=args.step_timeout,
    )

    # 4. Final audit report
    audit_res = do_audit(out_dir / "_raw", out_dir)
    audit_path = out_dir / "audit.json"
    audit_path.write_text(json.dumps({"render": render_res, "audit": audit_res}, indent=2, ensure_ascii=False), encoding="utf-8")

    if not (render_res["ok"] and audit_res["ok"]):
        sys.stderr.write(f"Build FAILED audit. Issues: {audit_res['issues']}. Full report: {audit_path}\n")
        return 1

    print(
        f"BUILD PASS ({render_res['total_s']}s) | "
        f"CDXML: {out_dir / 'figure.cdxml'} | "
        f"PNG: {out_dir / 'figure.png'} | "
        f"Audit: {audit_path}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Organic chemistry mechanism drawing CLI (organic-mechanism-draw)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_setup = sub.add_parser("setup", help="Check dependencies, clone/cache reaction-draw, and apply engine patches")
    p_setup.add_argument("--cache-dir", default=None, help="Cache path for reaction-draw repo")
    p_setup.add_argument("--output", required=True, help="Output JSON path for setup status")
    p_setup.set_defaults(func=cmd_setup)

    p_comp = sub.add_parser("compile", help="Compile compact DSL or v2 JSON to validated reaction-draw spec")
    p_comp.add_argument("--input", required=True, help="Input DSL or format-2 JSON path")
    p_comp.add_argument("--output", required=True, help="Output validated format-2 JSON path")
    p_comp.add_argument("--cache-dir", default=None)
    p_comp.set_defaults(func=cmd_compile)

    p_ren = sub.add_parser("render", help="Render validated spec to CDXML/SVG/PNG with v3.1 charge-arrow post-processing")
    p_ren.add_argument("--spec", required=True, help="Validated format-2 JSON spec path")
    p_ren.add_argument("--output", required=True, help="Output directory for figure.{cdxml,png,svg}")
    p_ren.add_argument("--dpi", type=int, default=300)
    p_ren.add_argument("--workers", type=int, default=4)
    p_ren.add_argument("--max-retries", type=int, default=3)
    p_ren.add_argument("--step-timeout", type=int, default=180, help="Per-attempt timeout in seconds (0 = unlimited)")
    p_ren.add_argument("--cache-dir", default=None)
    p_ren.set_defaults(func=cmd_render)

    p_aud = sub.add_parser("audit", help="Run automated CDXML, bond-grid, and charge-arrow audit")
    p_aud.add_argument("--raw-dir", required=True, help="Raw reaction-draw output directory (with .state.json)")
    p_aud.add_argument("--final-dir", required=True, help="Final post-processed directory (with figure.{cdxml,png,svg})")
    p_aud.add_argument("--output", required=True, help="Output JSON path for audit report")
    p_aud.set_defaults(func=cmd_audit)

    p_cyc = sub.add_parser("cycle", help="Render circular catalytic cycle (CDXML + SVG + 300-DPI PNG)")
    p_cyc.add_argument("--input", required=True, help="Circular cycle JSON spec path")
    p_cyc.add_argument("--output", required=True, help="Output directory for figure.{cdxml,png,svg} and audit.json")
    p_cyc.add_argument("--dpi", type=int, default=300)
    p_cyc.set_defaults(func=cmd_cycle)

    p_bld = sub.add_parser("build", help="End-to-end: setup (if needed) -> compile -> render -> audit (or cycle)")
    p_bld.add_argument("--input", required=True, help="Input DSL, format-2 JSON, or cycle JSON path")
    p_bld.add_argument("--output", required=True, help="Output directory for figure.{cdxml,png,svg} and audit.json")
    p_bld.add_argument("--dpi", type=int, default=300)
    p_bld.add_argument("--workers", type=int, default=4)
    p_bld.add_argument("--max-retries", type=int, default=3)
    p_bld.add_argument("--step-timeout", type=int, default=180, help="Per-attempt timeout in seconds (0 = unlimited)")
    p_bld.add_argument("--cache-dir", default=None)
    p_bld.set_defaults(func=cmd_build)

    args = parser.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
