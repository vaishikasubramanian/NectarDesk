# NectarDesk — Software Requirements Specification (SRS)

**Project:** Project 1 — Support Ticket System CRM (`NectarDesk`)
**Source Basis:** `Nectar_Assessment.pdf` (Nectar Software Engineer Internship: Project Assessment), `AGENTS.md`, and Approved Implementation Decisions
**Document Status:** Approved Requirements Baseline (Pre-Architecture & Pre-Implementation)

---

## Scope Classification Legend

Every requirement in this SRS is tagged so official Nectar assessment rules are strictly separated from our approved implementation decisions and excluded bonus items:

- **`[MANDATORY]`**: Explicitly required by `Nectar_Assessment.pdf` (under *Requirements for every project* or *Project 1: Support Ticket System CRM*).
- **`[DECISION]`**: An approved implementation decision / assumption made where `Nectar_Assessment.pdf` leaves operational details unspecified (must be recorded in `README.md` per assessment rules).
- **`[BONUS — EXCLUDED]`**: Optional bonus feature from `Nectar_Assessment.pdf` that is **explicitly excluded** from the initial implementation scope.

---

## 1. Project Overview and Problem Statement

### 1.1 Project Overview **`[MANDATORY]`**
**NectarDesk** is a full-stack Customer Support Ticket Management System (CRM) built for **Project 1: Support Ticket System CRM** of the Nectar Software Engineer Internship assessment.

The system connects external **Customers** (associated with **Companies** and **Contacts**) with an internal support organization consisting of **Support Agents**, **Team Leads**, and **Admins** so customers can raise support tickets and the support team resolves them within agreed response times.

### 1.2 Problem Statement **`[MANDATORY]`**
Support teams require a structured CRM to manage incoming customer issues from intake to closure within agreed SLA targets:
- Maintain **Companies and Contacts** and view each contact's ticket history.
- Enforce a controlled **ticket lifecycle** with a **7-day reopen window** after resolution.
- Route tickets fairly via **round-robin** or **manual assignment**, separate **public comments** from **private internal notes**, and prevent **concurrent overwrite conflicts**.
- Track **priority-based SLA timers** (pausing while `Waiting on Customer` and escalating breaches to the **Team Lead**), deliver **notifications**, report **analytics dashboards**, and provide **AI assistance** without paid API keys.

---

## 2. Application Objectives

### 2.1 Core Project Objectives **`[MANDATORY]`**
From *Project 1: Support Ticket System CRM* in `Nectar_Assessment.pdf`:
1. **Companies & Contacts:** Create, edit, search, and view each contact's ticket history.
2. **Customer Ticket Portal:** Allow customers to raise tickets with title, description, category, priority, and file attachments.
3. **Status Workflow:** Enforce `New → Open → In Progress → Waiting on Customer → Resolved → Closed`, with reopen allowed within 7 days of resolution.
4. **Assignment & Collaboration:** Assign tickets manually or by round-robin; provide a comment thread and internal notes customers cannot see.
5. **SLA Management & Escalation:** Enforce SLA timers per priority (e.g., first response in 4 hours for High), pause SLA time while `Waiting on Customer`, and flag/escalate breached tickets to the Team Lead.
6. **Notifications:** Deliver notifications (email or in-app) on new ticket, assignment, reply, and SLA breach.
7. **Dashboard:** Display open tickets by status and priority, SLA compliance %, average resolution time, and tickets per agent.
8. **AI Features:** Auto-classify new tickets into category and priority; suggest a reply draft based on the ticket and earlier resolved tickets; detect customer sentiment and flag angry or urgent tickets.

### 2.2 Cross-Project Engineering Objectives **`[MANDATORY]`**
From *Requirements for every project* in `Nectar_Assessment.pdf`:
- Separate frontend and backend, a real relational database, and a clear folder structure.
- Sign-up and login, hashed passwords, and role-based access control across all four roles.
- REST API with server-side validation, correct HTTP status codes, and consistent error responses.
- Designed schema with relationships, migrations, and seed/sample data for immediate evaluation.
- Server-side enforcement of all project edge cases (never UI-only).
- AI features working through a real model/API or fallback mode without paid keys.
- No secrets or passwords in the repository; a `.env.example` listing every variable.
- Unit or API tests for core business logic runnable with one command.
- Clean-machine startup via `README.md` in under 15 minutes (Docker Compose recommended).
- Usable, responsive UI with loading, empty, and error states.

### 2.3 Excluded Optional Bonus Features **`[BONUS — EXCLUDED]`**
The following optional bonus features from `Nectar_Assessment.pdf` are **excluded from the initial implementation** so the mandatory core application is complete, reliable, and thoroughly tested:
- Create tickets from incoming email *(excluded)*.
- Canned responses *(excluded)*.
- Customer satisfaction (CSAT) rating after closure *(excluded)*.
- Audit log of every change *(excluded)*.

---

## 3. Four User Roles and Their Responsibilities

The assessment explicitly defines four roles: **`Customer`**, **`Support Agent`**, **`Team Lead`**, and **`Admin`**. Official assessment responsibilities are separated from approved implementation decisions below.

### 3.1 `Customer`
- **Official Responsibilities `[MANDATORY]`:**
  - Raises tickets from the customer portal (title, description, category, priority, file attachments).
  - Views only tickets belonging to their own company.
  - Posts public comments and reads public replies (cannot see private internal notes).
  - Reopens `Resolved` tickets within 7 days of resolution.
  - Receives notifications (e.g., on support replies).
- **Approved Implementation Decisions `[DECISION]`:**
  - Registers publicly **only** using a valid **invitation code** associated with an existing `Company`.
  - Cannot create companies during public registration and cannot choose privileged roles.
  - Views only their own company's ticket overview on the dashboard.

### 3.2 `Support Agent`
- **Official Responsibilities `[MANDATORY]`:**
  - Works assigned tickets through the status lifecycle.
  - Posts public comments and private internal notes (hidden from customers).
  - Views AI category/priority predictions, AI reply draft suggestions, and customer sentiment/urgency flags.
  - Receives notifications on assignment, customer replies, and SLA breaches on their assigned tickets.
  - Protected against concurrent ticket update conflicts.
- **Approved Implementation Decisions `[DECISION]`:**
  - Can view and manage **their assigned tickets** only.
  - **Cannot** assign or reassign tickets to other agents.
  - Can **search and view** Company and Contact records (and view each contact's ticket history), but **cannot** create or edit companies or contacts.
  - Views only **their own workload statistics** on the dashboard.

### 3.3 `Team Lead`
- **Official Responsibilities `[MANDATORY]`:**
  - Receives flags and escalations when tickets breach SLA timers.
  - Oversees ticket assignment (manual and round-robin) and support operations.
- **Approved Implementation Decisions `[DECISION]`:**
  - Views all tickets across all companies and manages ticket statuses, public comments, internal notes, and AI workflows.
  - Can manually **assign and reassign** tickets across Support Agents (including assigning `New`/unassigned tickets when round-robin had no available agents).
  - Can **create, edit, search, and view** Companies and Contacts (and contact ticket histories).
  - Can view/manage company invitation codes (if operationalized alongside Admin) or oversee onboarding **[DECISION]**.
  - Views **team-wide analytics** on the dashboard.

### 3.4 `Admin`
- **Official Responsibilities `[MANDATORY]`:**
  - Named as one of the four required roles in `Nectar_Assessment.pdf`.
- **Approved Implementation Decisions `[DECISION]`:**
  - Manages internal user accounts (`Support Agent`, `Team Lead`, `Admin`), role assignments, account active status, and Support Agent round-robin availability.
  - Creates, edits, searches, and views **Companies** and **Contacts** (including generating/managing company invitation codes).
  - Configures SLA priority thresholds and attachment limit settings.
  - Can manually assign and reassign tickets across Support Agents.
  - Views **system-wide analytics** on the dashboard.

---

## 4. Functional Requirements for Each Role

### 4.1 Authentication & Registration **`[MANDATORY]` / `[DECISION]`**
- **FR-AUTH-01 `[MANDATORY]`:** Support sign-up and login with Argon2-hashed passwords and JWT authentication.
- **FR-AUTH-02 `[MANDATORY]`:** Enforce role-based access control on every backend API endpoint.
- **FR-AUTH-03 `[MANDATORY]`:** Include seeded sample data and demo logins for all four roles (plus seeded sample company invitation codes so reviewers can test Customer registration immediately).
- **FR-AUTH-04 `[DECISION]`:** Public registration accepts `full_name`, `email`, `password`, and `invitation_code`. The backend validates that `invitation_code` belongs to an active, existing `Company`, creates the `Customer` user and linked `Contact` under that `Company`, and hardcodes `role = Customer` (ignoring or rejecting any privileged role parameter).

### 4.2 `Customer` Functional Requirements
- **FR-CUST-01 `[MANDATORY]`:** View a ticket list restricted strictly to the Customer's own `Company`.
- **FR-CUST-02 `[MANDATORY]`:** Create a ticket via the Customer Portal with `title`, `description`, `category`, `priority`, and optional `file attachments` (within server-enforced content and size limits).
- **FR-CUST-03 `[MANDATORY]`:** View ticket details, status, public comments, and attachments for their own company's tickets only.
- **FR-CUST-04 `[MANDATORY]`:** Post public comments on their own company's non-closed tickets.
- **FR-CUST-05 `[MANDATORY]`:** Never view or create private internal notes.
- **FR-CUST-06 `[MANDATORY]`:** Reopen a `Resolved` ticket within **7 days** of resolution (`resolved_at`); attempts after 7 days are rejected by the server.
- **FR-CUST-07 `[MANDATORY]`:** Receive in-app notifications on support replies (and ticket creation confirmation `[DECISION]`).
- **FR-CUST-08 `[DECISION]`:** View an overview of their own company's tickets on the Customer Portal dashboard.

### 4.3 `Support Agent` Functional Requirements
- **FR-AGT-01 `[DECISION]`:** View and manage **their assigned tickets** (search/filter within assigned tickets by status, priority, category, SLA breach flag, sentiment flag).
- **FR-AGT-02 `[MANDATORY]`:** Transition assigned ticket statuses through valid workflow states (`Open → In Progress → Waiting on Customer → Resolved`, etc.).
- **FR-AGT-03 `[DECISION]`:** Cannot assign or reassign tickets to other agents (`403 Forbidden`).
- **FR-AGT-04 `[DECISION]`:** Search and view Companies, Contacts, and each contact's ticket history (read-only for company/contact records).
- **FR-AGT-05 `[MANDATORY]`:** Post public comments and private internal notes on assigned tickets.
- **FR-AGT-06 `[MANDATORY]`:** View AI-predicted category/priority, customer sentiment & angry/urgent flags, and generate/edit AI reply draft suggestions from earlier resolved tickets. Once an agent modifies/reviews category or priority, AI must never silently overwrite those values `[DECISION]`.
- **FR-AGT-07 `[MANDATORY]`:** Receive in-app notifications on ticket assignment, customer replies, and SLA breaches on their assigned tickets.
- **FR-AGT-08 `[MANDATORY]`:** Receive an explicit conflict error (`409 Conflict` `[DECISION]`) if another internal user updated the same ticket concurrently.
- **FR-AGT-09 `[DECISION]`:** View **own workload statistics** on the dashboard.

### 4.4 `Team Lead` Functional Requirements
- **FR-LEAD-01 `[MANDATORY]`:** Receive SLA breach flags, escalations, and in-app notifications when any ticket breaches its First-Response or Resolution SLA deadline.
- **FR-LEAD-02 `[MANDATORY]`:** Manually assign or reassign any ticket to an active Support Agent (including unassigned `New` tickets).
- **FR-LEAD-03 `[DECISION]`:** View and manage all tickets across all companies, including status updates, public comments, private internal notes, and AI-assisted workflows.
- **FR-LEAD-04 `[DECISION]`:** Create, edit, search, and view Companies and Contacts, and view each contact's ticket history.
- **FR-LEAD-05 `[MANDATORY]` / `[DECISION]`:** View **team-wide analytics** on the dashboard (open tickets by status and priority, SLA compliance %, average resolution time, tickets per agent).

### 4.5 `Admin` Functional Requirements
- **FR-ADM-01 `[DECISION]`:** Manage internal and customer user accounts (create `Support Agent`, `Team Lead`, `Admin` accounts; update roles; activate/deactivate users; toggle `Support Agent` round-robin availability).
- **FR-ADM-02 `[DECISION]`:** Create, edit, search, and view Companies and Contacts, and generate/manage company invitation codes.
- **FR-ADM-03 `[DECISION]`:** Configure SLA priority thresholds and attachment limits.
- **FR-ADM-04 `[DECISION]`:** Manually assign/reassign tickets, manage tickets across all companies, and view **system-wide analytics** on the dashboard.

---

## 5. Complete Ticket Lifecycle and Status Transitions

### 5.1 Official Status Workflow **`[MANDATORY]`**
```text
New → Open → In Progress → Waiting on Customer → Resolved → Closed
```
With reopen allowed within **7 days** of resolution.

### 5.2 Transition Rules & Approved Automation **`[MANDATORY]` / `[DECISION]`**

| Current Status | Valid Next Statuses | Trigger & Actor | SLA Timer State |
| :--- | :--- | :--- | :--- |
| **`New`** | `Open` **`[MANDATORY]`** | **Auto** on round-robin assignment at ticket creation `[DECISION]`, or **Manual** when Team Lead/Admin assigns an unassigned `New` ticket. *(Ticket remains `New` and unassigned if no eligible Support Agent is available `[DECISION]`.)* | Active (First-Response + Resolution) |
| **`Open`** | `In Progress` **`[MANDATORY]`**<br>`Waiting on Customer`, `Resolved` **`[DECISION]`** | Assigned `Support Agent`, `Team Lead`, or `Admin` | Active |
| **`In Progress`** | `Waiting on Customer` **`[MANDATORY]`**<br>`Resolved` **`[MANDATORY/DECISION]`**<br>`Open` *(return/reassigned)* **`[DECISION]`** | Assigned `Support Agent`, `Team Lead`, or `Admin` | Active |
| **`Waiting on Customer`** | `In Progress` **`[DECISION]`**<br>`Resolved` **`[DECISION]`** | **Auto** to `In Progress` when Customer posts a public reply `[DECISION]`, or manual transition by staff | **PAUSED** **`[MANDATORY]`** (preserves elapsed & remaining time) |
| **`Resolved`** | `Closed` **`[MANDATORY]`**<br>`Open` *(Reopen within 7 days)* **`[MANDATORY]`** | **Manual Close:** Staff (`Support Agent`, `Team Lead`, `Admin`)<br>**Auto-Close:** System automatically moves `Resolved` tickets to `Closed` once 7-day reopen window expires `[DECISION]`<br>**Reopen:** Customer (own company) or Staff within `<= 7 days` of `resolved_at` | Stopped at `resolved_at`; on Reopen within 7 days, resumes remaining SLA without resetting duration `[DECISION]` |
| **`Closed`** | *(None — Terminal)* **`[DECISION]`** | No further transitions allowed | Stopped |

### 5.3 Seven-Day Reopen & Automatic Closure Enforcement **`[MANDATORY]` / `[DECISION]`**
- **`[MANDATORY]` Reopen Boundary:** When a ticket transitions to `Resolved`, the server stores `resolved_at = utcnow()`. A reopen request is permitted **only** when `status == Resolved` AND `utcnow() <= resolved_at + timedelta(days=7)`. Requests beyond 7 days are rejected by the server (`400` or `422`).
- **`[DECISION]` Automatic Closure After 7 Days:** Unresolved (i.e., `Resolved` and not reopened) tickets whose `resolved_at + 7 days < utcnow()` are automatically transitioned to `Closed` (setting `closed_at = resolved_at + 7 days` or `utcnow()`):
  - Enforced via **both** a scheduled/periodic backend sweep **and** a lazy server-side check on ticket read/reopen so a Customer can never reopen an expired ticket even between background runs.
- **`[DECISION]` Reopen Target State:** Reopening within 7 days transitions `Resolved → Open`, clears `resolved_at`, retains `assigned_to_id` (or triggers round-robin if previously unassigned), and resumes SLA tracking preserving prior active elapsed time.

---

## 6. Company and Contact Management

### 6.1 Mandatory Requirements **`[MANDATORY]`**
- Create, edit, and search **Companies** and **Contacts**.
- View each **Contact's ticket history** (chronological list of tickets raised by/linked to that contact).
- Maintain Company association on every ticket for company-level Customer isolation.

### 6.2 Approved Implementation Decisions **`[DECISION]`**
- **Role Scope:**
  - `Admin` and `Team Lead`: Create, edit, search, and view Companies and Contacts.
  - `Support Agent`: Search and view Companies, Contacts, and Contact ticket history (no create/edit).
  - `Customer`: No access to Company/Contact management directories (`403 Forbidden`).
- **Company Invitation Codes:** Each `Company` can have invitation code(s) managed by `Admin` (and/or `Team Lead` `[DECISION]`) and validated during Customer registration.
- **Customer ↔ Contact Link:** Registering a `Customer` via a company's invitation code automatically creates/links their `Contact` record under that `Company`, ensuring all portal tickets populate that contact's ticket history.

---

## 7. Ticket Creation and Assignment

### 7.1 Ticket Creation **`[MANDATORY]` / `[DECISION]`**
- Customers create tickets from the Customer Portal with:
  - `title` (required)
  - `description` (required)
  - `category`: one of `Technical`, `Billing`, `Account`, `Bug`, `Feature Request`, `General` **`[DECISION]`**
  - `priority`: one of `Urgent`, `High`, `Medium`, `Low` **`[DECISION]`**
  - `attachments`: optional files validated on the server for content, type, and size **`[MANDATORY]`**
- Internal staff (`Team Lead`, `Admin`, or `Support Agent` on behalf of an assigned/customer contact `[DECISION]`) may also create tickets linked to a Company/Contact.

### 7.2 Assignment at Creation & Afterward **`[DECISION]` / `[MANDATORY]`**
- **On Ticket Creation:** Automatically invokes **round-robin assignment** `[DECISION]`.
  - If an eligible Support Agent is found: `assigned_to_id` is set, status becomes `Open`, and an **assignment notification** is created (`[MANDATORY]`).
  - If **no** eligible Support Agent is available: ticket remains `status = New` and `assigned_to_id = NULL` `[DECISION]`, and `Team Lead` receives a new-ticket notification.
- **Manual Assignment / Reassignment:** `Team Lead` and `Admin` can manually assign or reassign any ticket to an active Support Agent `[DECISION]`. `Support Agent` cannot reassign tickets to other agents `[DECISION]`.

---

## 8. Round-Robin Assignment Logic

### 8.1 Mandatory Requirement **`[MANDATORY]`**
- Support round-robin assignment of tickets to Support Agents.

### 8.2 Approved Round-Robin Specification **`[DECISION]`**
1. **Trigger:** Runs automatically whenever a new ticket is created.
2. **Eligible Pool:** Users where `role == 'Support Agent'`, `is_active == True`, and `is_available_for_assignment == True`.
3. **Fair Rotation:** Eligible agents are ordered deterministically by `user.id ASC`. A persistent `last_assigned_agent_id` pointer selects the next eligible agent after `last_assigned_agent_id`, wrapping back to the first eligible agent at the end of the list.
4. **No Available Agent Fallback:** If zero eligible Support Agents exist, no agent is assigned (`assigned_to_id = NULL`), and the ticket remains in `New` status.
5. **Transaction & Concurrency Safety:** Executed inside an atomic PostgreSQL transaction locking the round-robin state row (`SELECT ... FOR UPDATE`) so concurrent ticket creations never read a stale pointer or skip/double-hit an agent in the rotation.

---

## 9. Public Comments and Private Internal Notes

### 9.1 Mandatory Requirements **`[MANDATORY]`**
- Tickets have a chronological comment thread for public communication.
- Tickets support **internal notes** that customers cannot see.

### 9.2 Server-Side Enforcement **`[MANDATORY]` / `[DECISION]`**
- Each entry has `is_internal: boolean` (`false` = public comment, `true` = private internal note).
- **Customer Read Isolation:** When `current_user.role == Customer`, backend queries filter `is_internal == False`; private internal notes are never serialized in ticket or comment responses.
- **Customer Write Guard:** A `Customer` attempting to submit `is_internal = True` receives `403 Forbidden`.
- **Access Guard for Support Agents `[DECISION]`:** `Support Agents` can view and post comments/internal notes only on tickets assigned to them.
- **First-Response SLA Completion `[DECISION]`:** Only the first **public** comment from internal staff (`Support Agent`, `Team Lead`, `Admin`) sets `first_responded_at` and completes the First-Response SLA timer. Private internal notes do not count as a customer response.

---

## 10. SLA Calculation, Pause, Resume and Escalation

### 10.1 Official Assessment Requirements **`[MANDATORY]`**
- SLA timers per priority (official PDF illustrative example: **first response in 4 hours for High**).
- SLA time **paused while `Waiting on Customer`**.
- Breached tickets are **flagged and escalated to the Team Lead**, triggering an **SLA breach notification**.

### 10.2 First-Response SLA vs. Resolution SLA **`[MANDATORY]` / `[DECISION]`**
- **First-Response SLA:** Tracks active elapsed time from ticket creation until the first public staff reply (`first_responded_at`). Illustrated by the official PDF example (`High = 4 hours`).
- **Resolution SLA `[DECISION]`:** Tracks active elapsed time from ticket creation until `resolved_at`. Added as an approved implementation decision to align with dashboard `SLA compliance %` and `average resolution time` metrics.
- **Both** First-Response and Resolution SLA deadlines are monitored for breaches `[DECISION]`.

### 10.3 Initial Configurable Priority SLA Targets
*(Only `High` first response of 4 hours is explicitly illustrated in `Nectar_Assessment.pdf`; all other targets below are approved, Admin-configurable implementation assumptions.)*

| Priority **`[DECISION]`** | First-Response Target | Resolution Target | Source Status |
| :--- | :--- | :--- | :--- |
| **`Urgent`** | 1 hour | 4 hours | **`[DECISION]`** *(Implementation Assumption)* |
| **`High`** | **4 hours** *(Official PDF example)* | 24 hours | First Response: **`[MANDATORY example]`**<br>Resolution: **`[DECISION]`** *(Implementation Assumption)* |
| **`Medium`** | 8 hours | 48 hours | **`[DECISION]`** *(Implementation Assumption)* |
| **`Low`** | 24 hours | 72 hours | **`[DECISION]`** *(Implementation Assumption)* |

*(Clock runs 24/7 excluding paused time `[DECISION]`.)*

### 10.4 Pause and Resume Mechanics (Preserving Elapsed & Remaining Time) **`[MANDATORY]` / `[DECISION]`**
**Rule:** Pausing and resuming **must preserve both active elapsed time and remaining time**—never resetting the SLA duration.

- At creation, `first_response_due_at = created_at + first_response_target` and `resolution_due_at = created_at + resolution_target`.
- **Pause (entering `Waiting on Customer`):**
  - Record `sla_paused_at = utcnow()`.
  - Freeze active elapsed time = `(sla_paused_at - created_at) - total_paused_seconds`.
  - Freeze remaining time = `due_at - sla_paused_at`.
  - While paused, breach checks do not fire.
- **Resume (leaving `Waiting on Customer`):**
  - Compute `paused_delta = utcnow() - sla_paused_at`.
  - Increment `total_paused_seconds += int(paused_delta.total_seconds())`.
  - Shift active due timestamps forward by `paused_delta`:
    - If `first_responded_at is None`: `first_response_due_at += paused_delta`.
    - If `resolved_at is None`: `resolution_due_at += paused_delta`.
  - Clear `sla_paused_at = NULL`.
  - Remaining time immediately after resume equals the exact remaining time frozen when paused.

### 10.5 Breach Escalation & Duplicate Prevention **`[MANDATORY]` / `[DECISION]`**
- When `utcnow() > first_response_due_at` (with `first_responded_at is None`) OR `utcnow() > resolution_due_at` (with `resolved_at is None`), while ticket is active and **not** `Waiting on Customer`:
  - Flag `first_response_breached = True` and/or `resolution_breached = True`, set `sla_breached = True` and `escalated_at` (if not already set).
  - Escalate to `Team Lead` and generate **in-app notifications** for active `Team Lead`s (and the assigned `Support Agent`, if any).
- **Duplicate Notification Prevention `[DECISION]`:** Store explicit per-breach flags/timestamps (`first_response_breach_notified_at`, `resolution_breach_notified_at`) or a uniqueness constraint on `(ticket_id, breach_type)` so periodic sweeps and lazy reads **never send duplicate notifications** for the same breach event.

---

## 11. Notifications

### 11.1 Mandatory Events **`[MANDATORY]`**
Generate notifications on all four assessment events:
1. **New ticket** created
2. **Assignment** of a ticket to an agent
3. **Reply** on a ticket (public comment from staff → Customer; public comment from Customer → assigned agent)
4. **SLA breach** (escalation → Team Lead and assigned agent)

### 11.2 Prioritized Delivery Channel **`[DECISION]`**
- Because `Nectar_Assessment.pdf` allows *"email or in-app"* and requires clean-machine startup without paid keys, **in-app notifications are prioritized** as the sole required delivery mechanism for the initial implementation.
- External SMTP/email integration is **not mandatory** and is omitted from the initial build.
- Users view unread notification counts, browse their notification feed, jump to the linked ticket, and mark notifications as read.

---

## 12. Dashboard and Analytics Requirements

### 12.1 Required Metrics **`[MANDATORY]`**
- Open tickets by status (`New`, `Open`, `In Progress`, `Waiting on Customer`)
- Open tickets by priority (`Urgent`, `High`, `Medium`, `Low`)
- SLA compliance %
- Average resolution time (excluding paused `Waiting on Customer` duration `[DECISION]`)
- Tickets per agent

### 12.2 Role-Scoped Dashboard Permissions **`[DECISION]`**
Dashboard endpoints enforce role-based scoping on the backend:
- **`Customer`:** Own company's ticket overview only (counts by status/priority for their `company_id`; no agent or global SLA metrics).
- **`Support Agent`:** Own workload statistics only (tickets assigned to `current_user.id`, own status/priority breakdown, own SLA/resolution stats; no other agents' metrics).
- **`Team Lead`:** Team-wide analytics (all 5 mandatory metrics across all companies and agents).
- **`Admin`:** System-wide analytics (all 5 mandatory metrics across the entire system).

---

## 13. AI Features

Per `Nectar_Assessment.pdf` and `AGENTS.md`, AI features use local `scikit-learn` (TF-IDF, cosine similarity, lightweight sentiment scoring) with deterministic fallback rules so everything works with **zero paid API keys**.

### 13.1 Model Predictions vs. Fallback Rules vs. Agent Decisions **`[MANDATORY]` / `[DECISION]`**

1. **Model Predictions (Local ML):**
   - *Category & Priority Classification:* `scikit-learn` TF-IDF + classifier trained on seeded/historical labeled tickets produces `predicted_category`, `predicted_priority`, and confidence scores.
   - *Reply Draft Suggestion:* `scikit-learn` TF-IDF + cosine similarity compares the active ticket against previously `Resolved`/`Closed` tickets (descriptions + public resolution replies) to select top matches and compose a suggested reply draft.
   - *Sentiment Detection:* Lightweight local sentiment analysis scores ticket/reply text and detects angry or urgent customer tone.
2. **Fallback Rules (Deterministic Safety Net):**
   - Activated automatically if ML models have insufficient training samples, low/zero similarity matches, or model loading issues—ensuring ticket submission and viewing never fail.
   - Uses keyword/rule matching for category/priority, lexicon/urgency heuristics (e.g., caps/exclamation/urgent/angry keywords) for sentiment flagging, and a clean acknowledgment template when no similar resolved ticket exists.
3. **Agent Decisions (Human Authority & Non-Overwrite Rule) `[DECISION]`:**
   - Agents/Team Leads/Admins review, accept, or override AI suggestions.
   - **Non-Overwrite Guarantee:** Once an agent (or Team Lead/Admin) has reviewed or modified a ticket's `category`, `priority`, or sentiment flag, **AI predictions or fallback rules must NEVER silently change those fields**. Reply suggestions are strictly drafts in the agent composer and are **never auto-sent** to customers.

### 13.2 Required AI Outputs **`[MANDATORY]`**
- Auto-classify new tickets into `category` and `priority` (storing predictions alongside final values).
- Suggest a reply draft for the agent based on the ticket and earlier resolved tickets.
- Detect customer sentiment and flag angry or urgent tickets (`sentiment_label`, `is_urgent_or_angry`).

---

## 14. All Edge Cases Explicitly Mentioned in the Official Assessment

All four edge cases listed under *Project 1: Support Ticket System CRM* in `Nectar_Assessment.pdf` (plus the 7-day reopen boundary) are enforced **on the backend server**:

| # | Official Edge Case **`[MANDATORY]`** | Server-Side Backend Enforcement |
| :--- | :--- | :--- |
| **1** | **SLA time paused while `Waiting on Customer`** | Entering `Waiting on Customer` sets `sla_paused_at = utcnow()`. Exiting computes `paused_delta = utcnow() - sla_paused_at`, adds it to `total_paused_seconds`, shifts active `first_response_due_at` and `resolution_due_at` by `paused_delta`, and clears `sla_paused_at`. Active elapsed and remaining times are preserved without resetting. Breach checks skip currently paused tickets. |
| **2** | **A customer can only see their own company's tickets** | When `current_user.role == Customer`, all ticket list queries filter by `Ticket.company_id == current_user.company_id`. Single-ticket, comment, attachment download, and reopen endpoints verify `ticket.company_id == current_user.company_id` and reject cross-company access with `403 Forbidden` (or `404`). Customers also receive `403` on company/contact directory endpoints. |
| **3** | **Attachment type and size limits** | Configurable limits (`MAX_ATTACHMENT_SIZE_BYTES`, default `5 MB`; allowed formats: `PDF`, `PNG`, `JPG`, `JPEG`, `TXT`, `CSV`, `LOG` `[DECISION]`). The backend checks byte size **and validates actual file content / magic bytes & UTF-8 text validity** (never trusting file extensions alone `[DECISION]`). Invalid content/types return `400`/`422`; oversized uploads return `413`/`422`. Files are stored with sanitized UUID filenames outside web-executable directories. |
| **4** | **Two agents updating the same ticket** | **Optimistic Concurrency Control `[DECISION]`:** Tickets carry an integer `version` column. Every update/status/assignment request from internal staff supplies `expected_version`. The backend executes an atomic update (`WHERE id = :id AND version = :expected_version`, incrementing `version = version + 1`). Stale concurrent writes affect 0 rows and return **HTTP `409 Conflict`**, prompting the second user to reload the latest ticket state. *(Note: Even though Support Agents only view assigned tickets, conflicts occur when a Support Agent and Team Lead/Admin, or two Team Leads/Admins, or two open tabs update the same ticket simultaneously.)* |
| **5** | *(Core Lifecycle Boundary)* **Reopen allowed within 7 days of resolution** | Reopen requests validate `ticket.status == Resolved` and `utcnow() <= ticket.resolved_at + timedelta(days=7)`. Expired tickets return `400`/`422` and auto-transition to `Closed` `[DECISION]`. |

---

## 15. Security and Authorization Requirements

### 15.1 Authentication & Data Protection **`[MANDATORY]`**
- Passwords hashed with **Argon2**; JWT signed with `SECRET_KEY` from environment variables.
- Backend dependency guards enforce RBAC on every route; never rely on frontend UI hiding alone.
- Pydantic input validation, SQLAlchemy 2 parameterized queries, safe download headers (`Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`), and `.env.example` with zero committed secrets.

### 15.2 Explicit Role-Permission Matrix

Legend: **`[M]`** = Official Mandatory | **`[D]`** = Approved Implementation Decision

| Capability | `Customer` | `Support Agent` | `Team Lead` | `Admin` | Basis |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Public Sign-Up (via valid Company Invitation Code) | **Yes** *(Customer only)* | No | No | No | **`[D]`** |
| Login / View Own Profile | Yes | Yes | Yes | Yes | **`[M]`** |
| Raise Ticket (Portal) | Yes *(own company)* | No *(or staff create `[D]`)* | Yes | Yes | **`[M]/[D]`** |
| View Tickets | Own company only | **Assigned tickets only** | All companies | All companies | **`[M]/[D]`** |
| Update Ticket Status / Fields | No *(reopen only)* | Assigned tickets only | All tickets | All tickets | **`[M]/[D]`** |
| Reopen `Resolved` Ticket (`<= 7 days`) | Yes *(own company)* | Assigned tickets only | All tickets | All tickets | **`[M]/[D]`** |
| Assign / Reassign Tickets | No (`403`) | **No (`403`)** | **Yes** | **Yes** | **`[M]/[D]`** |
| View / Post Public Comments | Yes *(own company)* | Assigned tickets only | All tickets | All tickets | **`[M]/[D]`** |
| View / Post Private Internal Notes | **No (`403` / stripped)** | Assigned tickets only | All tickets | All tickets | **`[M]/[D]`** |
| Upload / Download Attachments | Yes *(own company)* | Assigned tickets only | All tickets | All tickets | **`[M]/[D]`** |
| Companies & Contacts: Search & View + Ticket History | No (`403`) | **Yes** *(read-only)* | **Yes** | **Yes** | **`[M]/[D]`** |
| Companies & Contacts: Create & Edit | No (`403`) | **No (`403`)** | **Yes** | **Yes** | **`[M]/[D]`** |
| View AI Predictions, Drafts & Sentiment Flags | No *(drafts internal only)* | Assigned tickets only | All tickets | All tickets | **`[M]/[D]`** |
| Override AI Category / Priority (Non-Overwrite Protected) | No | Assigned tickets only | All tickets | All tickets | **`[D]`** |
| Receive SLA Breach Escalation Alerts | No | Assigned tickets only | **Yes (All)** | Yes | **`[M]/[D]`** |
| View Own In-App Notifications | Yes | Yes | Yes | Yes | **`[M]`** |
| Dashboard Analytics Scope | **Own company overview** | **Own workload stats** | **Team-wide analytics** | **System-wide analytics** | **`[M]/[D]`** |
| Manage Users, Roles, Agent Availability & Invitation Codes | No (`403`) | No (`403`) | No (`403`) | **Yes** | **`[D]`** |
| Configure SLA Targets & Attachment Limits | No (`403`) | No (`403`) | No (`403`) | **Yes** | **`[D]`** |

---

## 16. Functional Acceptance Criteria

### 16.1 Core Acceptance Criteria **`[MANDATORY]` / `[DECISION]`**
- **AC-01 (Auth, Invitation Sign-Up & RBAC):** Public sign-up succeeds only with a valid company invitation code, always creates a `Customer` linked to that company, rejects invalid codes or privileged role parameters, hashes passwords with Argon2, and enforces RBAC on every endpoint.
- **AC-02 (Companies & Contacts):** `Admin` and `Team Lead` can create, edit, search, and view companies and contacts; `Support Agent` can search and view companies, contacts, and contact ticket histories but receives `403` on create/edit; `Customer` receives `403` on all company/contact management routes.
- **AC-03 (Ticket Creation & Content-Validated Attachments):** Customers can create tickets with title, description, category, priority, and valid attachments (`PDF`, `PNG`, `JPG`, `JPEG`, `TXT`, `CSV`, `LOG`, `<= 5 MB` configurable). Disallowed formats, spoofed extensions (e.g., `.exe` renamed to `.png`), or oversized files are rejected on the server.
- **AC-04 (Company Isolation):** Customer A (Company 1) cannot list, view, comment on, download attachments from, or reopen a ticket belonging to Company 2 (`403`/`404`).
- **AC-05 (Round-Robin Auto-Assignment):** Creating a ticket automatically assigns it via fair round-robin to the next active, available `Support Agent` (moving status `New → Open`) inside a locked transaction. When no eligible Support Agent is available, the ticket stays `New` and unassigned. Concurrent ticket creations rotate fairly without pointer corruption.
- **AC-06 (Agent Assignment Restriction):** `Support Agent` sees only their assigned tickets and receives `403` when attempting to reassign a ticket to another agent. `Team Lead` and `Admin` can manually assign and reassign any ticket.
- **AC-07 (Status Workflow, 7-Day Reopen & Automatic Closure):** Tickets follow `New → Open → In Progress → Waiting on Customer → Resolved → Closed`. A `Support Agent` (or Team Lead/Admin) marks a ticket `Resolved`. A Customer can reopen within 7 days of `resolved_at`; requests after 7 days are rejected by the server. Unresolved `Resolved` tickets automatically transition to `Closed` once the 7-day window expires.
- **AC-08 (Public Comments vs. Private Internal Notes):** Private internal notes are never returned in Customer API responses and are rejected (`403`) if submitted by a Customer.
- **AC-09 (Concurrent Updates):** When two users load the same ticket at `version = N` and the first saves (`version` becomes `N + 1`), the second user's stale update (`version = N`) is rejected with `409 Conflict`.
- **AC-10 (SLA Pause/Resume, Dual Deadlines & Escalation):** Both First-Response (`High = 4h` example + configurable targets) and Resolution deadlines are tracked. Pausing in `Waiting on Customer` and resuming preserves elapsed and remaining time without resetting. Breached tickets flag `sla_breached`, escalate to `Team Lead`, and generate exactly one in-app notification per breach event (no duplicates).
- **AC-11 (In-App Notifications):** In-app notifications are delivered for new ticket, assignment, reply, and SLA breach.
- **AC-12 (Role-Scoped Dashboard):** `Customer` sees own company's ticket overview; `Support Agent` sees own workload stats; `Team Lead` and `Admin` see full team/system analytics (open tickets by status & priority, SLA compliance %, average resolution time, tickets per agent).
- **AC-13 (AI Features & Non-Overwrite):** New tickets receive AI category/priority predictions and sentiment/urgency flags (with deterministic fallback). Agents receive AI reply draft suggestions from resolved tickets without paid keys. Once an agent reviews/modifies category or priority, AI never silently overwrites them.

---

## 17. Non-Functional Requirements **`[MANDATORY]`**

- **Architecture:** Separate React + Vite + Tailwind + Axios + Recharts frontend and Python + FastAPI + SQLAlchemy 2 + Pydantic + Alembic + PostgreSQL backend, with business logic isolated in backend service modules (`AGENTS.md`).
- **Migrations & Seed Data:** Versioned Alembic migrations and an idempotent seed script populating demo users for all 4 roles, companies with invitation codes, contacts, tickets in every lifecycle stage, resolved historical tickets for AI similarity, comments/notes, and sample notifications.
- **API & UI States:** Consistent REST JSON responses and status codes (`200`, `201`, `400`, `401`, `403`, `404`, `409`, `422`), OpenAPI docs at `/docs`, and responsive UI with loading, empty, and error states.
- **Testing & Runnability:** Single-command Pytest + Vitest verification covering core business logic and all edge cases; Docker Compose startup from `README.md` in under 15 minutes on a clean machine; `.env.example` with no hardcoded secrets.

---

## 18. Database Implications of Approved Decisions *(Pre-Design Input)*

*(Note: This section identifies data and constraint implications only—no database schema or code is designed yet.)*

1. **Company Invitation Codes (`ASM-01` / Decision 4):**
   - Requires storing invitation code(s) associated with an existing `Company` (e.g., code value, `company_id`, active/expiry or usage state) so registration can validate codes atomically and prevent invalid or cross-company sign-ups.
2. **Round-Robin State & Agent Availability (`Decision 1`):**
   - Requires an availability flag on `Support Agent` users (`is_available_for_assignment`) separate from `is_active`, plus a persistent round-robin state record (e.g., `last_assigned_agent_id`) lockable inside a transaction (`SELECT ... FOR UPDATE`).
3. **Configurable SLA Targets & Attachment Limits (`Decisions 5 & 9`):**
   - Requires either an SLA policy table keyed by `priority` (storing `first_response_minutes` and `resolution_minutes`) or structured configuration so `Admin` can update defaults without code edits.
4. **Dual SLA Deadlines, Pause Accounting & Duplicate-Breach Prevention (`Decision 6`):**
   - Tickets require fields for `first_responded_at`, `first_response_due_at`, `resolution_due_at`, `sla_paused_at`, `total_paused_seconds`, `first_response_breached`, `resolution_breached`, `escalated_at`, and per-breach notification deduplication markers (e.g., `first_response_breach_notified_at` / `resolution_breach_notified_at` or unique `(ticket_id, breach_type)` notification keys).
5. **7-Day Auto-Closure & Reopen Tracking (`Decision 7`):**
   - Tickets require `resolved_at` and `closed_at` timestamps to enforce the 7-day boundary and support scheduled/lazy transitions from `Resolved → Closed`.
6. **Optimistic Concurrency Control (`Edge Case 4`):**
   - Tickets require a monotonic `version` integer column checked and incremented atomically on updates.
7. **AI Non-Overwrite Tracking (`AI Requirement`):**
   - Tickets require separation between AI-suggested values (`ai_suggested_category`, `ai_suggested_priority`, `sentiment_label`, `is_urgent_or_angry`) and human-reviewed/authoritative values (`category`, `priority`, `ai_reviewed` / override flag) so AI never overwrites agent decisions.
8. **Attachments Metadata (`Decision 9`):**
   - Attachment records must store original filename, sanitized/UUID storage key, validated MIME/detected content type, byte size, uploader, and link to ticket (and optionally comment).
9. **No Bonus Tables Needed in v1 (`Decision 10`):**
   - Exclude tables/columns for inbound email parsing, canned responses, CSAT ratings, and audit log history from the initial schema.

---

## 19. Assumptions Register (Confirmed)

| ID | Assumption / Decision | Why It Is Needed | Impact | Needs Confirmation? |
| :--- | :--- | :--- | :--- | :---: |
| **ASM-01** | **Customer registration via company invitation code:** Public sign-up requires a valid invitation code linked to an existing `Company`, cannot create companies, and always assigns role `Customer`. | PDF requires "Sign-up and login" and company isolation without specifying how Customers link to companies or preventing self-elevation. | Invitation code validation on backend; seeded codes required in seed data/`README.md`. | **No** *(Confirmed)* |
| **ASM-02** | **Admin user & config management:** `Admin` creates/manages internal users, roles, round-robin availability, invitation codes, and SLA/attachment configs. | PDF lists `Admin` as a role without detailing Admin screens. | Adds Admin endpoints and management UI. | **No** *(Confirmed)* |
| **ASM-03** | **Automatic round-robin on ticket creation:** New tickets auto-assign to active, available `Support Agent`s fairly inside a locked DB transaction; if none available, stay `New` & unassigned. | PDF requires round-robin assignment without specifying trigger timing or empty-pool fallback. | Ticket creation service, DB lock on pointer, `New` fallback queue for Team Lead/Admin. | **No** *(Confirmed)* |
| **ASM-04** | **Scoped Support Agent permissions:** Support Agents view/manage only assigned tickets, cannot reassign to others, search/view Companies & Contacts (read-only), and view own dashboard workload. | PDF names 4 roles without specifying exact read/write boundaries between Agent and Team Lead. | Strict backend RBAC checks on ticket, company, contact, and dashboard routes. | **No** *(Confirmed)* |
| **ASM-05** | **Categories, Priorities & SLA matrix:** Categories (`Technical`, `Billing`, `Account`, `Bug`, `Feature Request`, `General`); Priorities (`Urgent`, `High`, `Medium`, `Low`); SLA defaults (`Urgent` 1h/4h, `High` 4h/24h, `Medium` 8h/48h, `Low` 24h/72h) configurable by Admin. Only `High` 4h first response is from the official PDF. | PDF gives only `"first response in 4 hours for High"` as an example and mentions resolution time/categories without enumerating values. | Ticket enums, SLA policy config, AI classifier labels, dual breach monitoring. | **No** *(Confirmed)* |
| **ASM-06** | **Dual SLA breach escalation & deduplication:** Monitor both First-Response and Resolution SLAs, escalate to Team Lead via in-app notifications, prevent duplicate breach notifications, and preserve elapsed/remaining time across pauses. | PDF requires SLA pause, breach escalation, and compliance % without specifying resolution breach rules or deduplication. | SLA service math, periodic + lazy breach check, idempotency markers. | **No** *(Confirmed)* |
| **ASM-07** | **7-day auto-closure & reopen behavior:** Support Agent (or Lead/Admin) resolves tickets; Customers can reopen within 7 days; expired `Resolved` tickets auto-close to `Closed` (enforced server-side). Reopen moves to `Open` preserving elapsed SLA. | PDF specifies `Resolved → Closed` and 7-day reopen without specifying auto-closure or post-reopen status. | Periodic/lazy auto-close check + backend reopen boundary validation. | **No** *(Confirmed)* |
| **ASM-08** | **Attachment limits & content validation:** Configurable `5 MB` max per file; allowed formats `PDF`, `PNG`, `JPG`, `JPEG`, `TXT`, `CSV`, `LOG`; server validates byte size and actual file content (magic bytes/encoding), not extensions alone. | PDF mandates attachment type and size limits without naming formats, byte cap, or inspection method. | Upload validator inspecting headers/content + `.env` configurable limits. | **No** *(Confirmed)* |
| **ASM-09** | **In-app notifications prioritized:** Build DB-backed in-app notifications as the primary channel; exclude mandatory external SMTP/email integration. | PDF permits *"email or in-app"* and requires clean-machine startup without paid keys. | Notification table, badge/feed UI, zero external mail dependencies. | **No** *(Confirmed)* |
| **ASM-10** | **Optimistic concurrency control (`version`):** Integer `version` column on tickets rejecting stale concurrent edits with `409 Conflict`. | PDF requires handling "two agents updating the same ticket" without prescribing locking vs. conflict detection. | Atomic `WHERE version = ...` updates and UI conflict reload flow. | **No** *(Confirmed)* |
| **ASM-11** | **AI non-overwrite & bonus exclusion:** Local `scikit-learn` + deterministic fallback rules; AI never silently overwrites agent-reviewed/modified fields or auto-sends drafts. All 4 bonus features excluded from initial build. | PDF leaves AI conflict rules open and marks bonus items optional. | Review tracking flag on tickets; cleaner, focused v1 scope. | **No** *(Confirmed)* |

---

## 20. Final List of Approved Requirements (Ready for Architecture & DB Design)

### Approved Mandatory & Decision Baseline (In-Scope for Initial Build)
1. **Authentication & Users:** Invitation-code Customer registration (`Customer` role locked, no company creation), Argon2 + JWT auth, Admin management of internal users/roles/availability/configs, seeded demo accounts + invitation codes for all 4 roles.
2. **Companies & Contacts:** Full CRUD/search/history for `Admin` and `Team Lead`; search/view/history for `Support Agent`; blocked for `Customer`.
3. **Ticket Intake & Attachments:** Customer Portal ticket creation (`title`, `description`, 6 categories, 4 priorities) + server-validated attachments (`PDF`, `PNG`, `JPG`, `JPEG`, `TXT`, `CSV`, `LOG`, `<= 5 MB` configurable, validated by actual file content/magic bytes + size).
4. **Round-Robin & Manual Assignment:** Automatic transactional round-robin on ticket creation across active, available `Support Agent`s (`New` & unassigned if none available); manual assign/reassign restricted to `Team Lead` and `Admin`; `Support Agent` manages assigned tickets only and cannot reassign.
5. **Lifecycle & Auto-Closure:** `New → Open → In Progress → Waiting on Customer → Resolved → Closed`, reopen allowed within 7 days of `resolved_at` (rejected server-side after 7 days), automatic server-enforced closure to `Closed` after 7 days, auto-resume to `In Progress` on Customer reply from `Waiting on Customer`.
6. **Comments & Internal Notes:** Public comment thread + private internal notes strictly excluded/blocked for `Customer` on the server.
7. **Concurrency Control:** Optimistic locking (`version` check returning `409 Conflict`) preventing silent overwrites on concurrent ticket updates.
8. **SLA Engine & Escalation:** Configurable First-Response and Resolution targets (`High` 4h first response from PDF + approved defaults), pause/resume preserving elapsed & remaining time, breach escalation to `Team Lead`, duplicate-notification prevention.
9. **Notifications:** In-app notifications for new ticket, assignment, reply, and SLA breach (external email omitted).
10. **Role-Scoped Dashboards:** Customer (own company overview), Support Agent (own workload stats), Team Lead & Admin (full team/system analytics with all 5 mandatory metrics).
11. **Local AI with Fallback & Non-Overwrite:** Local `scikit-learn` TF-IDF category/priority prediction, TF-IDF cosine-similarity reply drafts from resolved tickets, and sentiment/urgency flagging with deterministic fallback rules—never silently overwriting agent-modified/reviewed fields.
12. **Engineering & Delivery Baseline:** Separate React/Vite + FastAPI/PostgreSQL architecture, Alembic migrations, seed data, Pytest + Vitest single-command tests, Docker Compose `< 15 min` startup, `.env.example`, and `README.md`.

### Explicitly Excluded from Initial Build
- Email-to-ticket ingestion (`[BONUS — EXCLUDED]`)
- Canned responses (`[BONUS — EXCLUDED]`)
- Customer satisfaction (CSAT) ratings (`[BONUS — EXCLUDED]`)
- Full audit log (`[BONUS — EXCLUDED]`)
