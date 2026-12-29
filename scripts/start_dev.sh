#!/usr/bin/env bash
set -euo pipefail

# Safe local development launcher for macOS Apple Silicon / Linux.
# Does NOT overwrite .env and avoids launching duplicate processes.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="${REPO_ROOT}/.run"
mkdir -p "${RUN_DIR}"

if [[ ! -f "${REPO_ROOT}/.env" ]]; then
  echo "ERROR: .env not found at ${REPO_ROOT}/.env"
  echo "Copy .env.example to .env and configure NVIDIA_API_KEY and AUTH_JWT_* first."
  exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: Docker CLI not found. Install/start Docker Desktop first."
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "ERROR: Docker daemon is not running. Start Docker Desktop and retry."
  exit 1
fi

if [[ ! -x "${REPO_ROOT}/backend/.venv/bin/python" ]]; then
  echo "ERROR: backend/.venv not found. Create it with Python 3.12 and install backend/requirements.txt."
  exit 1
fi

echo "Starting PostgreSQL and Mailpit staging containers..."
docker compose -f "${REPO_ROOT}/docker-compose.sales-staging.yml" up -d

echo "Waiting for PostgreSQL readiness..."
for _ in $(seq 1 30); do
  if docker compose -f "${REPO_ROOT}/docker-compose.sales-staging.yml" exec -T postgres \
    pg_isready -q >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

echo "Applying Alembic migrations (upgrade head)..."
(cd "${REPO_ROOT}/backend" && .venv/bin/alembic upgrade head)

start_if_stopped() {
  local name="$1"
  local port="$2"
  local work_dir="$3"
  local pid_file="${RUN_DIR}/${name}.pid"
  local log_file="${RUN_DIR}/${name}.log"
  shift 3

  if [[ -f "${pid_file}" ]] && kill -0 "$(cat "${pid_file}")" 2>/dev/null; then
    echo "${name} already running (PID $(cat "${pid_file}"))."
    return 0
  fi

  if lsof -iTCP:"${port}" -sTCP:LISTEN -t >/dev/null 2>&1; then
    echo "${name} port ${port} is already in use by an existing process; skipping duplicate launch."
    return 0
  fi

  echo "Starting ${name}..."
  (
    cd "${work_dir}"
    nohup "$@" >"${log_file}" 2>&1 &
    echo $! >"${pid_file}"
  )
}

start_if_stopped "backend" 8000 "${REPO_ROOT}/backend" \
  .venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

start_if_stopped "frontend" 5173 "${REPO_ROOT}/frontend" \
  npm run dev

echo ""
echo "Services:"
echo "  Frontend:          http://localhost:5173"
echo "  Backend API:       http://127.0.0.1:8000"
echo "  Swagger Docs:      http://127.0.0.1:8000/docs"
echo "  Backend Readiness: http://127.0.0.1:8000/health/ready"
echo "  Mailpit Inbox:     http://127.0.0.1:8025"
echo "Logs: ${RUN_DIR}/backend.log and ${RUN_DIR}/frontend.log"
echo "Stop with: bash scripts/stop_dev.sh"
