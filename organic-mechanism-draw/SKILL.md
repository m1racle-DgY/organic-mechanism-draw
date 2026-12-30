---
name: organic-mechanism-draw
description: >-
  Draw publication-grade organic chemistry reaction mechanisms as editable
  ChemDraw .cdxml, 300-DPI .png, and .svg files from text descriptions, named
  reactions, reaction equations, SMILES, or screenshots. Enforces ChemDraw
  canonical bond alignment (30 deg chains/6-rings, 0/90 deg 4-rings, symmetric
  90/0 deg 5-rings, horizontal linear species), zero arrow collisions,
  negative-charge arrow launch without redundant lone pairs (neutral lone pairs
  preserved), proper left-facing ChemDraw substituent attachment, single-row
  layout preference, minimal gain/loss arrow labels, and mandatory visual plus
  CDXML self-audit before delivery.
---

# Organic Mechanism Draw

## Overview

End-to-end publication-grade organic chemistry mechanism drawing pipeline built
on patched `reaction-draw` (Octet Draw + IUPAC layout + native ChemDraw
`.cdxml`) and the v3.1 charge-arrow & canonical-alignment engine.

Accepts **any input form**: natural-language reaction descriptions, named
reactions, reaction equations / SMILES, or hand-drawn / literature screenshots.
Supports ionic, pericyclic, reversible (`⇌`), stereochemical (wedges/dashes,
`E`/`Z`), radical single-electron fishhook (`electrons: 1`), and multi-row /
catalytic-cycle mechanisms.

### Standing Style & Quality Rules (Always Enforced)

1. **Minimal Annotations & Arrow Reagents**: Do NOT add molecule names or
   reaction step titles unless the user explicitly asks for them.
   - **Small molecules, ions, leaving groups & physical conditions** (e.g.,
     `-OH-`, `-H2O`, `H+`, `-N2, -ArSO2-`, `80 °C, 24 h`): write as concise
     `above`/`below` strings so `+`/`-` signs stay tightly integrated with the
     formula; atom-count subscripts and ionic charge superscripts render
     automatically in PNG, SVG, and `.cdxml`.
   - **Complex or long organic reactants/reagents** (e.g., sulfonylhydrazide
     `H2N-NH-SO2Ar`, peracids, organoboranes, Wittig ylides): draw them as
     native ChemDraw `<fragment>` structural formulas directly above/below the
     arrow via `above_species`/`below_species` (with optional tightly aligned
     `suffix` like `", H+"`), auto-extending arrow length and row spacing.
2. **Single-Row First**: Place a reaction pathway on **one single horizontal
   row** by default. Only wrap to multiple rows if genuinely too wide (>6–7
   wide panels), multi-branch, or a catalytic cycle.
3. **Negative Charge vs. Neutral Lone Pairs**: Negatively charged 2e⁻ donors
   launch curved arrows directly from `⊖` (`CircleMinus`) with **no redundant
   lone-pair dots**. Only draw lone pairs on **neutral** donors (e.g., `H₂O`,
   peracid `OH`, oxime `N`).
4. **Canonical Upright Alignment ("摆正 / 摆阵")**: Chains and 6-membered rings
   align strictly on the 30° ChemDraw lattice; 4-membered rings stand squarely
   at 0°/90°; 5-membered rings keep a crisp vertical (90°) or horizontal (0°)
   edge; linear intermediates (e.g., nitrilium ions) lie horizontally at 0°;
   shared skeletons stay level along a common row baseline.
5. **ChemDraw Native Compatibility**: Left-facing abbreviations (`LabelDisplay="Right"`)
   are automatically flipped in `.cdxml` (e.g., `MeO—`, `EtO—`) so ChemDraw
   attaches the bond to the correct atom (`O`), never the trailing letter.
6. **Zero Hand-Tweaking & Mandatory Self-Audit**: Always run automated `audit`
   AND visually inspect `figure.png` with your image viewer / file-read tool (`view_file` / `read_file`) before presenting results.
   If any collision, aiming error, or crooked geometry is found, fix the spec
   topology or general engine rule and re-run `build` — never hand-edit single-
   figure coordinates.

## Dependencies

- **Python 3.10+** (run directly via `python3`, or optionally via `uv run --no-project`).
- Local Python packages used by the engine: `rdkit` and `playwright` (with
  Chromium). `setup` reports exact install commands if either is missing.

## Quick Start

1. Read `references/spec_cheatsheet.md` for the compact DSL syntax, stereochemistry,
   radicals, equilibrium arrows, and common pitfalls.
2. Write the mechanism as a compact DSL JSON file (e.g., `mech_dsl.json`), keeping
   the main substrate's `species.id` consistent across panels.
3. Run the end-to-end `build` command:

```bash
python3 <skill_dir>/scripts/mech_cli.py build \
  --input mech_dsl.json \
  --output ./mech_out \
  --dpi 300 \
  --max-retries 3
```

4. **Mandatory Verification Before Reply**:
   - Confirm `audit.json` has `"ok": true` (exit code 0).
   - Visually inspect `./mech_out/figure.png` with your image viewer / file-read tool (`view_file` / `read_file`) to verify arrow
     aiming, bond/label clearance, upright alignment, and chemical accuracy.
   - Deliver `./mech_out/figure.cdxml` and `./mech_out/figure.png` (and `.svg`
     if requested) to the user.

## Utility Scripts

All commands are exposed through `scripts/mech_cli.py` and write structured
outputs to files (`--output`), keeping stdout concise.

### `setup` — Bootstrap & Patch Local Engine

Clones `t-0hmura/reaction-draw` into `~/.cache/organic-mechanism-draw/reaction-draw`
(or `--cache-dir` / `ORGANIC_MECH_RDRAW_DIR`), checks out the tested commit,
and idempotently applies `references/reaction_draw_upgrades.patch.txt`.

```bash
python3 <skill_dir>/scripts/mech_cli.py setup \
  --output ./setup_status.json
```

### `compile` — Compile Compact DSL & Validate Input

Expands `macros`, `abbrevs`, and arrow shorthands into standard `reaction-draw`
format-2 JSON and runs `--check-input`.

```bash
python3 <skill_dir>/scripts/mech_cli.py compile \
  --input mech_dsl.json \
  --output ./compiled_spec.json
```

### `render` — Render with Auto-Retry & v3.1 Charge-Arrow Engine

Runs patched `reaction-draw` + `scripts/charge_arrow_post.py` v3.1 with up to
`--max-retries` escalating passes (`fast` → `thorough` → `full`).

```bash
python3 <skill_dir>/scripts/mech_cli.py render \
  --spec ./compiled_spec.json \
  --output ./mech_out \
  --dpi 300 \
  --workers 4 \
  --max-retries 3
```

### `audit` — Automated CDXML, Bond-Grid & Arrow Quality Gate

Checks valid CDXML XML, `<scheme>`/`<step>` presence, zero lone pairs on
`CircleMinus` atoms, proper left-facing abbreviations, and canonical bond grid
angles across all panels.

```bash
python3 <skill_dir>/scripts/mech_cli.py audit \
  --raw-dir ./mech_out/_raw \
  --final-dir ./mech_out \
  --output ./mech_out/audit.json
```

### `cycle` — Circular Catalytic Cycle Engine (CDXML + SVG + PNG)

When the user requests a **circular catalytic cycle** (e.g., Suzuki–Miyaura,
Heck, Sonogashira, Buchwald–Hartwig, photoredox), write a cycle JSON spec with
`"layout": "cycle"` (`cycle_nodes`, `main_arcs`, `extra_species`, `side_arrows`,
optional `labels`) and invoke `cycle` (or `build`, which auto-dispatches when
`"layout": "cycle"` is set). Produces native ChemDraw curved `<arrow>` arcs,
tangent entry/exit/U-exchange/S-curve arrows, color-coded `<fragment>` species,
framed product boxes, and automated arc/species collision auditing.

```bash
python3 <skill_dir>/scripts/mech_cli.py cycle \
  --input cycle_spec.json \
  --output ./cycle_out \
  --dpi 300
```

### `build` — Full End-to-End Pipeline

Runs `setup` (if needed) → `compile` → `render` (with automatic retries) →
`audit` in a single command (or dispatches directly to `cycle` when
`"layout": "cycle"` is set in the input JSON).

```bash
python3 <skill_dir>/scripts/mech_cli.py build \
  --input mech_dsl.json \
  --output ./mech_out \
  --dpi 300 \
  --max-retries 3
```

## Error Handling

- **Ambiguous screenshot or chemical description**: Ask a brief clarifying
  question about the substrate/reagent before generating; never invent chemistry.
- **`compile` / `--check-input` failure**: Read the reported panel/atom-map
  error, fix the DSL JSON, and re-run (up to 3 rounds).
- **`render` / `audit` failure**: `build` automatically escalates across up to
  3 search modes (`fast` → `thorough` → `full`). If still blocked after retries
  (e.g., extreme crowding on a 10-step single row), split `"rows"` cleanly or
  simplify panel density and re-run. If unresolved after 3 iterations, report
  the exact `audit.json` diagnostics and ask the user how to proceed.

## Common Mistakes

1. **Placing `expected_stereo` inside a panel object**: Always put racemic /
   unspecified stereocenter overrides at the **top level** of the JSON (e.g.,
   `"expected_stereo": {"S2.sub:6": "unspecified"}`).
2. **Changing `species.id` on every step**: Keep the main substrate's `id`
   consistent (e.g., `"sub"`) across panels whenever feasible so the layout
   engine preserves skeleton orientation and horizontal baseline alignment.
3. **Writing `[C:6]` for an aromatic CH**: Use `[cH:6]` (or explicit `[CH:6]`)
   so RDKit does not interpret it as a carbon radical with radical dots.
4. **Skipping visual inspection**: Never deliver a mechanism solely because
   `audit` exited 0; always open `figure.png` with your image viewer / file-read tool (`view_file` / `read_file`) to inspect
   arrow trajectories, charge readability, and step alignment by eye.
