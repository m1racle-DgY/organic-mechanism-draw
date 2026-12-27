#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SRC="$SCRIPT_DIR/organic-mechanism-draw"
AGENT="${1:-all}"

TARGETS=()
case "$AGENT" in
  all)
    TARGETS=(
      "$HOME/.agents/skills/organic-mechanism-draw"
      "$HOME/.claude/skills/organic-mechanism-draw"
      "$HOME/.gemini/skills/organic-mechanism-draw"
      "$HOME/.gemini/config/skills/organic-mechanism-draw"
      "$HOME/.gemini/antigravity/skills/organic-mechanism-draw"
    )
    ;;
  claude)   TARGETS=("$HOME/.claude/skills/organic-mechanism-draw") ;;
  codex|cursor|agents) TARGETS=("$HOME/.agents/skills/organic-mechanism-draw") ;;
  gemini)   TARGETS=("$HOME/.gemini/skills/organic-mechanism-draw" "$HOME/.gemini/config/skills/organic-mechanism-draw") ;;
  *)
    echo "Usage: $0 [all|claude|codex|cursor|agents|gemini]" >&2
    exit 1
    ;;
esac

for dst in "${TARGETS[@]}"; do
  mkdir -p "$(dirname "$dst")"
  rm -rf "$dst"
  cp -R "$SRC" "$dst"
  echo "Installed -> $dst"
done

echo "Checking Python dependencies (rdkit, playwright + chromium)..."
python3 -c "import rdkit, playwright" 2>/dev/null || {
  echo "Installing rdkit and playwright..."
  pip install rdkit playwright
  python3 -m playwright install chromium
}

CLI="${TARGETS[0]}/scripts/mech_cli.py"
if command -v uv >/dev/null 2>&1; then
  uv run --no-project "$CLI" setup --output /tmp/mech_setup_status.json
else
  python3 "$CLI" setup --output /tmp/mech_setup_status.json
fi
cat /tmp/mech_setup_status.json
echo "Done! organic-mechanism-draw is ready."
