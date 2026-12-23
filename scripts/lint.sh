#!/usr/bin/env bash
# Every check from .cursor/rules. Run from the project folder; any finding fails.
#   scripts/lint.sh            all checks (pip-audit and npm audit need the internet)
#   scripts/lint.sh --offline  skips the two audits
set -euo pipefail
cd "$(dirname "$0")/.."
BIN="${EMBER_VENV:-$PWD/.venv}/bin"
export PATH="$PATH:$HOME/.local/opt/node/bin"

"$BIN/ruff" check .
"$BIN/python" -m mypy ember coldboot/cbmodels.py coldboot/projects_cache.py
"$BIN/python" -m bandit -q -c pyproject.toml -r ember coldboot scripts
git ls-files '*.sh' bin/ember | grep -v '^coldboot/stack/' | xargs "$BIN/shellcheck" -S warning
if command -v npm >/dev/null; then
  [ -d node_modules ] || npm ci --ignore-scripts --no-fund --no-audit
  npm run --silent lint
else
  echo "Node is missing, so the page scripts were NOT checked." >&2
  exit 1
fi
if [ "${1:-}" != "--offline" ]; then
  "$BIN/pip-audit" -r requirements.txt --progress-spinner off
  npm audit --audit-level=low
fi
echo "All checks passed."
