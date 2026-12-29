# Local Development Guide (macOS Apple Silicon & Linux)

## 1. Prerequisites
- Python **3.12** with existing project virtual environment `backend/.venv` (do **not** use Anaconda `base`).
- Node.js **20+** and `npm`.
- Docker Desktop (for PostgreSQL 16 and Mailpit local SMTP sandbox).
- Repository root `.env` configured from `.env.example` (never commit `.env`).

## 2. Quick Start (Recommended)
```bash
bash scripts/start_dev.sh
```
The launcher:
- Verifies `.env`, Docker daemon, and `backend/.venv`.
- Starts `docker-compose.sales-staging.yml` (`postgres` on `127.0.0.1:5432`, `mailpit` on `127.0.0.1:1025` / `127.0.0.1:8025`).
- Waits for PostgreSQL health and runs `alembic upgrade head`.
- Starts backend (`uvicorn --reload`) and frontend (`npm run dev`) without duplicating already-running processes or overwriting `.env`.

Stop servers (keeping database volumes intact):
```bash
bash scripts/stop_dev.sh
# Also stop Docker containers without deleting volumes:
bash scripts/stop_dev.sh --with-infra
```

## 3. Manual Startup Commands
Infrastructure:
```bash
docker compose -f docker-compose.sales-staging.yml up -d
```

Backend:
```bash
cd backend
source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Frontend:
```bash
cd frontend
npm install
npm run dev
```

## 4. Local Service URLs
| Service | URL |
|---|---|
| Frontend | http://localhost:5173 |
| Backend API | http://127.0.0.1:8000 |
| Swagger Docs | http://127.0.0.1:8000/docs |
| Backend Readiness | http://127.0.0.1:8000/health/ready |
| Mailpit Web Inbox | http://127.0.0.1:8025 |

## 5. Regenerating Synthetic Analytics Fixtures
```bash
backend/.venv/bin/python scripts/generate_test_fixtures.py
```
Outputs clearly fictional CSV datasets into `evaluation/fixtures/analytics/`:
- `sales_demo.csv` (16 rows, missing values + duplicate row)
- `monthly_revenue.csv` (12 rows, ad spend & monthly revenue)
- `regional_performance.csv` (12 rows, regional quarterly performance)
- `customer_orders.csv` (12 rows, segment & payment breakdown)

## 6. Email Safety (Mailpit Sandbox)
- Local SMTP sandbox runs on `127.0.0.1:1025` with web inbox at `http://127.0.0.1:8025`.
- The Admin QA Console inspects `SMTP_HOST`; if configured to a non-loopback host, send tests are disabled and flagged with a warning status.
- Human approval (`sales_rep` or `admin`) remains mandatory before sending any customer email.

## 7. Complete Validation Commands
Backend:
```bash
cd backend
source .venv/bin/activate
python -m compileall -q app tests
python -m pytest -q --tb=short
alembic current
```

Frontend:
```bash
cd frontend
npm run lint
npm run typecheck
npm test
npm run build
```

## 8. Authentication Note
JWT tokens are verified server-side (`backend/app/core/auth.py`) and stored **strictly in React memory** on the frontend (never `localStorage`, `sessionStorage`, URLs, logs, or exported QA reports). The **Testing & QA** tab is visible only to `admin` users and independently protected with HTTP `403` on every `/api/v1/admin/qa/*` backend endpoint.
