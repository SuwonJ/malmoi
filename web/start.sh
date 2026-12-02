#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
cmake --preset team
cmake --build --preset team --target malmoi_web mallangi_web
exec python3 web/launch.py "$@"
