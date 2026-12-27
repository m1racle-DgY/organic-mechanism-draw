# organic-mechanism-draw

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25690739.svg)](https://doi.org/10.5281/zenodo.25690739)

[English](README.md) | [简体中文](README.zh-CN.md)

An organic chemistry reaction mechanism and circular catalytic cycle drawing skill for AI agents and CLI workflows, built on top of [t-0hmura/reaction-draw](https://github.com/t-0hmura/reaction-draw) (`v2.1.0+` / commit `bcd4b8cc3d`, Apache-2.0) and **Octet Draw** (Apache-2.0).

It generates synchronized editable **ChemDraw (`.cdxml`)**, vector (**`.svg`**), and raster (**`.png`**, default 300 DPI) figures directly from a shorthand JSON specification—without requiring a desktop ChemDraw installation.

## Built On & What's Added

This project uses `t-0hmura/reaction-draw` as the core chemical structure and reaction-layout engine (cloned and patched automatically during `setup`), and adds **4 new modules** plus **3 engine patches**:

### New Modules
1. **Circular Catalytic Cycle Engine (`scripts/cycle_draw.py`)**
   - Adds a dedicated circular cycle renderer (triggered by `"layout": "cycle"`), producing native ChemDraw curved `<arrow>` main arcs, C¹-tangent side arrows (`tangent_entry`, `tangent_exit`, `tangent_u`, `arc`, `s_curve`), color-coded `<fragment>` intermediates, framed product boxes (`"box": true`), and automated overlap checks.
2. **Shorthand Mechanism DSL Compiler (`scripts/mech_compile.py`)**
   - Compiles reusable SMILES `macros`, global `abbrevs` (auto-bound to `[*:N]` dummy atoms), concise curved-arrow strings (`base:11 -> sub:10`, `rad:1 -1> sub:2`, `ox:1-2 -> [ox:1, ox:4]`, `@bend`), and tuple reaction arrows (`["S1", "S2", "-H2O"]`) into validated format-2 JSON.
3. **Curved-Arrow Routing & Collision Post-Processor (`scripts/charge_arrow_post.py`)**
   - Runs a post-render geometric pass accounting for single/double/triple bond widths, atom labels, and neighboring arrows, optimizing aiming angles, relocating colliding charge symbols to open space, and synchronizing `.cdxml`, `.svg`, and `.png`.
4. **Unified CLI & Automated Audit Loop (`scripts/mech_cli.py`)**
   - Combines `setup`, `compile`, `render`, `audit`, `cycle`, and `build` into one CLI with escalating retry modes (`fast → thorough → full`), per-attempt timeout protection (`--step-timeout`, default 180 s), automatic `"layout": "cycle"` dispatch, and a structured `audit.json` report.

### Upstream Engine Patches (`references/reaction_draw_upgrades.patch.txt`)
1. **Canonical Alignment for 4/5-Membered Rings & Linear Species (`molecule_layout.py`, `layout.py`)**
   - Extends the 30° 6-ring/chain lattice to align 4-membered rings at 0°/90°, 5-membered rings with a 0° or 90° edge (preferring fused bridgehead edges), and collinear linear species (e.g., alkynes, nitrilium ions) horizontally at 0°.
2. **Cross-Species Row Baseline Alignment (`layout.py`)**
   - Falls back to matching shared atom maps across consecutive panels even when `species.id` changes, keeping main skeletons level along the row.
3. **ChemDraw Left-Facing Abbreviation Fix (`octet/chemdraw_compat.py`)**
   - Synchronizes left-facing abbreviations (`LabelDisplay="Right"`, e.g., `OMe` → `MeO`, `OEt` → `EtO`) in `.cdxml` to match their visual left-to-right order so ChemDraw attaches the bond to the right atom.

## Examples

### Multi-Step Ionic Fragmentation (`examples/eschenmoser_tanabe.json`)
5 steps, 14 curved arrows:

![Eschenmoser-Tanabe Fragmentation](assets/eschenmoser_tanabe.png)

### Circular Catalytic Cycle (`examples/suzuki_cycle.json`)
Curved main-cycle arcs, tangent entry/exit/U-exchange arrows, color-coded fragments, and framed product box:

![Suzuki-Miyaura Catalytic Cycle](assets/suzuki_cycle.png)

## Requirements

- **Python 3.10+** and **`git`**
- Python packages: **`rdkit`** and **`playwright`** (with Chromium installed)
- Optional: **`uv`**

## Quick Start

### Install as an AI Agent Skill

**macOS / Linux:**
```bash
git clone https://github.com/m1racle-DgY/organic-mechanism-draw.git
cd organic-mechanism-draw
chmod +x install_mac_linux.sh
./install_mac_linux.sh          # Installs to ~/.agents, ~/.claude, and ~/.gemini
# Or install to a single target: ./install_mac_linux.sh claude
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/m1racle-DgY/organic-mechanism-draw.git
cd organic-mechanism-draw
.\install_windows.ps1           # Or: .\install_windows.ps1 -Agent claude
```

### Run from the Command Line

```bash
# 1. Clone and patch the upstream reaction-draw engine (one-time)
python3 organic-mechanism-draw/scripts/mech_cli.py setup --output ./setup_status.json

# 2. Build a multi-step reaction mechanism
python3 organic-mechanism-draw/scripts/mech_cli.py build \
  --input examples/eschenmoser_tanabe.json \
  --output ./out_eschenmoser \
  --dpi 300 \
  --step-timeout 180

# 3. Build a circular catalytic cycle
python3 organic-mechanism-draw/scripts/mech_cli.py build \
  --input examples/suzuki_cycle.json \
  --output ./out_suzuki \
  --dpi 300
```

Each build writes `figure.cdxml`, `figure.png`, `figure.svg`, and `audit.json` to `--output`.

## Repository Structure

```text
organic-mechanism-draw/
├── SKILL.md                                    # Agent skill instructions
├── references/
│   ├── spec_cheatsheet.md                      # Shorthand DSL syntax reference
│   └── reaction_draw_upgrades.patch.txt        # Upstream alignment & ChemDraw compat patch
└── scripts/
    ├── mech_cli.py                             # Unified CLI (setup / compile / render / audit / cycle / build)
    ├── mech_compile.py                         # Shorthand DSL -> format-2 JSON compiler
    ├── charge_arrow_post.py                    # Curved-arrow routing & collision post-processor
    └── cycle_draw.py                           # Circular catalytic cycle CDXML/SVG/PNG engine
examples/
├── eschenmoser_tanabe.json                     # Eschenmoser-Tanabe fragmentation example
└── suzuki_cycle.json                           # Suzuki-Miyaura catalytic cycle example
assets/
├── eschenmoser_tanabe.png
└── suzuki_cycle.png
```

## License & Acknowledgments

Licensed under the **Apache License 2.0**. See `LICENSE` and `NOTICE` for full upstream attributions.

Built on [t-0hmura/reaction-draw](https://github.com/t-0hmura/reaction-draw) (Apache-2.0) and **Octet Draw** (Apache-2.0).
