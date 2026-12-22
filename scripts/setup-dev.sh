#!/usr/bin/env bash
set -euo pipefail

# Idempotent developer environment setup for the NTN OSS stack (macOS / Linux).
# Usage:
#   ./scripts/setup-dev.sh
#   ./scripts/setup-dev.sh --skip-deps   # Skip npm/pip installs (Docker-only setup)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

SKIP_DEPS=0
for arg in "$@"; do
  case "$arg" in
    --skip-deps) SKIP_DEPS=1 ;;
    -h|--help)
      echo "Usage: $0 [--skip-deps]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

echo "==> Setting up NTN OSS dev environment in $ROOT_DIR"

# 1. Check required tools
for cmd in docker node npm python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: Required tool '$cmd' not found on PATH." >&2
    exit 1
  fi
done

if ! docker compose version >/dev/null 2>&1; then
  echo "ERROR: 'docker compose' plugin is required." >&2
  exit 1
fi

echo "  [ok] docker, docker compose, node, npm, python3 found"

# 2. Ensure .env exists (never overwrite)
if [ ! -f ".env" ]; then
  if [ -f ".env.example" ]; then
    cp ".env.example" ".env"
    echo "  [created] .env from .env.example"
  else
    echo "WARNING: .env.example not found; create .env manually." >&2
  fi
else
  echo "  [ok] .env already exists"
fi

# 3. Ensure .local-secrets exist (64-char hex, never overwrite)
mkdir -p ".local-secrets"
chmod 700 ".local-secrets"

gen_secret() {
  local target="$1"
  local mode="$2"
  if [ -d "$target" ]; then
    rmdir "$target"
  fi
  if [ ! -f "$target" ] || [ ! -s "$target" ]; then
    python3 -c "import secrets; print(secrets.token_hex(32), end='')" > "$target"
    chmod "$mode" "$target"
    echo "  [created] $target"
  else
    echo "  [ok] $target already exists"
  fi
}

gen_secret ".local-secrets/jwt-signing-key" 600

# 4. Optionally install local dependencies
if [ "$SKIP_DEPS" -eq 0 ]; then
  echo "==> Installing frontend dependencies..."
  npm --prefix frontend install

  if [ ! -d ".venv" ]; then
    echo "==> Creating Python virtual environment (.venv)..."
    python3 -m venv .venv
  fi
  echo "==> Installing backend Python dependencies in .venv..."
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -e backend debugpy pytest
else
  echo "==> Skipping local npm/pip installs (--skip-deps)"
fi

cat <<'EOF'

==> Dev environment ready!

Next steps:
  1. Start the full stack:
       docker compose up -d --build
  2. Create a local operator account (first time only):
       docker compose exec backend python3 -m backend.core.create_user
  3. (Optional) Start backend services with VS Code Docker debugging:
       docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d \
         backend order-relay order-orchestrator activation_stub inventory-api inventory-reconciliation trace-collector
     Then press F5 in VS Code with "Docker: Debug ALL Backend Services".

URLs:
  Frontend UI:  http://localhost:4200
  Backend API:  http://localhost:8000/docs
  Grafana:      http://localhost:3000
  Prometheus:   http://localhost:9090
EOF
