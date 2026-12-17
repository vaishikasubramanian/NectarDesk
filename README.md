# NectarDesk — AI-Powered Support Ticket System CRM

NectarDesk is a full-stack Customer Support Ticket Management System (CRM) built with **FastAPI**, **SQLAlchemy 2**, **PostgreSQL 16**, **Alembic**, **scikit-learn**, **React**, **Vite**, **Tailwind CSS**, and **Recharts**.

---

## Roles & Capabilities

| Role | Scope & Key Capabilities |
| :--- | :--- |
| **Customer** | Public invitation-code sign-up; raise tickets (`title`, `description`, `category`, `priority`, content-validated attachments); view own company's tickets and dashboard overview; add public replies; reopen `Resolved` tickets within 7 days; receive in-app notifications. Strictly isolated from other companies, internal notes, and staff AI metadata. |
| **Support Agent** | View and manage assigned tickets only; update fields and status workflow; add public replies and private internal notes; view local AI Copilot insights (category, priority, sentiment/urgency, reply draft suggestions); search/view Companies, Contacts, and Contact Ticket History (read-only); view own workload dashboard. Cannot reassign tickets (`403`). |
| **Team Lead** | Team-wide visibility across all client companies; manually assign/reassign tickets across Support Agents (including unassigned `New` tickets); create/edit Companies and Contacts; receive SLA breach escalation alerts; view team-wide analytics and per-agent workload dashboard. |
| **Admin** | System-wide oversight; manage internal staff accounts, roles, active states, and Support Agent round-robin availability; generate/revoke company invitation codes; configure priority SLA targets; view system-wide and company-wide dashboard analytics. |

---

## Architecture Highlights

- **Backend (`backend/`):** Python 3.12 + FastAPI (`API → Service → Repository → PostgreSQL`), Argon2id password hashing, HS256 JWT with `token_version` invalidation on password reset, optimistic concurrency locking (`Ticket.version` returning `409 Conflict`), PostgreSQL row-locked round-robin assignment, background SLA breach + 7-day auto-close scheduler, and local in-memory `scikit-learn` TF-IDF pipelines with deterministic rule fallbacks (zero paid external APIs).
- **Frontend (`frontend/`):** React 18 + Vite + Tailwind CSS + Axios + Recharts. In Docker, Nginx serves the compiled SPA and reverse-proxies `/api/` to `backend:8000` (matching Vite's dev `/api` proxy for same-origin API routing).

---

## Clean-Machine Docker Compose Quick Start (Local Evaluation)

### Prerequisites
- Docker Engine & Docker Compose v2 (`docker compose version`)

### 1. Create `.env` from `.env.example`

```bash
cp .env.example .env
```

Edit `.env` before starting:
- Set a strong **`POSTGRES_PASSWORD`** (replace `CHANGE_ME_DB_PASSWORD`).
- Generate distinct 32+ character secrets for **`SECRET_KEY`** and **`INVITATION_PEPPER`** (for example, `python -c "import secrets; print(secrets.token_hex(32))"`).
- Keep **`RUN_SEED_ON_STARTUP=false`** (recommended default).
- **Special characters tip:** In `.env`, wrap values containing `$` or `#` in single quotes (e.g., `POSTGRES_PASSWORD='MyPass$123#xy'`) so Docker Compose treats `$` and `#` literally. Passwords containing `@`, `#`, `:`, `/`, `%`, or `$` are safely URL-encoded internally by SQLAlchemy `URL.create`.

### 2. Build and Start the Stack

```bash
docker compose up --build -d
```

On startup:
- `db` (`postgres:16-alpine`) and `mailpit` (`axllent/mailpit:v1.35.1`) boot and pass healthchecks on the internal Docker network.
- `backend` waits for healthy `db` and `mailpit`, runs `alembic upgrade head` (failing fast if migrations fail), and launches a single Uvicorn worker (`--workers 1`) for the in-process SLA/auto-close scheduler.
- `frontend` (Nginx) serves the production Vite SPA and reverse-proxies `/api/` to `backend:8000`.

### 3. (Optional) Populate Local Demo Data

Demo seeding is disabled by default (`RUN_SEED_ON_STARTUP=false`). To load idempotent non-production evaluation data (companies, all 4 roles, invitation codes, tickets across all lifecycle statuses, SLA states, notifications, and historical resolved tickets for AI reply suggestions), run:

```bash
docker compose exec backend python -m scripts.seed
```

*(Note: `scripts/seed.py` refuses execution when `APP_ENV=production` and never overwrites existing user passwords or SLA targets.)*

### 4. Access the Application & Test Password Reset (Mailpit)

| Service | Host URL | Network Exposure |
| :--- | :--- | :--- |
| **Frontend Application (Nginx SPA + `/api` proxy)** | http://localhost:5173 | Host port `5173` |
| **Backend API & OpenAPI Docs (`/api/v1/health`, `/docs`)** | http://127.0.0.1:8001/docs | Loopback only (`127.0.0.1:8001`) |
| **Mailpit Web Inbox (Password Reset emails)** | http://127.0.0.1:8026 | Loopback only (`127.0.0.1:8026`) |
| **PostgreSQL & Mailpit SMTP** | Internal (`db:5432`, `mailpit:1025`) | Internal Docker network only |

**Testing Forgot Password & Password Reset via Mailpit (after seeding demo data):**
1. Open http://localhost:5173/login and click **Forgot password?** (or browse directly to http://localhost:5173/forgot-password).
2. Submit an active demo account email (for example, `customer.acme@nectardesk.demo` or `admin@nectardesk.demo`). The API always returns a generic response so account existence is never leaked.
3. Open the local Mailpit inbox at http://127.0.0.1:8026, open the **NectarDesk Password Reset** message, and follow the reset link (`/reset-password?token=...`).
4. Enter and confirm a new password (8–128 characters), then sign in with the new password on `/login` (prior JWT sessions and the single-use reset token are invalidated immediately).

### 5. Useful Lifecycle Commands

```bash
# View container status and health
docker compose ps

# Follow backend logs
docker compose logs -f backend

# Stop containers (preserves database and uploaded attachments volumes)
docker compose down

# Stop and remove Compose volumes for a fresh clean-state reset
docker compose down -v
```

---

## Local Evaluation Demo Credentials (`scripts/seed.py`)

Only populated if you explicitly run `python -m scripts.seed` in non-production environments:

- **Default demo password** (unless overridden via `SEED_DEMO_PASSWORD`): `NectarDemo#2026`
- **Admin:** `admin@nectardesk.demo`
- **Team Lead:** `lead@nectardesk.demo`
- **Support Agent 1 (round-robin active):** `agent1@nectardesk.demo`
- **Support Agent 2 (round-robin active):** `agent2@nectardesk.demo`
- **Customer (Acme Cloud Corp):** `customer.acme@nectardesk.demo`
- **Customer (Beacon Retail Ltd):** `customer.beacon@nectardesk.demo`
- **Company Invitation Codes:**
  - `ACME-DEMO-2026` (`Acme Cloud Corp`)
  - `BEACON-DEMO-2026` (`Beacon Retail Ltd`)

---

## Production Deployment Requirements

Production deployments **must not** reuse local development defaults or evaluation credentials:

1. **Credentials & Secrets:** Generate unique high-entropy values for `POSTGRES_PASSWORD`, `SECRET_KEY`, and `INVITATION_PEPPER` (minimum 32 chars; no `CHANGE_ME` strings).
2. **Environment Mode:** Set `APP_ENV=production` and `RUN_SEED_ON_STARTUP=false`. Never run `scripts/seed.py` in production.
3. **Email Delivery:** Configure a real TLS-authenticated SMTP relay (`EMAIL_BACKEND=smtp`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS=true`); do not expose Mailpit or use `EMAIL_BACKEND=console` (`APP_ENV=production` rejects `console` mode at startup).
4. **TLS & Reverse Proxy:** Terminate HTTPS at an edge reverse proxy / load balancer and set `FRONTEND_BASE_URL` to your `https://` public domain so password-reset links use HTTPS.
5. **Backups & Volumes:** Back up PostgreSQL (`pg_data`) and persistent attachment storage (`uploads_data` / `UPLOAD_DIR`) regularly.

---

## Local Development (Without Docker Compose)

### Backend
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate | Linux/macOS: source .venv/bin/activate
pip install -e .
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### Frontend
```bash
cd frontend
npm ci
npm run dev
```

---

## Automated Testing

- **Backend (Pytest — requires a separate disposable PostgreSQL database `nectardesk_test_db`):**
  > **Safety rule:** Always configure `TEST_DATABASE_URL` to point to the dedicated disposable test database (`nectardesk_test_db`). Never point `TEST_DATABASE_URL` at your development database (`nectardesk_db`) or a production database, as test fixtures reset and migrate test tables.

  Windows (PowerShell):
  ```powershell
  backend\.venv\Scripts\python.exe -m pytest backend\tests -v
  ```

  Linux / macOS:
  ```bash
  backend/.venv/bin/python -m pytest backend/tests -v
  ```

- **Frontend (Vitest & Vite production build):**
  ```bash
  cd frontend
  npm test
  npm run build
  ```

---

## Documented Assumptions & AI Transparency

- **Approved Implementation Scope:** Customer sign-up requires an active company invitation code (`Customer` role fixed); internal staff (`Support Agent`, `Team Lead`, `Admin`) belong to the support organization (`users.company_id IS NULL`) while `Customers` are tenant-isolated to their `company_id`. Bonus features (email-to-ticket ingestion, canned responses, CSAT ratings, full audit logs) are excluded from v1.
- **Local AI Models & Non-Overwrite Guard:** Category, priority, and sentiment classifiers use local `scikit-learn` TF-IDF + Logistic Regression trained in memory on startup with deterministic keyword/rule fallbacks; scores are uncertainty heuristics rather than calibrated probabilities. Reply draft suggestions use TF-IDF cosine similarity strictly over same-company resolved/closed public staff replies with PII/credential sanitization and fallback templates. AI never silently overwrites staff-reviewed fields or auto-sends customer replies. (Non-leaked 6-fold CV sentiment evaluation on the 72-sample seed corpus: 81.94% overall accuracy, 0.8112 macro F1; 88.46% selective accuracy at 36.11% ML coverage.)
