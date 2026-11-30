#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
export PYTHONPATH="${MALMOI_BGE_PYTHONPATH:-$HOME/Documents/malmoi/experiments/embedding_baselines_20261122/python_deps}${PYTHONPATH:+:$PYTHONPATH}"
exec "${MALMOI_BGE_PYTHON:-$HOME/Documents/thesaurus/.venv/bin/python}" services/bge_dense_server.py
