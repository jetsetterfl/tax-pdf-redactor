#!/usr/bin/env bash
# Stop Tax PDF Redactor. Any return open in it is cleared from memory.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
command -v uv >/dev/null || { echo "uv is needed. Install it: see https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }
exec uv run -q --frozen --no-dev python launch.py stop
