#!/usr/bin/env bash
set -euo pipefail

# Stops only dev server processes launched by scripts/start_dev.sh.
# Does NOT drop databases or delete Docker volumes.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="${REPO_ROOT}/.run"

stop_pid_file() {
  local name="$1"
  local pid_file="${RUN_DIR}/${name}.pid"
  if [[ ! -f "${pid_file}" ]]; then
    echo "${name}: no PID file found."
    return 0
  fi
  local pid
  pid="$(cat "${pid_file}")"
  if kill -0 "${pid}" 2>/dev/null; then
    echo "Stopping ${name} (PID ${pid})..."
    kill "${pid}" 2>/dev/null || true
    for _ in $(seq 1 10); do
      if ! kill -0 "${pid}" 2>/dev/null; then
        break
      fi
      sleep 0.5
    done
    if kill -0 "${pid}" 2>/dev/null; then
      kill -9 "${pid}" 2>/dev/null || true
    fi
  else
    echo "${name}: process ${pid} is not running."
  fi
  rm -f "${pid_file}"
}

stop_pid_file "frontend"
stop_pid_file "backend"

if [[ "${1:-}" == "--with-infra" ]]; then
  echo "Stopping Docker staging containers (volumes preserved)..."
  docker compose -f "${REPO_ROOT}/docker-compose.sales-staging.yml" stop
fi
