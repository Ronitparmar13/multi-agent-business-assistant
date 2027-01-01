# Free Cloud Hosting Guide — Neon + Voroa / Render + Vercel

This deployment uses the **slim 512 MB backend build** ([Dockerfile.slim](../../backend/Dockerfile.slim) + [requirements-slim.txt](../../backend/requirements-slim.txt)) so the full app runs **without PyTorch / sentence-transformers / chromadb** on free tiers:

- **Database**: **Neon** (free serverless Postgres, 1 GB, no 7-day pause)
- **Backend**: **Voroa Free Nano** *(Mumbai, 512 MB RAM, no card)* **or** **Render Free** *(512 MB RAM, `render.yaml` included)*
- **Frontend**: **Vercel Hobby** *(free, same-origin `/api/*` rewrite keeps HttpOnly `maba_session` cookies first-party)*

---

## Step 1 — Neon Postgres (Database)

1. Create a free Neon project (choose a region close to your backend, e.g., **Singapore** for Mumbai/Voroa).
2. Copy the **Connection string** (starts with `postgresql://...sslmode=require`).
   - Our backend automatically converts `postgres://` / `postgresql://` → `postgresql+psycopg://`, so you can paste the Neon URL as-is.
3. Migrations (`alembic upgrade head`) run automatically when the backend container starts.

---

## Step 2 — Backend on **Voroa** (or **Render**)

### Option A: Voroa (`getvoroa.com` — Mumbai, ₹0, no credit card)
1. Click **New Web Service** → connect `Ronitparmar13/multi-agent-business-assistant` (`main` branch).
2. Choose **Docker**:
   - **Dockerfile Path**: `backend/Dockerfile.slim`
   - **Build Context**: `.` (repo root)
   - **Plan**: Free (Nano — 512 MB RAM)
3. Add these environment variables:

| Key | Value |
|---|---|
| `DATABASE_URL` | Your Neon `postgresql://...sslmode=require` URL |
| `SUPPORT_RETRIEVAL_MODE` | `lite` |
| `NVIDIA_API_KEY` | Your NVIDIA API key |
| `OAUTH_COOKIE_SECURE` | `true` |
| `OAUTH_COOKIE_SAMESITE` | `lax` *(use `none` only if skipping the Vercel rewrite)* |
| `ANALYTICS_SANDBOX_MODE` | `subprocess` |
| `ANALYTICS_MAX_MEMORY_MB` | `256` |
| `API_CORS_ORIGINS` | `https://YOUR-VERCEL-APP.vercel.app` |
| `OAUTH_FRONTEND_REDIRECT_URL` | `https://YOUR-VERCEL-APP.vercel.app/` |
| `OAUTH_ADMIN_EMAILS` | Your Google Admin email (if using Google OAuth) |
| `OAUTH_ADMIN_DEFAULT_WORKSPACE_ID` | `ws-main-admin` |
| `GOOGLE_OAUTH_CLIENT_ID` | *(optional — Google Cloud OAuth Client ID)* |
| `GOOGLE_OAUTH_CLIENT_SECRET` | *(optional — Google Cloud OAuth Client Secret)* |
| `GOOGLE_OAUTH_REDIRECT_URI` | `https://YOUR-VERCEL-APP.vercel.app/api/v1/auth/callback/google` |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USERNAME` / `SMTP_PASSWORD` / `SMTP_FROM_EMAIL` | *(optional — real SMTP like Resend/Brevo for sending follow-up emails)* |

4. Deploy and wait until `https://YOUR-BACKEND-DOMAIN/health/ready` returns `{"status":"ready"}`.

### Option B: Render (`render.com` — Blueprint)
1. Click **New → Blueprint** → select `Ronitparmar13/multi-agent-business-assistant`.
2. Render auto-detects [render.yaml](../../render.yaml) (`backend/Dockerfile.slim`, Free plan, `/health/ready`).
3. Fill in the `sync: false` env vars listed above and deploy.

---

## Step 3 — Frontend on **Vercel**

1. Edit [frontend/vercel.json](../../frontend/vercel.json) and replace `REPLACE_WITH_YOUR_BACKEND_DOMAIN` with your live Voroa or Render backend hostname (e.g., `maba-backend.onrender.com` — **no trailing slash**).
2. In Vercel: **Add New → Project** → import `Ronitparmar13/multi-agent-business-assistant`.
   - **Root Directory**: `frontend`
   - **Framework Preset**: `Vite`
   - **Environment Variables**:
     - `VITE_API_BASE_URL` = `` *(leave empty so requests go through Vercel's same-origin `/api/*` rewrite!)*
     - `VITE_ENABLE_DEV_TOKEN_LOGIN` = `false`
3. Deploy! Visit `https://YOUR-VERCEL-APP.vercel.app`.

---

## Step 4 — Promote Your Admin Account (Email Login)

Self-registered email accounts always start as least-privilege `viewer` (`USER`). After signing up once on your live site, promote your admin account directly in the **Neon SQL Editor**:

```sql
-- Replace with your own registered email
INSERT INTO workspace_memberships (id, user_id, workspace_id, role)
SELECT gen_random_uuid()::text, u.id, wm.workspace_id, r.role
FROM users u
JOIN workspace_memberships wm ON wm.user_id = u.id
CROSS JOIN (VALUES ('admin'), ('owner'), ('sales_rep')) AS r(role)
WHERE u.email = 'admin@gmail.com'
ON CONFLICT DO NOTHING;
```

Sign out and sign back in — you'll have the full **ADMIN** console (`Router & Chat`, `Sales Agent`, `Analytics Agent`, `Admin & QA`), and any callback or `Talk to human` request raised by normal end users will route straight into your Admin workspace!

---

## Free-Tier Notes
- **Idle sleep**: Voroa Free and Render Free sleep after ~15 minutes of inactivity; the first request after sleep takes ~15–45 seconds to wake up.
- **Ephemeral filesystem**: Free containers reset local uploaded CSV/XLSX/PDF files on redeploy/restart (database rows, leads, chat threads, hand-offs, and the 96 bundled NovaTech RAG chunks persist safely!).
- **Memory**: `lite` BM25 mode keeps RAM well under 512 MB. For full PyTorch sentence-transformer embeddings locally, keep using the default `backend/Dockerfile` (`SUPPORT_RETRIEVAL_MODE=chroma`).
