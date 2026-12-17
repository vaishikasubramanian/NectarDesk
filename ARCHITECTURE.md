# NectarDesk — System Architecture Proposal

**Project:** NectarDesk (Project 1: Support Ticket System CRM)
**Source Basis:** `AGENTS.md`, `PROJECT_REQUIREMENTS.md`, `Nectar_Assessment.pdf`
**Document Status:** Implemented Architecture Documentation *(Aligned with codebase and Alembic revision `9c3d7e2a4b1f`)*

---

## 1. High-Level Architecture

NectarDesk follows a **Modular Monolithic Architecture** with a decoupled React Single-Page Application (SPA) frontend, a Python/FastAPI REST backend, a PostgreSQL relational database, an embedded local `scikit-learn` AI module, and local persistent attachment storage—orchestrated together via Docker Compose.

### Architectural Decision: Modular Monolith over Microservices

- **What it does:** Keeps all backend domains (auth, companies/contacts, tickets, round-robin, SLA engine, notifications, dashboard, attachments, and AI) in one cohesive FastAPI codebase separated into clear internal modules, backed by a single PostgreSQL database.
- **Why it is needed:** Support CRM workflows share tight transactional boundaries (e.g., creating a ticket, classifying it with AI, assigning via round-robin with row locks, initializing SLA deadlines, and emitting in-app notifications in one reliable flow).
- **How it works:** HTTP requests enter FastAPI routers, pass through auth/RBAC dependencies, invoke domain service modules, persist data via SQLAlchemy 2 data-access modules in PostgreSQL transactions, and return standardized JSON responses.
- **Alternatives considered:**
  - *Microservices (separate Auth, Ticket, SLA, and AI services):* Introduces network latency, distributed transactions, extra Docker containers, and deployment fragility.
  - *Server-rendered monolith (Jinja2/Django templates):* Weakens SPA interactivity and separates less cleanly than React + FastAPI.
- **Why appropriate:** Delivers clean separation of concerns, ACID transactions, single-command testing (`pytest`), and `< 15 minute` Docker Compose startup suitable for a 7-day internship assessment.

### Overall System Architecture Diagram

```mermaid
flowchart TB
    User["Users (Customer, Support Agent, Team Lead, Admin)"]
    FE["Frontend SPA (React + Vite + Tailwind CSS + Recharts)"]
    API["Backend API Layer (FastAPI Routers + Pydantic + Auth/RBAC Guards)"]
    SVC["Service Layer (Auth, CRM, Ticket, Round-Robin, SLA, Notification, Attachment, Dashboard)"]
    AI["Local AI Module (scikit-learn TF-IDF, Cosine Similarity, Sentiment + Fallback Rules)"]
    BG["In-Process Background Sweep (SLA Breach Escalation & 7-Day Auto-Closure)"]
    DAL["Data Access Layer (SQLAlchemy 2 Repositories)"]
    DB[("PostgreSQL Database (Alembic Migrations)")]
    FS[("Local Attachment Volume (UUID Files Outside Web Root)")]

    User -->|"HTTPS / Browser (Same-Origin)"| FE
    FE -->|"/api via Vite Proxy (Dev) or Nginx (Docker)"| API
    API --> SVC
    SVC --> AI
    SVC --> DAL
    BG --> SVC
    DAL --> DB
    SVC --> FS
    SVC -->|"SMTP Password Reset (Mailpit / TLS SMTP)"| MAIL["Mailpit (Dev Inbox) / SMTP Relay"]
```

---

## 2. Frontend Structure and Role-Based Pages

### Architectural Decision: React + Vite + Tailwind CSS SPA with Role-Scoped Routing

- **What it does:** Provides a responsive browser interface using React, Vite, JavaScript, Tailwind CSS, React Router, Axios, and Recharts, adapting navigation and available views to the signed-in user's role.
- **Why it is needed:** Each of the four roles has distinct workflows, dashboard scopes, and data visibility rules, and the assessment requires loading, empty, and error states across desktop and mobile viewports.
- **How it works:** An `AuthContext` holds the active JWT and decoded/fetched user profile. Axios uses a relative `/api` base URL (same-origin via Vite dev proxy or Nginx reverse proxy in Docker), attaches `Authorization: Bearer <token>`, and handles `401` (session expired) and `409` (concurrent edit conflict) uniformly. `ProtectedRoute` enforces role-based UI navigation (strictly as a UX layer; real authorization happens on the server).
- **Alternatives considered:**
  - *Next.js SSR:* Unnecessary SSR complexity when FastAPI already serves a clean REST API.
  - *Single generic dashboard/page:* Clutters customer views with internal agent tools and complicates role isolation.
- **Why appropriate:** Matches `AGENTS.md`, builds quickly with Vite, and cleanly isolates Customer Portal vs. Internal Support views.

### Implemented Frontend Module Layout

```text
frontend/src/
├── App.jsx / main.jsx
├── api/                  # Axios client (/api/v1), 401/409 error normalizers, domain APIs
│                         # (ai, attachments, auth, client, crm, dashboard, invitations,
│                         #  notifications, slaPolicies, tickets, users)
├── constants/            # Exact backend roles/nav manifest (roles.js) & ticket enums (tickets.js)
├── context/              # AuthContext (JWT hydration, session expiry notice, login/register/logout)
├── components/
│   ├── common/           # EmptyState, ErrorBanner, LoadingSpinner, Pagination, RoleBadge
│   ├── layout/           # AppShell (sticky role sidebar, mobile drawer, section header)
│   ├── tickets/          # AttachmentPanel, CommentThread, ConflictBanner, TicketBadges
│   └── ai/               # AiCopilotCard (staff-only Category/Priority, Sentiment, Reply Draft, Info)
├── pages/
│   ├── auth/             # LoginPage, RegisterPage, ForgotPasswordPage, ResetPasswordPage
│   ├── dashboard/        # DashboardPage (4 role-scoped views & Recharts visualizations)
│   ├── tickets/          # TicketsListPage, CreateTicketPage, TicketDetailPage (8/12 + 4/12 layout)
│   ├── crm/              # CompaniesPage, ContactsPage (with Contact Ticket History)
│   ├── admin/            # UsersPage, InvitationsPage
│   ├── sla/              # SlaPoliciesPage
│   ├── notifications/    # NotificationsPage
│   └── shared/           # WorkspaceHomePage, UnauthorizedPage
└── routes/               # AppRouter, ProtectedRoute, PublicOnlyRoute
```

### Role-Based Page Matrix

| Page / View | `Customer` | `Support Agent` | `Team Lead` | `Admin` |
| :--- | :--- | :--- | :--- | :--- |
| Login & Invitation-Code Sign-Up | Public / Sign-up | Login only | Login only | Login only |
| Dashboard | Own company overview | Own workload stats | Team-wide analytics | System-wide analytics |
| Tickets List | Own company tickets | Assigned tickets only | All tickets + Escalations | All tickets + Escalations |
| Create Ticket | Portal form + attachments | No (or staff-assisted if enabled) | Staff-assisted create | Staff-assisted create |
| Ticket Detail | Public thread, attachments, 7d reopen | Full workspace + AI draft + internal notes | Full workspace + assign/reassign | Full workspace + assign/reassign |
| Companies & Contacts | Blocked | Search & view + contact history | Create, edit, search & view + history | Create, edit, search & view + invite codes |
| User & SLA Config | Blocked | Blocked | Blocked | Full User, Role, Availability & SLA Config |
| In-App Notifications | Own notifications | Own notifications | Own + SLA escalation alerts | Own + SLA escalation alerts |

---

## 3. Backend Module Structure and Responsibilities

### Architectural Decision: Domain-Oriented Modular Layout

- **What it does:** Organizes the FastAPI backend into clear technical layers (`api`, `core`, `schemas`, `models`, `repositories`, `services`, `ai`) grouped by domain responsibility.
- **Why it is needed:** Enforces `AGENTS.md` rule *"Keep business logic in backend service modules"* and prevents fat route handlers or scattered SQL queries.
- **How it works:** Routers handle HTTP parsing and RBAC dependency injection; services coordinate business rules, SLA math, round-robin, and transaction commits; repositories encapsulate SQLAlchemy 2 queries.
- **Alternatives considered:**
  - *Flat `routes.py` + `crud.py`:* Becomes unreadable once SLA pause/resume, concurrency checks, and AI orchestration grow.
  - *Micro-packages / separate internal apps:* Over-engineered for a single-team assessment.
- **Why appropriate:** Immediately understandable to reviewers and maps 1-to-1 with Pytest unit and integration test suites.

### Implemented Backend Module Layout & API Endpoints (`/api/v1`)

All HTTP endpoints are mounted under `/api/v1` in `backend/app/main.py`:

```text
backend/app/
├── main.py                  # FastAPI app factory, lifespan (AI warmup + background sweep), handlers
├── core/
│   ├── config.py            # Pydantic Settings (.env + discrete POSTGRES_* URL assembly via URL.create)
│   ├── database.py          # SQLAlchemy 2 engine, SessionLocal factory
│   ├── security.py          # Argon2id hashing/verification, HS256 JWT (with token_version), SHA-256 reset tokens
│   ├── attachments.py       # Filename sanitization, magic-byte/UTF-8 & 5 MB stream validation
│   ├── rate_limit.py        # In-memory rate limits for forgot-password & reset-password routes
│   ├── logging.py           # Structured application logging config
│   └── exceptions.py        # Domain exceptions -> JSON error envelope (401, 403, 404, 409, 413, 422)
├── api/
│   ├── deps.py              # get_current_user, require_staff, require_roles, get_db
│   └── routes/              # /api/v1 routers:
│       ├── health.py        # GET /api/v1/health (SELECT 1 DB check)
│       ├── auth.py          # POST /auth/{register,login,forgot-password,reset-password/validate,reset-password}, GET /auth/me
│       ├── companies.py     # GET/POST /companies, GET/PATCH /companies/{company_id}
│       ├── contacts.py      # GET/POST /contacts, GET/PATCH /contacts/{contact_id}, GET /contacts/{id}/tickets
│       ├── users.py         # GET/POST /users, GET/PATCH /users/{user_id}, PATCH /users/{user_id}/availability
│       ├── invitations.py   # GET/POST /invitations, POST /invitations/{id}/revoke
│       ├── tickets.py       # GET/POST /tickets, GET/PATCH /tickets/{id}, status, reopen, assign, comments
│       ├── attachments.py   # POST/GET /tickets/{id}/attachments, GET /attachments/{id}/download
│       ├── sla_policies.py  # GET /sla-policies, PATCH /sla-policies/{priority}
│       ├── notifications.py # GET /notifications, /unread-count, POST /{id}/read, /read-all
│       ├── dashboard.py     # GET /dashboard (role-scoped payload)
│       └── ai.py            # GET/POST /ai/tickets/{id}/{categorize,priority,sentiment,reply-suggestion}, PATCH /sentiment-review
├── schemas/                 # Pydantic v2 request/response DTOs
├── models/                  # SQLAlchemy 2 ORM entities (14 tables)
├── repositories/            # Domain SQLAlchemy 2 query & row-locking modules
├── services/                # auth, email, company, contact, user, invitation, ticket,
│                            # assignment, comment, attachment, sla, notification, dashboard, scheduler
└── ai/
    ├── datasets/            # Curated seed + held-out eval JSON corpora (category, priority, sentiment)
    ├── category_classifier.py  # TF-IDF + LogisticRegression + deterministic keyword fallback
    ├── priority_classifier.py  # Independent TF-IDF + LogisticRegression + deterministic rule fallback
    ├── sentiment_analyzer.py   # Polarity + urgency/anger detection + lexicon fallback
    ├── reply_suggester.py      # Same-company resolved-ticket TF-IDF cosine similarity + PII redaction + template fallback
    └── service.py              # Thread-safe singleton service getters warmed up during FastAPI lifespan
```

---

## 4. API Layer, Service Layer and Database Access Layer

### Architectural Decision: Strict Three-Layer Request Flow

- **What it does:** Enforces unidirectional dependency flow: **API Layer → Service Layer → Data Access Layer (Repositories) → PostgreSQL**.
- **Why it is needed:** Ensures business invariants (company isolation, SLA math, optimistic locking, internal-note stripping) cannot be bypassed regardless of which endpoint invokes a workflow.
- **How it works:**
  1. **API Layer (`api/routes/` + `schemas/`):** Validates payloads via Pydantic v2, authenticates JWT via `deps.py`, enforces coarse role gates (`require_roles`), calls a single service method, and returns typed response schemas.
  2. **Service Layer (`services/`):** Owns all business rules, fine-grained resource authorization (e.g., Customer company match, Support Agent `assigned_to_id` match), transaction boundaries (`commit`/`rollback`), AI orchestration, and notification triggers.
  3. **Data Access Layer (`repositories/`):** Encapsulates SQLAlchemy 2 `select`/`update` statements, row locks (`with_for_update`), and atomic conditional updates (`WHERE id = :id AND version = :expected_version`). Avoids generic repository boilerplate—only domain-relevant queries live here.
- **Alternatives considered:**
  - *Service calling SQLAlchemy directly without repositories:* Mixes complex SQL expressions with business rules, making unit mocking harder.
  - *Generic `BaseRepository<T>` abstraction:* Adds boilerplate without real value in a 7-day project.
- **Why appropriate:** Keeps business logic testable in isolation, queries readable, and transaction boundaries explicit.

---

## 5. Authentication and Authorization Flow

### Architectural Decision: Stateless JWT + Argon2 + Backend RBAC Guards

- **What it does:** Authenticates users via email/password verified with Argon2, issues signed JWTs, and authorizes every API request on the backend using role and ownership checks.
- **Why it is needed:** Required by `Nectar_Assessment.pdf` (sign-up, login, hashed passwords, RBAC) and `AGENTS.md` (JWT + Argon2 + backend permission enforcement).
- **How it works:**
  - **Customer Registration (`POST /api/v1/auth/register`):** Accepts `full_name`, `email`, `password`, `invitation_code`. Backend validates `invitation_code` (HMAC-SHA256 with `INVITATION_PEPPER`) against an active `Company`, forces `role = Customer`, hashes password with Argon2id, creates the `User` and linked `Contact` atomically, and returns a signed JWT (`token_version = 1`).
  - **Login (`POST /api/v1/auth/login`):** Verifies email + Argon2id password hash; rejects inactive users or inactive-company Customers; returns signed JWT containing `sub` (`user_id`), `role`, `company_id`, `token_version`, and `exp`.
  - **Password Reset Flow (`POST /api/v1/auth/forgot-password`, `POST /api/v1/auth/reset-password/validate`, `POST /api/v1/auth/reset-password`):**
    - Applies in-memory rate limiting (`core/rate_limit.py`).
    - `/forgot-password` generates a cryptographically random URL-safe token, stores only its SHA-256 hash in `password_reset_tokens` with short configurable expiry (`PASSWORD_RESET_TOKEN_EXPIRE_MINUTES = 30`), invalidates earlier open tokens for that user, delivers the link via `email_service.py` (Mailpit SMTP in development; TLS SMTP in production), rolls back cleanly if email sending fails, and always returns a generic response to prevent account enumeration.
    - `/reset-password/validate` verifies an unused, unexpired token without consuming it.
    - `/reset-password` consumes the token (`used_at`) under row lock, updates `password_hash`, and atomically increments `users.token_version` so all previously issued JWTs become invalid immediately.
  - **Request Authorization:** `get_current_user` decodes the JWT, loads the live user from PostgreSQL, and validates `is_active`, `role`, `company_id`, and **`token_version == user.token_version`**. `require_staff` / `require_roles(...)` guards role-restricted routes, and service methods enforce object-level ownership (`company_id` or `assigned_to_id`).
- **Alternatives considered:**
  - *Server-side cookie sessions in Redis:* Adds an extra infrastructure service (Redis) not needed here.
  - *Trusting JWT claims without DB user lookup:* Delays deactivation/role-change enforcement until token expiry.
- **Why appropriate:** Minimal infrastructure (no Redis), immediate user-status enforcement via DB check, and explicit defense-in-depth RBAC.

### Authentication & Authorization Sequence Diagram

```mermaid
sequenceDiagram
    actor U as User
    participant FE as React Frontend
    participant API as FastAPI Route + Auth Dep
    participant SVC as Auth / Domain Service
    participant DB as PostgreSQL

    alt Customer Sign-Up (Invitation Code)
        U->>FE: Submit name, email, password, invitation_code
        FE->>API: POST /api/auth/register
        API->>SVC: Validate schema (role forced to Customer)
        SVC->>DB: Verify active invitation_code -> Company
        alt Invalid or Expired Code
            DB-->>SVC: Not found / inactive
            SVC-->>API: 400 / 422 Invalid invitation code
            API-->>FE: Error response
        else Valid Code
            SVC->>SVC: Hash password with Argon2
            SVC->>DB: Create User (role=Customer) + Contact (atomic tx)
            DB-->>SVC: Saved
            SVC-->>API: 201 Created + JWT
            API-->>FE: Authenticated Customer session
        end
    end

    alt Protected API Request
        FE->>API: Request with Authorization Bearer JWT
        API->>API: Verify JWT signature & expiry
        API->>DB: Load active User by user_id
        API->>API: Check require_roles(allowed_roles)
        alt Unauthorized Role or Inactive User
            API-->>FE: 401 Unauthorized / 403 Forbidden
        else Role Permitted
            API->>SVC: Execute with current_user
            SVC->>DB: Enforce object-level scope (company_id / assigned_to_id)
            DB-->>SVC: Scoped result
            SVC-->>API: 200 OK
            API-->>FE: Authorized JSON payload
        end
    end
```

---

## 6. Company-Level Data Isolation

### Architectural Decision: Mandatory Query-Level Tenant Filtering in Services & Repositories

- **What it does:** Guarantees a `Customer` can only list, view, comment on, download attachments from, or reopen tickets belonging to their own `company_id`.
- **Why it is needed:** Official Edge Case #2 requires server-side multi-tenant company isolation (not UI hiding).
- **How it works:**
  - Every `Customer` user record carries a non-null `company_id`.
  - List endpoints (`GET /api/tickets`, `GET /api/dashboard`) inspect `current_user.role`; if `Customer`, the repository automatically appends `WHERE ticket.company_id = current_user.company_id`.
  - Single-resource endpoints (`GET/POST` on ticket, comments, attachments, reopen) load the ticket and call `assert_ticket_access(ticket, current_user)`: if `Customer` and `ticket.company_id != current_user.company_id`, raise `403 Forbidden` (or `404` consistently).
  - Company & Contact directory endpoints reject `Customer` outright with `403 Forbidden`.
- **Alternatives considered:**
  - *PostgreSQL Row-Level Security (RLS) policies:* Powerful, but couples session variables to connection pooling and adds complexity to Alembic migrations and Pytest fixtures.
  - *Route-only checks without service guards:* Risk of forgetting a check in a secondary route (e.g., attachment download).
- **Why appropriate:** Centralizing `assert_ticket_access` and scoped repository queries in the service/DAL layers is transparent, easy to audit, and directly testable in Pytest.

---

## 7. Ticket Creation and Round-Robin Assignment Flow

### Architectural Decision: Single Transactional Creation Pipeline with Row-Locked Round-Robin

- **What it does:** Atomically creates a ticket, runs AI classification and sentiment analysis, assigns an active/available `Support Agent` via fair round-robin (or leaves `New` if none exist), initializes SLA deadlines, and records notifications.
- **Why it is needed:** Prevents race conditions during simultaneous ticket submissions (two requests picking the same agent or corrupting the rotation pointer) and keeps ticket + SLA + notification creation consistent.
- **How it works:**
  1. `Customer` (or authorized Team Lead/Admin) submits `title`, `description`, `category`, `priority`, and optional attachments.
  2. Attachments are validated (content + size) before DB commit (or staged safely and cleaned up on rollback).
  3. `AIService` runs local classification & sentiment scoring, recording `ai_suggested_category`, `ai_suggested_priority`, `sentiment_label`, and `is_urgent_or_angry` alongside user-provided values (without overwriting explicit user selections when supplied, and storing `ai_reviewed = False`).
  4. Inside the PostgreSQL transaction, `AssignmentService` acquires `SELECT ... FOR UPDATE` on the singleton `round_robin_state` row, queries eligible agents (`role = 'Support Agent'`, `is_active = True`, `is_available_for_assignment = True`, ordered by `id ASC`), picks the next ID after `last_assigned_agent_id` (wrapping around), sets `assigned_to_id` + `status = Open`, and updates `last_assigned_agent_id`.
  5. If no agent is eligible, `assigned_to_id = NULL` and `status = New`.
  6. `SLAService` computes `first_response_due_at` and `resolution_due_at` from the priority's SLA policy.
  7. `NotificationService` inserts in-app notifications (`new_ticket` to Team Leads, and `assignment` to the assigned Support Agent if assigned).
- **Alternatives considered:**
  - *In-memory Python round-robin counter:* Breaks across container restarts or multiple Uvicorn workers.
  - *Assigning via async queue after creation:* Introduces eventual-consistency race windows and extra infrastructure.
- **Why appropriate:** PostgreSQL `SELECT ... FOR UPDATE` provides exact, crash-safe, multi-worker-safe rotation with zero extra services.

### Ticket Creation & Round-Robin Assignment Diagram

```mermaid
sequenceDiagram
    actor C as Customer
    participant API as FastAPI Ticket Router
    participant ATT as Attachment Service
    participant AI as AI Service (Local ML + Fallback)
    participant RR as Assignment Service
    participant SLA as SLA Service
    participant NOTIF as Notification Service
    participant DB as PostgreSQL

    C->>API: POST /api/v1/tickets (title, desc, category, priority, files)
    API->>ATT: Validate file content (magic bytes/encoding) & size (<= 5MB)
    alt Invalid Attachment
        ATT-->>API: 400 / 413 / 422 Validation Error
        API-->>C: Reject before ticket creation
    end
    API->>AI: Predict category/priority & sentiment/urgency flag
    AI-->>API: Predictions (or deterministic fallback)
    API->>DB: Begin Transaction
    API->>RR: Lock round_robin_state (SELECT FOR UPDATE)
    RR->>DB: Query active & available Support Agents (ORDER BY id ASC)
    alt Eligible Agent Found
        RR->>DB: Set assigned_to_id, status=Open, update pointer
    else No Agent Available
        RR->>DB: Leave assigned_to_id=NULL, status=New
    end
    API->>SLA: Compute first_response_due_at & resolution_due_at
    API->>DB: Persist Ticket + Attachment metadata
    API->>NOTIF: Insert in-app notifications (new_ticket + assignment if assigned)
    API->>DB: Commit Transaction
    API-->>C: 201 Created (Ticket + initial SLA & status)
```

---

## 8. SLA Calculation, Pause, Resume and Escalation

### Architectural Decision: Dual-Deadline Timestamp Shifting + Hybrid Lazy & Periodic Sweep

- **What it does:** Tracks both First-Response and Resolution SLA deadlines per priority (`High` first response = 4h example + configurable defaults), preserves elapsed & remaining time across `Waiting on Customer` pauses, auto-closes tickets 7 days after `Resolved`, and escalates breaches once to `Team Lead`.
- **Why it is needed:** Official Edge Case #1 requires pausing SLA during `Waiting on Customer`, and requirements mandate monitoring both deadlines, preserving elapsed/remaining time without resetting, escalating breaches to Team Lead without duplicate notifications, and auto-closing expired `Resolved` tickets.
- **How it works:**
  - **Creation:** `first_response_due_at = created_at + first_response_target`, `resolution_due_at = created_at + resolution_target`, `total_paused_seconds = 0`.
  - **Pause (`→ Waiting on Customer`):** Record `sla_paused_at = utcnow()`. Active elapsed time and remaining time freeze at that instant.
  - **Resume (`Waiting on Customer → In Progress`):** Compute `paused_delta = utcnow() - sla_paused_at`; add `int(paused_delta.total_seconds())` to `total_paused_seconds`; shift uncompleted deadlines (`first_response_due_at` if `first_responded_at is None`, `resolution_due_at` if `resolved_at is None`) forward by `paused_delta`; clear `sla_paused_at = NULL`. Remaining time is preserved identically.
  - **Dual Enforcement (Periodic Lifespan Scheduler + Reopen Boundary):**
    1. *Periodic in-process scheduler (~60s):* Managed per FastAPI `lifespan` instance with graceful `asyncio.Task` cancellation on shutdown (`--workers 1` in Docker). Each cycle runs SLA breach sweeps, 7-day `Resolved → Closed` auto-closure sweeps, and expired/consumed password reset token cleanup in independent short-lived sessions.
    2. *Idempotency & Transaction Safety:* Sweeps use row-level locking (`SELECT ... FOR UPDATE SKIP LOCKED`) and explicit commit/rollback boundaries so SLA breaches, escalation notifications, and `Resolved → Closed` auto-closures remain atomic and non-duplicating.
    3. *On-demand reopen boundary check:* `POST /api/v1/tickets/{id}/reopen` enforces the 7-day window in PostgreSQL and invokes `auto_close_if_expired()` immediately if expired between sweep ticks (while read/GET endpoints remain non-mutating).
  - **Deduplicated Escalation:** Uses per-breach flags/timestamps (`first_response_breach_notified_at`, `resolution_breach_notified_at`) inside a conditional/locked update so each breach type generates at most one escalation notification per ticket.
- **Alternatives considered:**
  - *Celery + Redis beat scheduler:* Adds two extra containers and operational overhead for simple 60-second SQL sweeps.
  - *Purely lazy checks on read:* Breached tickets wouldn't trigger Team Lead notifications if nobody opens the app.
- **Why appropriate:** Hybrid lazy + in-process asyncio sweep guarantees timely notifications, zero missed 7-day closures, deterministic unit testing (call the sweep function directly in Pytest), and zero extra infrastructure.

### SLA Lifecycle State Diagram

```mermaid
stateDiagram-v2
    [*] --> ActiveTracking: Ticket Created (New / Open)
    ActiveTracking --> Paused: Status -> Waiting on Customer (record sla_paused_at)
    Paused --> ActiveTracking: Customer Reply / Resume (shift due_at by paused_delta)
    ActiveTracking --> BreachedEscalated: now > due_at (flag breach, notify Team Lead once)
    BreachedEscalated --> Paused: Status -> Waiting on Customer
    ActiveTracking --> ResolvedStopped: Status -> Resolved (record resolved_at)
    BreachedEscalated --> ResolvedStopped: Status -> Resolved (record resolved_at)
    ResolvedStopped --> ActiveTracking: Customer Reopen <= 7 days (clear resolved_at, resume SLA)
    ResolvedStopped --> ClosedTerminal: Manual Close OR Auto-Close > 7 days
    ClosedTerminal --> [*]
```

---

## 9. Comment and Internal-Note Handling

### Architectural Decision: Unified Activity/Comment Entity with Server-Side Visibility Enforcement

- **What it does:** Stores both public customer replies and private staff-only internal notes in a single chronological thread differentiated by `is_internal: bool`, with strict backend filtering and side effects.
- **Why it is needed:** Satisfies the requirement for a comment thread plus internal notes customers cannot see, and keeps timeline ordering unambiguous.
- **How it works:**
  - **Read Path:** `CommentRepository.list_for_ticket(ticket_id, include_internal)` sets `include_internal = (current_user.role != Customer)`. Customers never receive internal notes in JSON payloads.
  - **Write Path:** If `Customer` submits `is_internal = True`, the service raises `403 Forbidden`.
  - **Side Effects:**
    - Staff **public** reply (`is_internal = False`) on a ticket with `first_responded_at is None` records `first_responded_at = utcnow()` (completing First-Response SLA) and notifies the Customer. Private internal notes never satisfy First-Response SLA or notify the Customer.
    - Customer public reply while `status == Waiting on Customer` automatically resumes the ticket (`Waiting on Customer → In Progress`), shifts SLA due timestamps, runs sentiment detection, and notifies the assigned Support Agent.
- **Alternatives considered:**
  - *Separate `comments` and `internal_notes` tables:* Requires merging and sorting two tables for every internal ticket timeline view.
- **Why appropriate:** One chronological table with server-enforced `is_internal` filtering is simpler to query, paginate, and secure.

---

## 10. AI Service Architecture and Fallback Behaviour

### Architectural Decision: In-Process `scikit-learn` Pipeline + Deterministic Rule Fallback + Human Non-Overwrite Guard

- **What it does:** Implements ticket auto-classification (category & priority), resolved-ticket reply draft suggestions, and customer sentiment/urgency flagging entirely locally using `scikit-learn`, with deterministic fallback rules and strict non-overwrite protection.
- **Why it is needed:** `Nectar_Assessment.pdf` mandates all three AI features and requires them to work without paid API keys; `AGENTS.md` specifies `scikit-learn`, TF-IDF, cosine similarity, and local fallback; approved rules require never overwriting agent-reviewed fields.
- **How it works:**
  1. **Startup / Cold-Start Resilience (Curated Dataset + Historical Data):**
     - *Initial Classification:* On FastAPI startup, `AIService` trains its lightweight `scikit-learn` TF-IDF classification pipelines using a **small curated labelled dataset** bundled with the backend (augmented by historical labelled tickets when available). This guarantees category and priority classification works cleanly even when the database has zero historical tickets.
     - *Resolved-Ticket Similarity Index:* Builds a `TfidfVectorizer` matrix over existing `Resolved`/`Closed` tickets (descriptions + public resolution replies) when sufficient historical resolved data exists, and refreshes cleanly as tickets are resolved.
  2. **Model Predictions vs. Fallback Rules:**
     - *Category & Priority Classification (`GET/POST /api/v1/ai/tickets/{id}/categorize`, `/priority`):* Uses independent fitted TF-IDF + Logistic Regression classifiers (`source = "ml_model"`). When confidence/margin thresholds are not met or inference fails, deterministic keyword/rule matchers provide conservative predictions (`source = "fallback_rules"`).
     - *Reply Suggestion (`GET/POST /api/v1/ai/tickets/{id}/reply-suggestion`):* Searches same-company `Resolved`/`Closed` tickets with public staff resolution replies (`TfidfVectorizer` cosine similarity with configurable threshold `0.20`), redacts PII/secrets/credentials via `sanitize_historical_resolution_text()`, and composes an editable draft (`source = "tfidf_similarity"`). If no safe match meets the threshold, returns a deterministic category draft template (`source = "fallback_template"`). Suggestions are never auto-sent.
     - *Sentiment & Angry/Urgent Flagging (`GET/POST /api/v1/ai/tickets/{id}/sentiment`, `PATCH /sentiment-review`):* Evaluates the latest customer public comment (or ticket title + description) via TF-IDF + Logistic Regression + rule fallbacks, storing `ai_sentiment_label` (`Positive`, `Neutral`, `Negative`, `Angry`), `ai_sentiment_score`, and `is_urgent_or_angry`.
  3. **Agent Non-Overwrite Protection:** `Ticket` tracks independent `ai_category_reviewed`, `ai_priority_reviewed`, and `ai_sentiment_reviewed` booleans alongside `*_overridden` flags. Automated AI runs and fallback rules never silently overwrite staff-reviewed fields, and customer replies no longer alter sentiment once `ai_sentiment_reviewed = True`.
- **Alternatives considered:**
  - *External LLM API (OpenAI/Gemini) as primary:* Fails clean-machine reviewer runs without paid API keys.
  - *Separate Python AI microservice:* Unnecessary IPC latency and container overhead for fast sub-10ms `scikit-learn` inference.
- **Why appropriate:** Zero external keys, millisecond local inference, transparent `source` attribution (`ml_model` vs `fallback_rules`), and guaranteed uptime.

---

## 11. Notification Architecture

### Architectural Decision: Database-Backed In-App Notification Feed with Deduplicated Triggers

- **What it does:** Persists and delivers in-app notifications for **new ticket**, **assignment**, **reply**, and **SLA breach** events (while SMTP/Mailpit email delivery is dedicated to the Forgot Password reset flow).
- **Why it is needed:** Keeps operational ticket alerts reliably testable across all four roles via PostgreSQL without requiring external email delivery for routine ticket updates.
- **How it works:**
  - `NotificationService.notify(...)` inserts `Notification` rows (`user_id`, `ticket_id`, `event_type`, `title`, `message`, `is_read`, `created_at`) inside or alongside domain service actions.
  - Breach notifications enforce deduplication via ticket-level breach notification timestamps / unique event keys so repeated sweeps never emit duplicate alerts.
  - Frontend `NotificationBell` uses **~30-second polling** (`GET /api/notifications/unread-count`) plus **immediate refresh** after relevant user actions (ticket create, assign, reply, status change), lists notifications, marks single or all as read, and navigates directly to `/tickets/{id}`. WebSockets are intentionally not introduced.
- **Alternatives considered:**
  - *WebSockets / SSE:* Real-time push adds connection-state complexity and auth handshake edge cases for modest assessment gain.
  - *External SMTP email:* Excluded from mandatory scope to keep clean-machine setup dependency-free.
- **Why appropriate:** 100% reliable, easy to verify across 4 browser sessions/roles during demo, and straightforward to test via Pytest.

---

## 12. Attachment Upload and Validation

### Architectural Decision: Content-Inspected Uploads Stored on Local Docker Volume via UUID Keys

- **What it does:** Validates uploaded files by byte size and actual file content/magic bytes (never trusting extensions alone) before saving safely to a local persistent directory.
- **Why it is needed:** Official Edge Case #3 mandates attachment type and size limits, and approved rules restrict initial formats to `PDF`, `PNG`, `JPG`, `JPEG`, `TXT`, `CSV`, `LOG` at configurable `5 MB` max without trusting extensions alone.
- **How it works:**
  - **Extension, Size & Content Validation (Not Extension-Only):**
    - Verifies allowed extension (`PDF`, `PNG`, `JPG`, `JPEG`, `TXT`, `CSV`, `LOG`) and reads upload stream up to `MAX_ATTACHMENT_SIZE_BYTES + 1` (configurable, default `5 MB`); oversized files abort immediately with `413 Payload Too Large` (or `422`).
    - Validates actual file content: `PDF` (`%PDF-` header), `PNG` (`\x89PNG\r\n\x1a\n`), `JPG`/`JPEG` (`\xff\xd8\xff`), and `TXT`/`CSV`/`LOG` (no null bytes `\x00` and valid UTF-8 text decoding).
  - **Safe Storage & Authenticated Download:** Files are stored on a persistent Docker volume (`UPLOAD_DIR`) using generated UUID filenames (outside any static web folder). Downloads go exclusively through `GET /api/attachments/{id}/download`, which enforces JWT authentication and role/company authorization (`company_id` for Customer, `assigned_to_id` for Support Agent) and responds with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.
- **Alternatives considered:**
  - *Storing file bytes as PostgreSQL `BYTEA` BLOBs:* Bloats database backups and slows queries.
  - *MinIO / AWS S3:* Unnecessary container and credentials overhead for a 7-day assessment.
- **Why appropriate:** Simple, zero-dependency, secure against spoofed executables (`malware.exe` renamed to `.png`), and persisted across container restarts via Docker volumes.

---

## 13. Concurrent Ticket Update Handling

### Architectural Decision: Optimistic Concurrency Control via Integer `version` Column

- **What it does:** Detects and rejects conflicting concurrent updates when two internal users (e.g., a Support Agent and a Team Lead, or two Team Leads, or two browser tabs) edit the same ticket at the same time.
- **Why it is needed:** Official Edge Case #4 requires handling *"two agents updating the same ticket"* on the server so silent lost updates cannot happen.
- **How it works:**
  - Every `Ticket` response returns `version: int` (starting at `1`).
  - Every ticket mutation endpoint (`PATCH /api/tickets/{id}`, status transition, manual assignment/reassignment) requires `version` in the request payload.
  - The repository executes an atomic conditional SQL update: `UPDATE tickets SET ..., version = version + 1 WHERE id = :id AND version = :expected_version`.
  - If `rowcount == 0`, the service verifies whether the ticket exists; if it exists, raises `ConflictError` → **HTTP `409 Conflict`** with a clear message (`"Ticket was modified by another user. Please refresh and try again."`).
  - The React UI displays a `ConflictBanner` prompting one-click reload of the latest ticket state before re-applying changes.
- **Alternatives considered:**
  - *Pessimistic locking (checkout/lock-on-open):* Requires lock leases, heartbeat timeouts, and manual unlock flows if a user closes a browser tab.
  - *Last-write-wins:* Silently overwrites another agent's work, failing Edge Case #4.
- **Why appropriate:** Clean, stateless, standard REST pattern that is trivial to demonstrate in the assessment video and test in Pytest.

---

## 14. Error Handling and Logging

### Architectural Decision: Uniform JSON Error Envelope + Structured Application Logging

- **What it does:** Standardizes all API error payloads and logs important server events (auth failures, SLA escalations, AI fallbacks, concurrency conflicts, unexpected exceptions) without leaking stack traces or secrets.
- **Why it is needed:** `Nectar_Assessment.pdf` requires *"correct status codes and consistent error responses"* and zero exposed secrets.
- **How it works:**
  - Global FastAPI exception handlers convert domain exceptions (`ForbiddenError` → `403`, `NotFoundError` → `404`, `ConflictError` → `409`, `PayloadTooLargeError` → `413`, `BusinessRuleError` → `422`, `ValidationError` → `422`, unhandled → `500`) into a consistent envelope:
    ```json
    {
      "error": {
        "code": "CONFLICT",
        "message": "Ticket was modified by another user. Please reload and retry.",
        "details": null
      }
    }
    ```
  - Python `logging` writes structured logs (`timestamp`, `level`, `module`, `request_id`/`user_id` where relevant, `message`) to `stdout` for Docker visibility, explicitly redacting passwords, JWTs, and `.env` secrets.
- **Alternatives considered:**
  - *Inconsistent ad-hoc `HTTPException(detail=...)` strings:* Forces brittle frontend error parsing.
- **Why appropriate:** Predictable frontend error rendering (`ErrorBanner`) and clean debugging in Docker logs.

---

## 15. Docker-Based Application Execution

### Architectural Decision: Four-Service Docker Compose Stack (`db`, `mailpit`, `backend`, `frontend`)

- **What it does:** Packages PostgreSQL, Mailpit (local password-reset SMTP inbox), the FastAPI backend (with Alembic migrations, idempotent demo seed CLI, and local AI), and the React/Nginx frontend into a single `docker-compose.yml`.
- **Why it is needed:** `Nectar_Assessment.pdf` requires clean-machine startup from `README.md` in **under 15 minutes** (Docker Compose recommended), and `AGENTS.md` specifies Docker Compose.
- **How it works:**
  - **`db` (`postgres:16-alpine`):** Internal port `5432`, persistent `pg_data` volume, and `pg_isready` healthcheck.
  - **`mailpit` (`axllent/mailpit:v1.35.1`):** Internal SMTP port `1025`, loopback-bound Web Inbox UI `127.0.0.1:8026:8025`, and `/mailpit readyz` healthcheck for password-reset email testing.
  - **`backend` (Python 3.12-slim + FastAPI/Uvicorn):** Non-root `appuser`, depends on healthy `db` and `mailpit`, assembles PostgreSQL URLs safely via SQLAlchemy `URL.create` from discrete `POSTGRES_*` variables, executes `alembic upgrade head` in `entrypoint.sh` (optional `RUN_SEED_ON_STARTUP=false` default; explicit seeding via `docker compose exec backend python -m scripts.seed`), runs `--workers 1` for the in-process scheduler, mounts `uploads_data` at `/app/uploads`, binds `127.0.0.1:8001:8000`, and passes `/api/v1/health` healthcheck.
  - **`frontend` (Node 20-alpine build + Nginx 1.27-alpine):** Serves the compiled Vite React SPA on host port `5173:80` and reverse-proxies `/api/` to `backend:8000` (matching Vite's dev `/api` proxy for same-origin API routing).
  - **Environment Variables:** Secrets and configuration live in `.env` (git-ignored) and are documented in `.env.example`.
  - **Single-Command Testing:** Pytest runs against disposable `TEST_DATABASE_URL` (`nectardesk_test_db`); Vitest runs via `npm test`.
- **Alternatives considered:**
  - *Manual local Python + Node + Postgres setup only:* Prone to OS/Python-version/Postgres setup delays on a reviewer's clean machine.
- **Why appropriate:** Reproducible, clean-machine ready in minutes, and directly satisfies assessment evaluation criteria.

---

## 16. Approved Architectural Decisions (Locked Baseline)

All five core architectural choices have been approved with the following refinements and will govern the upcoming **Database Schema Design** and implementation:

1. **Background Sweep (`lifespan` Scheduler):** Single-instance FastAPI `lifespan` periodic scheduler (~60s) with graceful startup/shutdown, idempotent transactional/locked DB updates (preventing duplicate SLA escalations, notifications, or auto-closures), and lazy evaluation on ticket operations.
2. **In-App Notifications:** Database-backed in-app notifications with ~30-second frontend polling plus immediate refresh after relevant user actions (no WebSockets).
3. **Attachment Storage & Security:** Persistent Docker volume with UUID-based filenames; backend validation of file size, extension, and actual content; downloads strictly through authenticated, authorization-checked endpoints.
4. **AI Model Lifecycle & Cold-Start Resilience:** Small curated labelled dataset bundled for initial category/priority classification so AI works with zero historical tickets; TF-IDF + cosine similarity over resolved tickets when sufficient historical data exists; deterministic fallback rules when data is insufficient; strict non-overwrite protection for agent-reviewed values.
5. **Same-Origin API Routing:** Vite `/api` proxy in local development and Nginx `/api` reverse proxy in Docker deployment, avoiding unnecessary CORS complexity.
