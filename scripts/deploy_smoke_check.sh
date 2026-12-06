#!/usr/bin/env bash
# Release gates for a private candidate. Requires a release manifest.
set -euo pipefail
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$script_dir/release_gate.py" "$@"
