# Working Order-to-Inventory Prototype

An Operations Support System (OSS) prototype for simulated satellite / **Non-Terrestrial Network (NTN)** device activation, service inventory, drift reconciliation, and observability. Runs end-to-end with `docker compose up --build -d`.

---

## Architecture

```mermaid
flowchart LR
    UI["Angular Frontend (:4200)"] --> API["FastAPI Backend (:8000)"]
    API --> PG[("PostgreSQL 16\noss schema")]
    API -->|"outbox_event"| RELAY["Order Relay"]
    RELAY -->|"acks=all"| KAFKA[["Apache Kafka 3.9\n(KRaft)"]]
    KAFKA --> ORCH["Order Orchestrator (:8002)"]
    ORCH --> STUB["Activation Stub (:8001)"]
    ORCH --> INV["Inventory API (:8003)"]
    INV --> PG
    RECON["Reconciliation (:8004)"] --> INV
    RECON --> STUB
    RECON --> PG
    API & RELAY & ORCH & STUB & INV & RECON -.->|"OTLP spans"| OTLP["Trace Collector (:4318)"]
    OTLP --> PG
    PROM["Prometheus (:9090)"] -.->|"scrape"| API & ORCH & RECON
    GRAF["Grafana (:3000)"] --> PROM
```

| Tier | Service / Component | Port | Responsibility |
|---|---|---|---|
| **Presentation** | `frontend` (Angular 21 + Nginx) | `4200` | Operator UI: login, orders, bulk XLSX, order history + CSV export, inventory, reconciliation console, drift lab, traces, assurance demo |
| **API Gateway** | `backend` (`backend.main:app`) | `8000` | Argon2id + revocable JWT auth, RBAC, TMF641/TMF638-style order & inventory APIs, bulk XLSX import, CSV export, reconciliation proxy |
| **Orchestration** | `order-relay` (`backend.orders.relay`) | — | Polls `oss.outbox_event` (`SKIP LOCKED`), publishes durably to Kafka (`acks=all`) with W3C trace headers |
| **Orchestration** | `order-orchestrator` (`backend.orders.orchestrator`) | `8002` | Consumes orders (`max_poll_records=1`), state machine transitions, optional bounded retries with timeout-after-commit lookup, inventory recording, DLQ emission, Prometheus metrics |
| **Simulator** | `activation_stub` (`backend.orders.activation_stub:app`) | `8001` | Idempotent NTN activation simulator with configurable failure rate (`FAILURE_RATE`, default `0.10`) and optional drift injection |
| **Inventory** | `inventory-api` (`backend.inventory.api:app`) | `8003` | Records confirmed activations (`ACTIVE` / `PARKED`) and applies reconciliation fixes (`MARK_DRIFTED` / `RESTORE_ACTIVE`) |
| **Reconciliation** | `inventory-reconciliation` (`backend.inventory.reconciliation:app`) | `8004` | Scans inventory vs. activation stub (`AUTO_FIX` or `REPORT_ONLY`), detects all 10 NTN drift cases, stores deduplicated SHA-256 snapshots |
| **Data & Broker** | `postgres` (16) + `db-migrate`, `kafka` (3.9 KRaft) + `kafka-init` + `kafka-ui` | `5436`, `9092`, `8085` | Schema `oss` (`001-oss-schema.sql`, `002-oss-seed-data.sql`; 24 tables), Kafka topics (`orders.submissions.v1`, `orders.events`, `orders.dlq.v1`) |
| **Observability** | `trace-collector`, `prometheus`, `grafana`, `log-collector` | `4318`, `9090`, `3000`, `24224` | OTLP span storage (7d retention), Prometheus scraping, SLO alert rules, Grafana dashboards, Fluent Bit JSON logs |

---

## Code Structure

```text
.
├── docker-compose.yml              # Full stack (API, workers, DB, Kafka, observability, UI)
├── docker-compose.debug.yml        # Optional debugpy overlay (ports 5678–5684)
├── .env.example                    # Minimal required environment variable template
├── artifacts/
│   ├── schema/                     # 001-oss-schema.sql, 002-oss-seed-data.sql
│   ├── data/                       # test-fixtures.sql
│   └── apidog/                     # oss-ntn-e2e.postman_collection.json
├── backend/
│   ├── main.py                     # FastAPI entrypoint, middleware, router wiring
│   ├── pyproject.toml              # Python dependencies & pytest config
│   ├── api/                        # HTTP routers: tmf, orders, bulk_orders, inventory,
│   │                               #   reconciliation, tracing, local_login, health, pagination
│   ├── core/                       # config, db, session, orm, auth, messaging, tracing,
│   │                               #   trace_collector, logging_json, workflow_metrics, initialization
│   ├── orders/                     # service, state_machine, broker, relay, orchestrator,
│   │                               #   activation_stub, activation_view, events, ntn, queries
│   ├── inventory/                  # api, service, queries, drift, reconcile, reconciliation, models
│   ├── assurance/                  # api, service, models, telemetry
│   └── tests/                      # 22 pytest / unittest modules
├── frontend/
│   └── src/app/
│       ├── pages/                  # login, orders, order-history, inventory, reconciliation,
│       │                           #   catalog, partners, drift-lab, assurance-demo
│       ├── services/               # local-auth, auth.interceptor, order.service
│       └── shared/layout/          # Shell navigation layout
├── docker/
│   ├── Dockerfile.backend          # API image
│   ├── Dockerfile.workers          # Relay, orchestrator, stub, inventory, reconciliation, collector
│   ├── fluent-bit.conf             # Structured JSON log collector config
│   ├── prometheus.yml              # Scrape targets (backend, orchestrator, reconciliation)
│   ├── prometheus-rules/           # orders.yml (SLO alert rules)
│   ├── tests/                      # tmf-slos.test.yml (promtool rule unit tests)
│   └── grafana/provisioning/       # Datasources & order-workflow.json dashboard
└── scripts/
    ├── setup-dev.sh / .ps1         # Local .env, JWT secret, and dev dependency bootstrap
    ├── simulate_1000_orders.py     # Concurrent TMF641 load generator
    └── reset_transactions.py       # Clears transactional data for clean demo runs
```

---

## Database Schema (`oss`)

PostgreSQL 16 runs with a single `oss` schema initialized automatically by the `db-migrate` container from [001-oss-schema.sql](artifacts/schema/001-oss-schema.sql) and [002-oss-seed-data.sql](artifacts/schema/002-oss-seed-data.sql) (**24 tables**):

| Domain | Tables | Purpose |
|---|---|---|
| **Auth & RBAC** | `partner`, `role`, `permission`, `role_permission`, `user_account`, `user_partner_membership`, `user_session` | Multi-tenant partner isolation, roles/permissions, Argon2id users, revocable sessions |
| **Orders & Outbox** | `service_order`, `order_request`, `order_idempotency`, `outbox_event`, `order_event` | Order lifecycle & batch IDs (`SB`/`MB`), advisory-locked idempotency digest, transactional outbox, append-only timeline |
| **Activation & Inventory** | `activation_operation`, `simulator_operation`, `service_instance` | Orchestrator activation tracking, stub source-of-truth records, TMF638 service inventory |
| **Reference Metadata** | `activation_metadata_value`, `activation_specification_default` | Active dropdown/enum values and service-specification defaults |
| **Reconciliation** | `reconciliation_run`, `reconciliation_snapshot`, `reconciliation_evidence`, `reconciliation_action` | Run history, SHA-256 deduplicated drifted snapshots, evidence, and `AUTO_FIX` actions |
| **Tracing** | `trace_collection_settings`, `trace_span` | Global tracing toggle and persisted OTLP spans (7-day TTL) |
| **Migrations** | `schema_migration` | Applied migration tracking |

**Quick DB access:**
```bash
# Open psql inside the running PostgreSQL container
docker compose exec postgres psql -U postgres -d oss

# List all tables in the oss schema
docker compose exec postgres psql -U postgres -d oss -c "\dt oss.*"
```

---

## How to Run

### 1. Prerequisites
- Git
- Docker & Docker Compose
- Node.js & npm (for frontend dev/tests)
- Python 3 (for local secret generation, venv, and tests)

### 2. Clone the Repository
```bash
git clone https://github.com/neetsingh/OSS.git
cd OSS
```

### 3. One-Command Dev Environment Setup
Generates `.env` (from `.env.example`), `.local-secrets/`, and installs frontend/backend dev dependencies idempotently:
```bash
# macOS / Linux
./scripts/setup-dev.sh            # add --skip-deps for Docker-only setup
```
```powershell
# Windows PowerShell
.\scripts\setup-dev.ps1           # add -SkipDeps for Docker-only setup
```

### 4. Start the Stack
```bash
docker compose up --build -d
docker compose ps
```
- **Frontend UI:** `http://localhost:4200`
- **API & Swagger Docs:** `http://localhost:8000/docs`
- **Kafka UI:** `http://localhost:8085` (Kafka broker on `localhost:9092` host / `kafka:9092` Docker)
- **Prometheus:** `http://localhost:9090` · **Grafana:** `http://localhost:3000` (`admin` / `admin`)

### 5. First Login & Default Seeding
- **Default partner:** `demo-partner` (`00000000-0000-4000-8000-000000000001`) is **seeded automatically** on first backend startup (idempotent).
- **Default accounts:** `admin` / `admin` (administrator) and `testuser` / `testuser` (scoped to `demo-partner`) are **seeded automatically** with `must_change_password = true`. Both prompt for a password change on first login at `http://localhost:4200` (additional accounts can be created via `python3 -m backend.core.create_user`).

### 6. VS Code End-to-End Debugging (Docker)
Start all 7 backend services with the optional localhost-only `debugpy` overlay (`5678`–`5684`):
```bash
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d \
  backend order-relay order-orchestrator activation_stub inventory-api inventory-reconciliation trace-collector
```
Then open **Run and Debug** (`Cmd+Shift+D`), select **`Docker: Debug ALL Backend Services`**, and press **`F5`**. Debug ports `5678`–`5684` are defined in [docker-compose.debug.yml](docker-compose.debug.yml).

### 7. Stop / Clean Up
```bash
docker compose down        # stop services, keep data
docker compose down -v     # stop services and wipe volumes
```

---

## Key Environment Variables

Only required runtime configuration is exposed (internal Kafka topic names, client IDs, and constants are defined in code; all DB connections share `OSS_DB_*`).

**How to configure:**
```bash
# 1. Create or edit your local .env file (setup-dev.sh does this automatically)
cp .env.example .env

# 2. Edit any variable in .env, then apply changes to running containers
docker compose up -d

# Or override variables inline for a single demo run
ACTIVATION_RETRY_ENABLED=true ACTIVATION_MAX_ATTEMPTS=3 docker compose up -d
FAILURE_RATE=0.25 RECONCILIATION_MODE=REPORT_ONLY docker compose up -d
```
*(In `docker-compose.yml`, values are interpolated from `.env` or your shell; `OSS_JWT_SECRET_FILE` is mounted automatically from `.local-secrets/jwt-signing-key`.)*

| Variable | Default | Purpose |
|---|---|---|
| `OSS_DB_HOST` / `OSS_DB_PORT` / `OSS_DB_NAME` / `OSS_DB_USER` / `OSS_DB_PASSWORD` | `localhost` / `5436` / `oss` / `postgres` / `postgres` | Shared PostgreSQL connection settings for API and workers |
| `KAFKA_BOOTSTRAP_SERVERS` | `localhost:9092` (`kafka:9092` in Compose) | Apache Kafka bootstrap servers |
| `ACTIVATION_STUB_URL` | `http://127.0.0.1:8001` (`http://activation_stub:8001` in Compose) | Activation stub base URL |
| `INVENTORY_URL` | *(optional; direct DB fallback if unset)* | Inventory API base URL (`http://inventory-api:8003` in Compose) |
| `OSS_JWT_SECRET` / `OSS_JWT_SECRET_FILE` | *(required, ≥32 bytes)* | HS256 JWT signing key |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:4200,http://127.0.0.1:4200` (Compose) | Allowed browser origins (empty disables CORS) |
| `OTEL_SERVICE_NAME` | per-service | OpenTelemetry `service.name` resource attribute |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | `http://localhost:4318/v1/traces` | OTLP HTTP trace collector endpoint |
| `FAILURE_RATE` | `0.10` | Probability (`0..1`) of simulated activation failure |
| `ENABLE_DRIFT_INJECTION` | `false` | Enables `POST /stub/activations/inject-drift` |
| `ACTIVATION_TIMEOUT_SECONDS` | `2` | HTTP client timeout calling activation stub |
| `ACTIVATION_RETRY_ENABLED` | `true` | Enables bounded retries in orchestrator |
| `ACTIVATION_MAX_ATTEMPTS` | `3` | Max attempts per order when retries are enabled |
| `RECONCILIATION_MODE` | `AUTO_FIX` | `AUTO_FIX` or `REPORT_ONLY` |
| `RECONCILIATION_INTERVAL_SECONDS` | `60` | Scheduled reconciliation interval |
| `RECONCILIATION_SCHEDULE_ENABLED` | `true` | Enables background scheduled reconciliation loop |

---

## Core Features & API Endpoints

| Area | Endpoint(s) | Notes |
|---|---|---|
| **Auth** | `POST /auth/login`, `GET /auth/session`, `POST /auth/change-password`, `POST /auth/logout` | Argon2id password check, 5-try / 15m lockout, revocable HS256 JWT (8h TTL), first-login password change flow |
| **Health** | `GET /`, `/health`, `/health/ready`, `/health/live` | Public probes |
| **TMF641 Orders** | `POST /tmf-api/serviceOrdering/v4/serviceOrder`, `GET .../{order_id}` | D2D/DTD (`IMSI` + `MSISDN`); `MNO_ROAMING` supports 4G/NB-IoT NTN (`S6a`, `S8`, `SGd`, `S6c`, `T6a`, `T6b`) & 5G NR-NTN (`N8`, `N12`, `N13`, `N9`, `N20`, `N21`, `N29`, `N33`) with one-click UI presets (`4G Standard`, `4G IoT / NIDD`, `5G Standard`, `5G IoT / NEF`, `4G + 5G Dual`, `All 4G`, `All 5G`); `batchId` is the first field (`SB...` / `MB...`) with advisory-locked idempotency and transactional outbox (`202 Accepted`) |
| **Order History** | `GET /service-orders`, `GET /service-orders/{order_id}`, `GET .../{order_id}/events` | Cursor pagination + append-only event timeline (`batch_id` shown first) |
| **CSV Export** | `GET /service-orders/export?start_at=...&end_at=...` | Timezone-aware range filter, RBAC-scoped, formula-safe CSV with `batch_id` first |
| **Bulk Orders** | `GET /activation-orders/bulk/template`, `GET /activation-orders/bulk/sample?count=1..500`, `POST /activation-orders/bulk/import` | Blank `.xlsx` template, sample workbook generator (1–500 rows), per-row import sharing one `MB...` batch ID (max 500 rows / 2 MB, formula & macro guards) |
| **TMF638 Inventory** | `GET /tmf-api/serviceInventory/v4/service`, `GET /services`, `GET /ntn-inventory/*` | Filtered by partner, device, and state (`batchId` shown first) |
| **Reconciliation** | `GET /reconciliation/history` (`?only_fixed=true`), `GET /reconciliation/history/export`, `GET .../{run_id}/export`, `GET /reconciliation/config`, `POST /reconciliation/run` | Admin-only; stores drifted devices only, date-range `.xlsx` export |
| **Tracing** | `GET/PUT /tracing/config`, `GET /tracing/traces/{trace_id}`, `GET /tracing/orders/{order_id}` | Admin-only; global collection toggle & 7-day span lookup |

---

## Drift Scenarios

### 1. Live End-to-End Implementation (`activation_stub` — Single & Batch Orders)
Only **`MISSING_IN_INVENTORY`** is actively produced during live single-order (`SB...`) and bulk/batch-order (`MB...`) activation flows:
- `SIMULATE_DRIFT_ON_TIMEOUT = True` is a **code constant** (not an env var) in [orchestrator.py](backend/orders/orchestrator.py). When `activation_stub` commits an operation and times out before responding (`FAILURE_RATE`, default `0.10`), `order-orchestrator` skips the inventory write, emits `order.failed.dlq` / manual-review events, and leaves a real `MISSING_IN_INVENTORY` drift for `inventory-reconciliation` to detect and fix.
  - **To toggle it:** edit `SIMULATE_DRIFT_ON_TIMEOUT = False` (or `True`) in [orchestrator.py](backend/orders/orchestrator.py) and restart the worker (`./backend` is bind-mounted in Compose):
    ```bash
    docker compose restart order-orchestrator
    ```
    - `True` (default): skips inventory write on timeout-after-commit to create live `MISSING_IN_INVENTORY` drift.
    - `False`: performs idempotent lookup/retry and completes the order without creating drift.

**How to demo live `MISSING_IN_INVENTORY` drift recovery:**
1. **Start the stack** (both `ACTIVATION_RETRY_ENABLED=true` and `RECONCILIATION_SCHEDULE_ENABLED=true` are enabled by default):
   ```bash
   docker compose up --build -d
   docker compose ps
   ```
2. **Submit a batch of orders** via the **Orders** page (single `SB...` or bulk XLSX `MB...`) or the load script:
   ```bash
   python3 scripts/simulate_1000_orders.py --username admin --password <your-password> --count 50 --concurrency 10 --wait
   ```
   With `FAILURE_RATE=0.10`, a subset of orders will trigger a timeout-after-commit in `activation_stub`.
3. **Verify the drift was created** (UI or API):
   - Open **Order History** (`http://localhost:4200`) and inspect orders marked for manual review — their event timeline records `activation_stub timed out after recording the operation; inventory was skipped (MISSING_IN_INVENTORY drift)`, and the **Trace** link shows the span across API → Relay → Orchestrator → Activation Stub.
   - Or query via `curl`:
     ```bash
     TOKEN=$(curl -sS -X POST http://localhost:8000/auth/login \
       -H "Content-Type: application/json" \
       -d '{"username":"admin","password":"<your-password>"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")

     # List manual-review orders
     curl -sS "http://localhost:8000/service-orders?status=manual_review" -H "Authorization: Bearer $TOKEN"

     # Inspect an order's event timeline and trace
     curl -sS "http://localhost:8000/service-orders/<ORDER_ID>/events" -H "Authorization: Bearer $TOKEN"
     curl -sS "http://localhost:8000/tracing/orders/<ORDER_ID>" -H "Authorization: Bearer $TOKEN"
     ```
4. **Trigger reconciliation and confirm `AUTO_FIX`:**
   - Either wait up to `RECONCILIATION_INTERVAL_SECONDS` (`60`s) for the scheduled scan, use the **Reconciliation Console**, or run manually:
     ```bash
     # Trigger an immediate reconciliation scan (admin)
     curl -sS -X POST http://localhost:8000/reconciliation/run -H "Authorization: Bearer $TOKEN"

     # Check fixed drift findings
     curl -sS "http://localhost:8000/reconciliation/history?only_fixed=true" -H "Authorization: Bearer $TOKEN"

     # Confirm the service is restored in TMF638 Inventory
     curl -sS "http://localhost:8000/tmf-api/serviceInventory/v4/service" -H "Authorization: Bearer $TOKEN"
     ```
5. **Check observability:**
   - **Grafana:** `http://localhost:3000/d/order-workflow` (failure-reason donut shows `activation_timeout_drift`, plus SLO panels).
   - **Prometheus metrics:**
     ```bash
     curl -sS "http://localhost:9090/api/v1/query?query=oss_order_failures_by_reason_total"
     curl -sS "http://localhost:9090/api/v1/query?query=oss_order_results_total"
     ```

### 2. Simulated Scenarios in Drift Lab (UI)
All 10 NTN snapshot-comparison scenarios are simulated interactively in the **Drift Lab** UI ([oss-drift-cases.ts](frontend/src/app/pages/drift-lab/oss-drift-cases.ts)) for walkthrough, verification steps, and resolution rules (classifier logic also lives in [drift.py](backend/inventory/drift.py)):

| Group | Scenario (`id`) | Drift Condition |
|---|---|---|
| **Subscriber** | `missing-subscriber` | Order expects a subscriber record, but HSS/UDM snapshot has none |
| **Subscriber** | `parked-subscriber` | Order expects `ACTIVE`, but subscriber remains `PARKED` |
| **Subscriber** | `imsi-mismatch` | Subscriber record is bound to a different `IMSI` than ordered |
| **Subscriber** | `msisdn-mismatch` | Subscriber `MSISDN` differs from the activation order |
| **Connectivity** | `apn-mismatch` | Connectivity policy APN differs from the ordered APN |
| **Connectivity** | `mode-mismatch` | Order requests `NIDD`, but provisioned policy is `IP` |
| **Policy** | `qos-mismatch` | Provisioned QoS tier does not match the ordered tier |
| **Policy** | `region-mismatch` | Allowed regions in policy omit a region requested in the order |
| **Partner Routing** | `roaming-route-missing` | Required 4G/NB-IoT NTN (`S6a`, `S8`, `SGd`, `S6c`, `T6a`, `T6b`) or 5G NR-NTN (`N8`, `N12`, `N13`, `N9`, `N20`, `N21`, `N29`, `N33`) roaming route missing |
| **Inventory** | `inventory-state-mismatch` | Completed activation expects `ACTIVE`, but TMF638 inventory remains `PENDING` |

*(The live reconciler in [drift.py](backend/inventory/drift.py) also guards against `MISSING_IN_STUB`, `STATE_MISMATCH` with `mismatchedFields`, `AMBIGUOUS_DEVICE`, and `SUBSCRIBER_PARKED`.)*

---

## Observability

- **Structured logs:** JSON logs with `trace_id`, `span_id`, `order_id`, `device_id`, `partner_id`, and `state` via [logging_json.py](backend/core/logging_json.py) and [events.py](backend/orders/events.py), collected by Fluent Bit (`docker/fluent-bit.conf`).
- **Prometheus metrics:** Configured in [prometheus.yml](docker/prometheus.yml) to scrape three targets:
  - `backend:8000/metrics` — `orders_received_total` (bounded partner cardinality)
  - `order-orchestrator:8002` — `oss_order_results_total`, `oss_order_failures_by_reason_total`, `oss_activation_request_duration_seconds`, `activation_attempts_total`, `order_state_transitions_total`, `orders_by_state`, `order_dlq_messages`
  - `inventory-reconciliation:8004/metrics` — `reconciliation_drift_total`, `reconciliation_current_drift`, `reconciliation_last_run_timestamp`
- **OpenTelemetry tracing:** End-to-end W3C trace context propagation across **API → Outbox Relay → Orchestrator → Activation Stub → Inventory API** (and Reconciliation), persisted by `trace-collector` into `oss.trace_span` and daily JSONL files under `traces/traces-YYYY-MM-DD.jsonl` (7-day TTL).
- **Grafana dashboard:** [order-workflow.json](docker/grafana/provisioning/dashboards/order-workflow.json) (`NTN Device Activation Orders — Operations & SLOs`, available at `http://localhost:3000/d/order-workflow`) covering Golden Signals, 99% SLO & Error Budget, latency percentiles, failure root causes, lifecycle funnel, DLQ depth, tenant intake, and worker capacity.
- **SLO alert rules:** Defined in [orders.yml](docker/prometheus-rules/orders.yml) and unit-tested with `promtool` in [tmf-slos.test.yml](docker/tests/tmf-slos.test.yml):
  1. `OrderSuccessRateSLOBreach` — terminal order success rate `< 99%` over `5m` (`for: 2m`, severity `warning`).
  2. `ActivationLatencySLOBreach` — activation p95 latency `> 2s` over `5m` (`for: 2m`, severity `warning`).

---

## Service Assurance

The prototype includes an interactive **Assurance / SLOs** simulation page in the UI at `http://localhost:4200/assurance-demo` (redirected from `/assurance`, implemented in [assurance-demo.component.ts](frontend/src/app/pages/assurance-demo/assurance-demo.component.ts) and [scenarios.ts](frontend/src/app/pages/assurance-demo/scenarios.ts)). It models the **Part 3** production scenarios step-by-step with live metrics, OpenTelemetry trace spans, copyable 3GPP/PromQL operator commands, and an isolated Grafana dashboard ([service-assurance.json](docker/grafana/provisioning/dashboards/service-assurance.json)).

### Interactive UI Scenarios (`Assurance / SLOs`)

| Scenario | Steps | What It Demonstrates |
|---|---|---|
| **`01 / INCIDENT A` — Active, but not attached** | 8 | 80 of 1,000 devices show `ACTIVE` (`200 OK`) with **0 alarms** and 92% attach rate. Systematically rules out OSS orders/outbox/DLQ, SIM/eSIM (`SM-DP+`), subscriber MSISDN/IMSI binding & GNSS/NAS (`EMM Cause 7`), and policy/APN/NIDD/S8 before confirming HSS/UDM `am-data` sync gap (`Nudm_SDM`). Remediates only the 80 records idempotently, verifies `1,000/1,000` in `Nudm_UECM`, and adds a batch-attach SLI alert. |
| **`02 / INCIDENT B` — The slow burn** | 5 | `BEAM-5` PDU session success falls `99.2% → 98.6% → 96.5%` and median uplink latency rises `350 ms → 400 ms → 490 ms` (+40%) while a static `95%` threshold stays silent. Detected by `1h`/`6h` burn-rate alerting (`3.5×` burn on a 1% SLO budget) against a same-beam, same-pass baseline. Localizes across 5 layers (`Satellite / beam`, `Gateway`, `vRAN`, `Core`, `Partner`), flags unavailable SINR telemetry, steers 35% of eligible IoT traffic to `BEAM-6`, and verifies recovery. |
| **`03 / CLOSED LOOP` — Guarded beam failover** | 4 | Automated detect → diagnose → guardrail check → remediate → verify loop on `BEAM-5` (250 devices). Enforces **blast-radius cap** (`250 ≤ 500`), **confidence threshold** (`0.85 ≥ 0.60`), **rate limit** (`1 action/beam/hour`), **backup capacity check** (`BEAM-6`), **rollback token** (`rb-beam5-001`), and audit trail. |
| **`04 / ROLLBACK` — When recovery fails** | 4 | Alternate closed-loop outcome where post-change verification slips (`96.4%` / `500 ms`): automatically rolls back to `BEAM-5`, freezes auto-retries (`3600s`), pages on-call, and keeps the incident **OPEN** (no false "resolved"). |

### UI Features & Telemetry
- **Tabs per step:** `Evidence`, `Impact`, and `Playbook` (3GPP/PromQL ops commands for `UDM`, `AMF`, `SM-DP+`, `SMF/UPF`, `RAN RIC`, and `Gateway` APIs).
- **Embedded Trace Viewer:** Renders step-by-step OpenTelemetry spans with `simulation=true`, `slo.scenario`, `slo.phase`, `slo.success_pct`, `slo.latency_ms`, `slo.affected`, `slo.error_budget_burn`, and `ntn.step.*` attributes.
- **Isolated Demo Metrics & Dashboard:** Publishes simulated metrics via [telemetry.py](backend/assurance/telemetry.py) (`oss_assurance_demo_success_ratio`, `oss_assurance_demo_latency_seconds`, `oss_assurance_demo_affected`, `oss_assurance_demo_burn_ratio`, `oss_assurance_demo_step`, `oss_assurance_demo_alarm_level`, `oss_assurance_demo_events_total`) to Prometheus and [service-assurance.json](docker/grafana/provisioning/dashboards/service-assurance.json).

### Part 3 Requirement Mapping

| Part 3 Requirement | Coverage in This Repo |
|---|---|
| **1–3. Incident A** (root causes, first 4h response, preventive OSS controls) | Simulated end-to-end in `01 / INCIDENT A` (OSS, SIM/eSIM, subscriber MSISDN/IMSI, policy, HSS/UDM ruling-out flow, targeted resync, batch-attach SLI alert) |
| **4. Incident B** (why static thresholds miss it, burn-rate & pass-aware detection, 5-layer localization) | Simulated end-to-end in `02 / INCIDENT B` (`95%` static threshold vs. `1h`/`6h` burn rate, same-beam/pass baseline, 5-layer correlation, missing-SINR flagging) |
| **5. Service impact model** (resource → service → partner → SLA) | Shown per step via the `Impact` view and batch scoping (`BEAM-5` → PDU session → `Partner A` → `250`/`350` devices) |
| **6. SLIs, SLOs & burn-rate alert rules** | Target & burn-ratio math shown in UI (`≥ 99.0%` 30-day SLO, `3.5×` burn); live prototype order SLO rules in [orders.yml](docker/prometheus-rules/orders.yml) |
| **7. Closed-loop remediation & guardrails** | Simulated in `03 / CLOSED LOOP` and `04 / ROLLBACK` (blast-radius cap, confidence score, rate limit, backup check, rollback token, freeze window, audit log) |
| **8. Partner communication & SLA reporting** | Partner escalation/update steps and provisional SLA impact notes included in scenario timelines (`Incident A`, `B`, `Closed Loop`, `Rollback`) |
| **9. Assurance operating model** (ownership, on-call, escalation, KPIs) | Reflected in step ownership labels (`OSS`, `SIM ops`, `Device`, `Policy`, `Core`, `RAN ops`, human escalation on rollback). Full multi-site org model (Bangalore, Espoo, Mountain View) and monthly SLA credit formulas are documented outside this prototype repo. |

> **Note:** All telemetry on `/assurance-demo` is **synthetic (`simulation=true`)** and isolated from live order/inventory metrics (`orders_received_total`, `oss_order_results_total`).

---

## Testing

### Core Requirement Coverage
| Requirement | Primary Test Files |
|---|---|
| **State machine** | `backend/tests/test_state_machine.py` |
| **Idempotency** | `backend/tests/test_orders.py`, `backend/tests/test_duplicate_activation.py`, `backend/tests/test_tmf.py`, `backend/tests/test_live_inventory.py` |
| **Reconciliation** | `backend/tests/test_drift_classifier.py`, `backend/tests/test_reconciliation_history.py`, `backend/tests/test_live_inventory.py`, `backend/tests/test_trace_evidence.py` |
| **SLO alerts** | `docker/tests/tmf-slos.test.yml` |

### Run Commands
```bash
# Backend pure-Python smoke tests (no DB required)
python3 -m pytest backend/tests/test_drift_classifier.py backend/tests/test_state_machine.py -v

# Full backend suite (requires venv test extras + disposable migrated PostgreSQL DB)
python3 -m pytest backend/tests -q

# Frontend build & unit tests (after npm ci in frontend/)
(cd frontend && npm run build && npm test -- --watch=false)

# Submit 1,000 simulated TMF641 orders (with optional --wait for terminal outcomes)
python3 scripts/simulate_1000_orders.py --username <user> --password <pass> --count 1000 --concurrency 20 --wait

# Prometheus SLO alert rule tests
docker run --rm -v "$PWD/docker:/checks:ro" --entrypoint promtool prom/prometheus:latest \
  test rules /checks/tests/tmf-slos.test.yml
```

### Test Files Inventory (40 files)

**Backend (`backend/tests/` — 22 files)**

| File | Coverage |
|---|---|
| `test_assurance.py` | Metrics collector, health monitor, SLO compliance, incidents, alerting |
| `test_assurance_demo_telemetry.py` | Demo telemetry export and scenario/step validation |
| `test_auth.py` | JWT signing key enforcement, revocation, auth & partner isolation |
| `test_batch_id.py` | `SB`/`MB` batch ID generation, scope override, TMF order/inventory first-field serialization, CSV export |
| `test_bulk_orders.py` | `.xlsx` template, sample generator (1–500 rows), safe upload limits, 500-row cap, partial results, shared `MB...` batch ID, auth |
| `test_drift_classifier.py` | All 10 NTN drift cases, `SUBSCRIBER_PARKED`, sorted list comparison |
| `test_duplicate_activation.py` | Duplicate activation guards across partners, failed orders, orphan stubs |
| `test_live_inventory.py` | DB-rolled-back workflow guards, stub/inventory idempotency, retries, drift |
| `test_local_login.py` | Argon2id login, session restore/logout, lockout, invalid hash handling |
| `test_main_contract.py` | API contracts for removed routes, cursor pagination, inventory filters |
| `test_orchestrator.py` | Timeout lookup, latency histogram, conflict handling, NTN context check |
| `test_order_workflow.py` | Opt-in concurrent E2E order, activation, inventory, reconciliation, trace |
| `test_orders.py` | Order submit, idempotency, replay-key reservation (SQLAlchemy & psycopg) |
| `test_orm_workflow.py` | Session rollback, psycopg transaction preservation, order-to-inventory |
| `test_reconciliation_history.py` | Scheduled/manual run summaries, error recording, `REPORT_ONLY` API |
| `test_relay_node.py` | Kafka broker metadata node lookup and fallback |
| `test_simulator_faults.py` | Stub fault split (`rejected` vs `timeout`) and failure trace attributes |
| `test_state_machine.py` | All order state transition pairs and unknown state rejection |
| `test_tmf.py` | TMF v4 validation, canonical digest, roaming routes, activation metadata |
| `test_trace_evidence.py` | OTLP collector storage, toggle, expiry, reconciliation XLSX export |
| `test_tracing.py` | Span route resolution and W3C trace context propagation on publish |
| `test_workflow_config.py` | Workflow `OSS_DB_*` settings and `.env` loading |

**Frontend (`frontend/src/app/` — 17 files)**

| File | Coverage |
|---|---|
| `app.spec.ts` | App bootstrap, router outlet, navigation links |
| `app.routes.spec.ts` | Route guards, lazy routes, login redirects, query-param restore |
| `services/auth.interceptor.spec.ts` | Bearer token injection and 401 session expiry |
| `services/local-auth.service.spec.ts` | Login, session restore, logout, expiry timer |
| `services/order.service.spec.ts` | HTTP client calls for orders, inventory, reconciliation, traces |
| `pages/assurance-demo/assurance-demo.component.spec.ts` | Assurance demo playback and controls |
| `pages/assurance-demo/assurance-telemetry.service.spec.ts` | Demo telemetry submission |
| `pages/catalog/catalog.component.spec.ts` | Service catalog view |
| `pages/drift-lab/oss-drift.component.spec.ts` | 10 Drift Lab synthetic scenarios, playback, retry reuse, reset |
| `pages/inventory/inventory.component.spec.ts` | Inventory filters and table |
| `pages/inventory/reconciliation-console.component.spec.ts` | Reconciliation config, history, manual run, XLSX export |
| `pages/inventory/trace-viewer.component.spec.ts` | Trace span tree rendering |
| `pages/login/login.component.spec.ts` | Login form validation and submit |
| `pages/order-history/order-history.component.spec.ts` | Order listing, timelines, trace ID check, time-range CSV export |
| `pages/orders/orders.component.spec.ts` | NTN form, metadata defaults, bulk upload |
| `pages/orders/trace-control.component.spec.ts` | Global trace collection toggle |
| `pages/partners/partners.component.spec.ts` | Active partner directory |

**Infrastructure (1 file)**

| File | Coverage |
|---|---|
| `docker/tests/tmf-slos.test.yml` | Prometheus rule tests for `OrderSuccessRateSLOBreach` & `ActivationLatencySLOBreach` |

---

## Assumptions (Part 2)

- **D2D / DTD order model:** Orders represent consumer smartphone Direct-to-Device activations identified strictly by **`IMSI` + `MSISDN`**, decoupled from handset hardware. Dual-mode IMSIs may carry both 4G/NB-IoT NTN and 5G NR-NTN `roamingRoutes` simultaneously.
- **Simulated core network:** `activation_stub` simulates 3GPP provisioning with a configurable `FAILURE_RATE` (default `0.10`); no live HSS/UDM/PCF/SMF/AMF or SIM/eSIM integration is included.
- **Intentional drift demo:** `SIMULATE_DRIFT_ON_TIMEOUT = True` is hardcoded in [orchestrator.py](backend/orders/orchestrator.py) so timeout-after-commit reliably produces live `MISSING_IN_INVENTORY` drift for reconciliation demos.
- **Idempotency & auth:** Partners authenticate and send a unique `externalId` (and optional `Idempotency-Key`) plus `X-Correlation-ID`. Static partner/IR.21 routing profiles are represented via `partnerId` + `roamingRoutes`.
- **Development-scale infrastructure:** PostgreSQL 16, Apache Kafka (KRaft), Prometheus, Grafana, and the OTLP trace collector run as single-node containers with local dev credentials and no TLS/mTLS.

---

## Known Gaps
- **Transport & service auth:** Internal service-to-service HTTP, Kafka, and monitoring endpoints lack TLS/mTLS; credentials and localhost ports are strictly for development.
- **Single-node infrastructure:** PostgreSQL, Kafka, Prometheus, and the trace collector run as single-node containers with no HA failover or automated backups.
- **Simulated network layer:** Activation and post-activation connectivity verification are stubbed; there is no live 3GPP core (AMF/SMF/UPF/UDM/PCF) or SIM/eSIM integration.
- **Alert routing:** Prometheus evaluates SLO rules locally without Alertmanager routing (PagerDuty, Slack, partner notifications) or multi-window burn-rate alerts.
- **Full-scan reconciliation:** Reconciliation compares full snapshots on each run rather than incremental/event-driven delta checks.

---

## What Changes for Production at 10 Million Devices

| Area | Prototype | Production (10M Devices) |
|---|---|---|
| **Database** | Single PostgreSQL 16 instance, unpartitioned tables | Managed HA PostgreSQL with read replicas, partitioning by `partner_id` / time, connection pooling (PgBouncer), and cold archival to object storage |
| **Messaging & Outbox** | Polling relay (`SELECT ... FOR UPDATE SKIP LOCKED`), single-broker Kafka (`RF=1`, 3 partitions) | Log-based CDC outbox (Debezium), multi-AZ Kafka cluster (`RF=3`, `min.insync.replicas=2`), partitioned by `partner_id`/`device_id`, dead-letter replay tooling |
| **Orchestration & Activation** | Single orchestrator process (`max_poll_records=1`), sync HTTP stub | Horizontally scaled consumer groups with durable workflow engine (e.g., Temporal), circuit breakers, per-partner rate limits, async callbacks, and post-activation attach verification |
| **Reconciliation** | Periodic full snapshot comparison (`AUTO_FIX` on 1 service) | Sharded, incremental reconciliation driven by change streams/watermarks, tiered cadences (hot newly activated batches vs. full sweep), blast-radius limits, and approval gates before bulk auto-fix |
| **Observability & Cardinality** | Local Prometheus (`90d`), traces in PostgreSQL (`7d`), Fluent Bit file logs | Federated/long-term metrics (Thanos/Mimir), dedicated trace backend (Tempo/Jaeger) with tail-based sampling, centralized log store (Loki/OpenSearch), strict label cardinality budgets (no unbounded device/order labels), Alertmanager with multi-window burn-rate alerts |
| **Security & Multi-Tenancy** | Local HS256 JWT secret file, plaintext internal HTTP | OIDC/SSO + short-lived RS256/ES256 tokens, mTLS (service mesh) for all east-west traffic, secrets manager/KMS with rotation, PostgreSQL Row-Level Security (RLS), immutable audit logs |
| **Operations & Deployment** | `docker compose up` on one host | Kubernetes with HPA/KEDA autoscaling on Kafka consumer lag, blue-green/canary rollouts, IaC (Terraform/Helm), multi-region DR with defined RPO/RTO |

---

## Committed Artifacts & Key Files
- **[docker-compose.yml](docker-compose.yml)** & **[docker-compose.debug.yml](docker-compose.debug.yml)** — Full stack and optional `debugpy` overlay (`5678`–`5684`).
- **[artifacts/schema/001-oss-schema.sql](artifacts/schema/001-oss-schema.sql)** & **[artifacts/schema/002-oss-seed-data.sql](artifacts/schema/002-oss-seed-data.sql)** — PostgreSQL schema and seed data.
- **[artifacts/apidog/oss-ntn-e2e.postman_collection.json](artifacts/apidog/oss-ntn-e2e.postman_collection.json)** — End-to-end Postman/Apidog collection.
- **[docker/prometheus.yml](docker/prometheus.yml)** & **[docker/prometheus-rules/orders.yml](docker/prometheus-rules/orders.yml)** — Prometheus scrape config and SLO alert rules.
- **[docker/tests/tmf-slos.test.yml](docker/tests/tmf-slos.test.yml)** — `promtool` unit tests for SLO alert rules.
- **[docker/grafana/provisioning/dashboards/order-workflow.json](docker/grafana/provisioning/dashboards/order-workflow.json)** — Order workflow Grafana dashboard.
