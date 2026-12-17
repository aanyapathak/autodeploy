#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export RUN_POSTGRES_INTEGRATION=0
echo "=== 1/3 Running Python tests ==="
python3 -m unittest discover -s tests -v

echo "=== 2/3 Checking Python bytecode ==="
python3 -m py_compile app/service.py app/asgi.py app/smoke.py platform/api.py platform/controller.py platform/store.py

echo "=== 3/3 Running frontend typecheck and production build ==="
cd "$ROOT/web"
npm run typecheck
npm run build
echo "=== ALL VERIFICATION STEPS PASSED ==="
