# Compact Mechanism DSL & `reaction-draw` Format-2 Cheatsheet

## 1. Minimal Compact DSL Template

```json
{
  "name": "claisen_demo",
  "macros": {
    "EST": "[C:2](=[O:3])[*:4]"
  },
  "abbrevs": {
    "4": {"text": "OEt", "element": "O"},
    "9": "Et"
  },
  "panels": [
    {
      "id": "S1",
      "species": [
        {"id": "sub", "smiles": "[H:10][CH2:1]EST"},
        {"id": "base", "smiles": "[O-:11][*:9]"}
      ],
      "arrows": [
        "base:11 -> sub:10",
        "sub:1-10 -> sub:1"
      ]
    },
    {
      "id": "S2",
      "species": [
        {"id": "sub", "smiles": "[CH2-:1]EST"}
      ]
    }
  ],
  "reaction_arrows": [
    ["S1", "S2", "-EtOH"]
  ]
}
```

> **Tip (Step-to-step alignment):** Keep the SAME `species.id` (e.g., `"sub"`) for the main reacting substrate across consecutive panels whenever possible. This maximizes skeleton continuity and baseline alignment.

---

## 2. Arrow Syntax Reference

- **2e⁻ atom → atom**: `"nuc:1 -> elec:2"`
- **2e⁻ bond → atom** (cleavage / π push): `"sub:2=3 -> sub:3"` or `"sub:1-10 -> sub:1"`
- **2e⁻ atom → bond** (π-bond formation / tetrahedral collapse): `"sub:7 -> sub:6-7"`
- **2e⁻ 1,2-migration (bond → new bond between two atoms)**: `"ox:1-2 -> [ox:1, ox:4]"`
  - Note: For Beckmann/Baeyer–Villiger migrations where an atom donates a lone pair concurrently, include both `"ox:4 -> ox:2=4"` and `"ox:1-2 -> [ox:1, ox:4]"` so `arrows_steps` passes cleanly.
- **1e⁻ radical fishhook arrow**: `"rad:1 -1> sub:2"` (or dict `{"id": "A1", "from": "rad:1", "to": "sub:2", "electrons": 1}`)
- **Optional curve bend override**: Append `@0.45` or `@-0.45` to shorthand (only if needed).

---

## 3. Reaction Arrow Types & Minimal Annotations

Standard shorthand tuple: `["FROM", "TO", "ABOVE", "BELOW", "KIND"]`
- Only write **gained/lost species** (`"-H+"`, `"-EtOH"`, `"-NH3, -Cl-"`, `"+H2O"`). Do NOT write step titles or molecule names unless explicitly requested.
- Supported `kind` values:
  - `"single"` (default, `→`)
  - `"equilibrium"` (`⇌`; optional `"ratio": 2.0` in dict form for unequal equilibrium)
  - `"resonance"` (`↔`)
  - `"retrosynthesis"` (`⇒`)
- Summary step (e.g. tautomerization or condensation without curved arrows): use dict `{"from": "S4", "to": "P", "above": "H+", "below": "-H2O", "summary": true}`.
- **Small Molecules, Ions & Conditions (`above`/`below`)**: Write simple gained/lost species and physical conditions as unified `above`/`below` strings (e.g., `"-OH-"`, `"-H2O"`, `"-N2, -ArSO2-"`, `"80 °C, 24 h"`). Leading `+`/`-` signs stay tightly integrated with the formula, while atom-count subscripts (`H2O` → `H₂O`) and ionic charge superscripts (`H+` → `H⁺`, `-OH-` → `-OH⁻`, `-ArSO2-` → `-ArSO₂⁻`, `Cu2+` → `Cu²⁺`) format automatically in PNG, SVG, and `.cdxml`.
- **Complex/Long Organic Reactants Above/Below Arrows (`above_species`/`below_species`)**: For multi-functional or longer organic reagents (e.g. `H2N-NH-SO2Ar`, peracids, boronic acids, Wittig ylides), draw them as native ChemDraw `<fragment>` structures directly above/below the reaction arrow (auto-extending arrow length and row spacing, with automatic atom-map assignment and `macros`/`abbrevs` expansion):
  ```json
  {
    "from": "S3", "to": "S4", "summary": true,
    "above_species": [
      {"smiles": "[NH2:14][NH:15][S:16](=[O:20])(=[O:21])[*:17]", "suffix": ", H+"}
    ],
    "below": "-H2O"
  }
  ```

## 4. Stereochemistry, Radicals & Substituent Abbreviations

- **Chiral centers & wedges/dashes**:
  - Encode stereochemistry directly in SMILES (`[C@H:2]`, `[C@@H:2]`) and optionally specify `"bond_style": {"2-5": "wedge", "2-6": "hash"}` (narrow-end to wide-end atom maps).
  - If an intermediate has a racemic/unspecified stereocenter (e.g. tetrahedral intermediate or betaine), declare it at the **top level** of the JSON (NOT inside the panel):
    ```json
    "expected_stereo": {"S3.sub:6": "unspecified"}
    ```
  - Double-bond `expected_stereo` accepts `"E"` or `"Z"` only (never `"unspecified"`).
- **Radicals**:
  - Use explicit SMILES radical counts (`[CH2:1]` with `"radicals": {"1": 1}` or SMILES `[CH2.:1]` if supported; explicit `"radicals": {"1": 1}` guarantees clean radical dot placement).
- **Abbreviations (`abbrev`)**:
  - Always attach via dummy atom `[*:N]` in SMILES!
  - Heteroatom-attached abbreviations MUST specify `"element"` so element coloring and ChemDraw left-flip work accurately:
    - `{"text": "OMe", "element": "O"}` (automatically flips to `MeO` when pointing left in both PNG & ChemDraw `.cdxml`!)
    - `{"text": "OEt", "element": "O"}` (automatically flips to `EtO` on the left!)
    - Carbon-attached abbreviations can be plain strings: `"Ph"`, `"Me"`, `"Et"`, `"Ar"`, `"Boc"`, `"Ts"`.
- **Single-row vs. Multi-row / Catalytic Cycles**:
  - Default omits `"rows"` → automatically places all panels on **1 single horizontal row**.
  - Only split `"rows": [["S1", "S2", "S3"], ["S4", "S5", "P"]]` if a pathway has > 6–7 wide panels or distinct branches (like benzyne nucleophile prep + benzyne trap).
  - For catalytic cycles, arrange panels in 2–3 rows with explicit `reaction_arrows` linking the last panel back to the first.

---

## 5. Common Pitfalls Avoided by This Pipeline

1. **Never put `expected_stereo` inside a panel object** — it must live at top-level JSON (`"S2.sub:6": "unspecified"`) or on the species dict.
2. **Never manually draw lone pairs on negatively charged atoms** — `charge_arrow_post.py` automatically strips `LonePair` graphics from `CircleMinus` donors and launches arrows directly from `⊖`, while preserving lone pairs on neutral donors (`H₂O`, peracid `OH`, oxime `N`).
3. **Never write bare `[C:6]` for an aromatic CH** — write `[cH:6]` (or explicit `[CH:6]`) so RDKit does not interpret it as a carbon radical.
4. **Never hand-patch coordinates on a single rendered figure** — if `audit` or visual inspection fails, fix the spec topology (e.g. consistent `species.id`, explicit `H`, or splitting overly dense panels) or generalize the engine and re-run `build`.
