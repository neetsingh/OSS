# Working Order-to-Inventory Prototype

A runnable Direct-to-Device (**D2D / DTD**) NTN OSS prototype for service activation, inventory, drift reconciliation, observability, and interactive Service Assurance scenarios. Starts with **one command** (`docker compose up --build -d`).

## Assumptions
- **D2D / DTD model:** Subscribers are identified by **`IMSI/SUPI` + `MSISDN`** (decoupled from handset hardware). Dual-mode IMSIs support both **4G/NB-IoT NTN** and **5G NR-NTN** roaming routes simultaneously.
- **Simulated core:** `activation_stub` simulates 3GPP provisioning (`FAILURE_RATE=0.10`). No live HSS/UDM, PCF, SMF/AMF, or SM-DP+ is connected.
- **Demo defaults:** `ACTIVATION_RETRY_ENABLED=true`, `RECONCILIATION_SCHEDULE_ENABLED=true`, and `SIMULATE_DRIFT_ON_TIMEOUT=true` are enabled out of the box so retries, scheduled reconciliation, and live `MISSING_IN_INVENTORY` drift recovery work immediately.
- **Dev infrastructure:** Single-node Docker services (no TLS/mTLS); production hardens security, HA, and scale (see below).

---

## Quick Start

```bash
git clone https://github.com/neetsingh/OSS.git
cd OSS

# Build and start all 18 containers (auto-generates .local-secrets/jwt-signing-key on first run)
docker compose up --build -d
docker compose ps
```

No manual setup is required before starting Docker:
- **`secrets-init`** automatically generates a random 64-character hex JWT signing key at `.local-secrets/jwt-signing-key` (mounted read-only into `backend` and `inventory-api` at `/run/secrets/jwt-signing-key`) if one does not already exist.
- **`db-migrate`** and **`kafka-init`** automatically initialize the PostgreSQL schema/seed data and Kafka topics, and `backend` seeds the default `admin` / `testuser` accounts on startup.
- **`.env` is optional** — every variable in `docker-compose.yml` has a working default. Run `./scripts/setup-dev.sh` (Windows: `.\scripts\setup-dev.ps1`) only if you want to create a local `.env` for persistent overrides or install local Python/Node dependencies for running tests outside Docker.

| Service | URL / Port | Credentials |
|---|---|---|
| **Web UI** | `http://localhost:4200` | `admin` / `admin` · `testuser` / `testuser` *(prompts password change on first login)* |
| **API & Swagger** | `http://localhost:8000/docs` | JWT via `/auth/login` |
| **Grafana** | `http://localhost:3000` | `admin` / `admin` |
| **Grafana Tempo** | `http://localhost:3200` | — *(TraceQL & OTLP trace store)* |
| **Prometheus** | `http://localhost:9090` | — *(Metrics scraping, PromQL & SLO alert evaluation)* |
| **Kafka UI** | `http://localhost:8085` | Broker: `localhost:9092` (host) / `kafka:9092` (Docker) |
| **PostgreSQL 16** | `localhost:5436` (`oss` schema, 24 tables) | `postgres` / `postgres` |

To stop: `docker compose down` *(add `-v` to wipe data and reinitialize cleanly).*

---

## Tech Stack

| Layer | Technologies | Purpose / Used For |
|---|---|---|
| **Frontend** | Angular 21 (Standalone Components, Signals, Lazy Routes), TypeScript, Vitest, Nginx | Operator & partner SPA for NTN order submission, bulk XLSX upload, order history, inventory, Drift Lab, trace tree viewer, and Service Assurance SLO simulations |
| **Backend & Workers** | Python, FastAPI, Uvicorn, Pydantic v2, SQLAlchemy 2, `openpyxl` | TMF641/638 v4 API gateway, advisory-lock idempotency, outbox relay, activation orchestrator, inventory & drift reconciliation workers, and XLSX import/export |
| **Data & Messaging** | PostgreSQL 16 (`oss` schema, 24 tables), Apache Kafka 3.9 (KRaft, `RF=1`), Kafka UI | Transactional order/outbox/inventory/RBAC persistence, durable at-least-once event streaming (`orders.submissions.v1`, `orders.dlq.v1`), and topic inspection |
| **Observability** | OpenTelemetry (OTLP/HTTP + W3C `traceparent`), Prometheus, Grafana, Grafana Tempo, Fluent Bit | End-to-end distributed tracing (`oss.trace_span` + Tempo TraceQL), 5s/10s metrics scraping & SLO burn-rate evaluation, 3 provisioned Grafana dashboards, and structured JSON log shipping |
| **Security & Testing** | Argon2id password hashing, HS256 JWT, Docker Compose, Pytest, `promtool` | Role-based authentication & revocable sessions, 18-container local orchestration, unit/integration test suites, and Prometheus SLO rule verification |

---

## Architecture

```mermaid
flowchart LR
    UI["Angular 21 UI (:4200)"] --> API["FastAPI (:8000)"]
    API --> PG[("PostgreSQL 16 (:5436)\n24 tables")]
    API -->|"outbox_event"| RELAY["order-relay"]
    RELAY -->|"acks=all"| KAFKA[["Kafka 3.9 KRaft (:9092)"]]
    KAFKA --> ORCH["order-orchestrator (:8002)"]
    ORCH --> STUB["activation_stub (:8001)"]
    ORCH --> INV["inventory-api (:8003)"]
    INV --> PG
    RECON["reconciliation (:8004)"] --> INV & STUB & PG
    API & RELAY & ORCH & STUB & INV & RECON -.->|"OTLP"| OTLP["trace-collector (:4318)"]
    OTLP -.->|"forward"| TEMPO["Grafana Tempo (:3200)"]
    OTLP --> PG
    PROM["Prometheus (:9090)"] -.->|"scrape"| API & ORCH & RECON
    GRAF["Grafana (:3000)"] --> PROM & TEMPO
```

- **Sync path (`HTTP 202`):** API validates TMF641 payload, acquires sorted PostgreSQL advisory locks, saves `service_order` + `outbox_event` in **one transaction**, and returns immediately.
- **Async path (at-least-once):** `order-relay` (`SKIP LOCKED`) publishes to Kafka 3.9 KRaft (`acks=all`, 7 topics initialized via `kafka-init`) with W3C trace headers → `order-orchestrator` runs the state machine & retries → `activation_stub` activates → `inventory-api` records `ACTIVE` / `PARKED` → `inventory-reconciliation` scans and fixes drift every 60s.

---

## Architecture & Presentation Decks

| Deliverable | Coverage |
|---|---|
| [Part-1_OSS_Target_Architecture.pptx](Part-1_OSS_Target_Architecture.pptx) | 11 slides · Current vs. Target OSS Architecture, TM Forum ODA/eTOM, NTN Inventory & Ephemeris, Build/Buy, Roadmap, Observability & Risks |
| [Part-2_Order_inventory_prototype.pptx](Part-2_Order_inventory_prototype.pptx) | 19 slides · End-to-End Prototype Code Walkthrough (Angular 21, FastAPI 11 routers, PG 24 tables, Kafka 3.9, Workers, Grafana/Prometheus/Tempo/SLOs) |
| [Part-3_Service_Assurance_SLOs.pptx](Part-3_Service_Assurance_SLOs.pptx) | 15 slides · Incident A & B (Problem → Detection Tiers → Root Cause + PromQL → NTN Remediation → Prevention & Outcome), Impact Model, Closed-Loop & SLAs |

---

## Configuration (Minimal)

All defaults live in [.env.example](.env.example) and [docker-compose.yml](docker-compose.yml). You only need **4 switches** for demos:

| Variable | Default | Impact & What Happens |
|---|---|---|
| `FAILURE_RATE` | `0.10` | Controls how often `activation_stub` errors (`503`) or times out. Higher = more retries, DLQ, and drift; `0.0` = all succeed. |
| `SIMULATE_DRIFT_ON_TIMEOUT` | `true` | `true`: on timeout-after-commit, orchestrator skips inventory write, marks `manual_review`, emits DLQ, and creates live **`MISSING_IN_INVENTORY`** drift. `false`: checks `GET /operations/{id}`, writes inventory, and marks **`completed`**. |
| `ACTIVATION_RETRY_ENABLED` | `true` | `true`: retries transient errors with exponential backoff (up to `ACTIVATION_MAX_ATTEMPTS`). `false`: 1 attempt only; first failure goes straight to `failed` / DLQ. |
| `RECONCILIATION_MODE` | `AUTO_FIX` | `AUTO_FIX`: automatically repairs drift in `inventory-api` (`RESTORE_ACTIVE` / `MARK_DRIFTED`). `REPORT_ONLY`: logs findings & XLSX reports without modifying inventory. |

<details>
<summary>Optional local overrides (commented out in <code>.env.example</code>)</summary>

| Variable | Default | What Happens If Changed |
|---|---|---|
| `ACTIVATION_MAX_ATTEMPTS` | `3` | Max attempts per order when retries are enabled. Higher = better flaky-call recovery, higher latency. |
| `ACTIVATION_TIMEOUT_SECONDS` | `2` | Client timeout calling `activation_stub`. Keep `< 6` to trigger simulated timeout-after-commit. |
| `RECONCILIATION_INTERVAL_SECONDS` | `60` | Background scan frequency. Lower (e.g. `15`) = faster live drift fix during demos. |
| `RECONCILIATION_SCHEDULE_ENABLED` | `true` | `false`: stops background scans; reconciliation runs only via UI or `POST /reconciliation/run`. |
| `ENABLE_DRIFT_INJECTION` | `false` | `true`: enables `POST /stub/activations/inject-drift` to delete a stub row (`MISSING_IN_STUB`). |
| `FRONTEND_PORT` | `4200` | Changes host UI port (and updates default CORS origins). |
| `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` | `admin` / `admin` | Sets Grafana login credentials at `http://localhost:3000`. |

</details>

Override any switch inline without editing files:
```bash
SIMULATE_DRIFT_ON_TIMEOUT=false docker compose up -d order-orchestrator
FAILURE_RATE=0.10 RECONCILIATION_MODE=REPORT_ONLY docker compose up -d
```

---

## Live Demo: `MISSING_IN_INVENTORY` Drift Recovery

Works **out of the box** with the default `SIMULATE_DRIFT_ON_TIMEOUT=true`:

1. **Submit a batch of orders** via the UI (`/orders` — single `SB...` or bulk XLSX `MB...`) or script:
   ```bash
   python3 scripts/simulate_1000_orders.py --username admin --password <your-password> --count 50 --concurrency 10 --wait
   ```
2. **Inspect the drift:** Open **Order History** (`http://localhost:4200`) to view orders marked `manual_review` (`MISSING_IN_INVENTORY drift`) and click **Trace** to see the full OpenTelemetry span tree.
3. **Trigger reconciliation (or wait 60s for the scheduled scan):**
   ```bash
   TOKEN=$(curl -sS -X POST http://localhost:8000/auth/login -H "Content-Type: application/json" \
     -d '{"username":"admin","password":"<your-password>"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")
   curl -sS -X POST http://localhost:8000/reconciliation/run -H "Authorization: Bearer $TOKEN"
   curl -sS "http://localhost:8000/reconciliation/history?only_fixed=true" -H "Authorization: Bearer $TOKEN"
   ```
4. **Verify:** Check the restored service in **Inventory** (`/inventory`) and open Grafana at `http://localhost:3000/d/order-workflow`.

### Simulating Order Creation Faults & Drift

`activation_stub` (`backend/orders/activation_stub.py`) uses `BatchFailureScheduler` (`FAILURE_BATCH_SIZE = 10`) with `FAILURE_RATE` (default `0.10` = 1 failure per 10 orders):

- **Default (`FAILURE_MODE = "timeout"`):** Every failed order triggers **`ACTIVATION_RESPONSE_TIMEOUT`** (6.0s delay > `ACTIVATION_TIMEOUT_SECONDS=2`). With `SIMULATE_DRIFT_ON_TIMEOUT=true`, the orchestrator skips the inventory write and creates **`MISSING_IN_INVENTORY` drift** (`manual_review`).
- **Simulating all 4 fault codes (`"mixed"` / `"error"`):** To also trigger the 3 core/gateway rejection codes during order creation, set `FAILURE_MODE = "mixed"` (50% timeouts + 50% rejections) or `"error"` (100% rejections) in `backend/orders/activation_stub.py`, increase `FAILURE_RATE` (e.g. `0.40` in `.env`), restart `activation_stub` (`docker compose up -d activation_stub`), and submit a batch of orders:
  - `SUBSCRIBER_PROFILE_SYNC_DELAY`
  - `PARTNER_GATEWAY_UNAVAILABLE`
  - `CORE_PROVISIONING_OVERLOADED`
  - `ACTIVATION_RESPONSE_TIMEOUT`

*(The other 9 NTN drift cases — `missing-subscriber`, `parked-subscriber`, `imsi-mismatch`, `msisdn-mismatch`, `apn-mismatch`, `mode-mismatch`, `qos-mismatch`, `region-mismatch`, `roaming-route-missing`, `inventory-state-mismatch` — are simulated interactively in **Drift Lab** at `/drift-lab` via [oss-drift-cases.ts](frontend/src/app/pages/drift-lab/oss-drift-cases.ts).)*

---

## Core APIs & D2D/DTD Order Model

| Endpoint | Purpose |
|---|---|
| `POST /auth/login` · `GET /auth/session` · `POST /auth/logout` | Argon2id + revocable HS256 JWT auth & RBAC |
| `POST /tmf-api/serviceOrdering/v4/serviceOrder` | TMF641 activation (`IMSI/SUPI` + `MSISDN`, idempotent, `202 Accepted`) |
| `GET /service-orders` · `/service-orders/{id}/events` · `/service-orders/export` | Cursor history, timeline events, formula-safe CSV |
| `GET /activation-orders/bulk/template` · `POST .../import` | Bulk `.xlsx` import (up to 500 rows, shared `MB...` batch ID) |
| `GET /tmf-api/serviceInventory/v4/service` · `GET /services` | TMF638 inventory filtered by device, partner, and state |
| `GET /reconciliation/history` · `POST /reconciliation/run` | Drift run history, `AUTO_FIX`/`REPORT_ONLY`, single-sheet `.xlsx` export |
| `GET /tracing/traces/{trace_id}` · `/tracing/orders/{order_id}` | Persisted OpenTelemetry trace lookup (7-day TTL) |
| `GET /health`, `/health/ready`, `/health/live` · `GET /partners`, `/activation-metadata` | Readiness/liveness probes, partner directory, NTN spec defaults |

**Angular 21 UI Routes:** `/login`, `/orders`, `/order-history`, `/inventory`, `/traces/:traceId`, `/drift-lab`, `/assurance-demo` (alias `/assurance`), `/catalog`, `/partners`.

**MNO Roaming Routes (dual-mode 4G + 5G supported):**
- **4G / NB-IoT NTN:** `S6a` (Auth), `S8` (Data), `SGd` / `S6c` (SMS), `T6a` / `T6b` (IoT/NIDD)
- **5G NR-NTN:** `N8` / `N12` / `N13` (Auth), `N9` (Data), `N20` / `N21` (SMS), `N29` / `N33` (IoT/NEF)
- UI includes additive multi-tech presets: **`4G Standard`**, **`4G IoT / NIDD`**, **`5G Standard`**, **`5G IoT / NEF`**, **`4G + 5G Dual`**, **`All 4G`**, **`All 5G`**.

---

## Observability & Service Assurance

- **Structured logs (ELK-ready NDJSON):** All 7 Python services log flat JSON lines via Fluent Bit ([fluent-bit.conf](docker/fluent-bit.conf)) to `./logs/<container>.log` (`20M` rotation, 5 files, gzip).
- **Prometheus metrics:** Scraped every `10s` (`15s` global) from `backend:8000/metrics`, `order-orchestrator:8002`, and `inventory-reconciliation:8004/metrics` ([prometheus.yml](docker/prometheus.yml), 90d TSDB).
- **OpenTelemetry traces:** Propagated across API → Relay → Orchestrator → Stub → Inventory; persisted in `oss.trace_span` and daily JSONL files under `./traces/traces-YYYY-MM-DD.jsonl` (7-day retention).
- **Grafana dashboards:** [order-workflow.json](docker/grafana/provisioning/dashboards/order-workflow.json) (`23` panels: Golden Signals, 99% SLO, Error Budget Remaining, p95 latency, failure breakdown) and [service-assurance.json](docker/grafana/provisioning/dashboards/service-assurance.json) (`7` panels: isolated synthetic demo metrics).
- **SLO alerts ([orders.yml](docker/prometheus-rules/orders.yml)):** `OrderSuccessRateSLOBreach` (`< 99%` over `5m`, `for: 2m`) and `ActivationLatencySLOBreach` (`p95 > 2s` over `5m`, `for: 2m`), evaluated in Prometheus (`:9090/alerts`). *Note: Alertmanager external paging is not implemented in the current prototype (planned for production).*
- **Service Assurance UI (`/assurance-demo`):** Interactive walkthrough of **Part 3** scenarios (`01 / INCIDENT A`, `02 / INCIDENT B`, `03 / CLOSED LOOP`, `04 / ROLLBACK`) with `Evidence` / `Impact` / `Playbook` tabs and embedded Trace Viewer ([scenarios.ts](frontend/src/app/pages/assurance-demo/scenarios.ts)). Telemetry is synthetic (`simulation=true`).

---

## Testing

| Requirement | Test File(s) |
|---|---|
| **State machine** | `backend/tests/test_state_machine.py` |
| **Idempotency** | `backend/tests/test_orders.py`, `backend/tests/test_duplicate_activation.py`, `backend/tests/test_tmf.py` |
| **Reconciliation** | `backend/tests/test_drift_classifier.py`, `backend/tests/test_reconciliation_history.py`, `backend/tests/test_live_inventory.py` |
| **Assurance & Telemetry** | `backend/tests/test_assurance.py`, `backend/tests/test_assurance_demo_telemetry.py`, `backend/tests/test_tracing.py` |
| **SLO alerts** | `docker/tests/tmf-slos.test.yml` |

```bash
# Pure-Python smoke tests (no DB required)
python3 -m pytest backend/tests/test_state_machine.py backend/tests/test_drift_classifier.py -v

# Full backend suite (with Docker Postgres on :5436)
OSS_DB_HOST=127.0.0.1 OSS_DB_PORT=5436 OSS_DB_NAME=oss OSS_DB_USER=postgres OSS_DB_PASSWORD=postgres \
  OSS_JWT_SECRET_FILE=.local-secrets/jwt-signing-key python3 -m pytest backend/tests -q

# Frontend build & unit tests
(cd frontend && npm run build && npm test -- --watch=false)

# Prometheus SLO alert rule tests
docker run --rm -v "$PWD/docker:/checks:ro" --entrypoint promtool prom/prometheus:latest \
  test rules /checks/tests/tmf-slos.test.yml
```

---

## Known Gaps & Production at 10 Million Devices

| Area | Prototype | Production (10M Devices) |
|---|---|---|
| **Database** | Single PostgreSQL 16 (`:5436`), unpartitioned | HA Postgres with read replicas, partitioning by `partner_id`/time, PgBouncer, S3 archival |
| **Messaging** | Polling relay + single Kafka broker (`RF=1`) | Debezium CDC outbox, multi-AZ Kafka (`RF=3`, `min.insync.replicas=2`), DLQ replay tooling |
| **Orchestration** | 1 worker (`max_poll_records=1`), sync stub | Horizontally scaled workers / Temporal, live 3GPP adapters, circuit breakers, post-activation attach verify |
| **Reconciliation** | Periodic full snapshot compare | Sharded incremental delta sweeps, blast-radius caps, approval gates before bulk auto-fix |
| **Observability** | Local Prometheus + PG/Tempo traces (`:3200`) + file logs | Mimir/Thanos, Tempo (S3 + tail sampling), Loki/ELK, Alertmanager burn-rate paging, strict cardinality caps |
| **Security & Infra** | Local HS256 secret, plaintext HTTP, Compose | OIDC/mTLS (service mesh), Vault/KMS, Postgres RLS, Kubernetes with KEDA/HPA & multi-region DR |

---

## Key Committed Files
- [docker-compose.yml](docker-compose.yml) · [docker-compose.debug.yml](docker-compose.debug.yml) · [.env.example](.env.example)
- [001-oss-schema.sql](artifacts/schema/001-oss-schema.sql) · [002-oss-seed-data.sql](artifacts/schema/002-oss-seed-data.sql) · [oss-ntn-e2e.postman_collection.json](artifacts/apidog/oss-ntn-e2e.postman_collection.json)
- [orchestrator.py](backend/orders/orchestrator.py) · [relay.py](backend/orders/relay.py) · [activation_stub.py](backend/orders/activation_stub.py) · [tmf_orders_inventory.py](backend/api/tmf_orders_inventory.py) · [drift.py](backend/inventory/drift.py)
- [simulate_1000_orders.py](scripts/simulate_1000_orders.py) · [reset_transactions.py](scripts/reset_transactions.py) · [setup-dev.sh](scripts/setup-dev.sh)
- [prometheus.yml](docker/prometheus.yml) · [tempo.yml](docker/tempo.yml) · [orders.yml](docker/prometheus-rules/orders.yml) · [tmf-slos.test.yml](docker/tests/tmf-slos.test.yml) · [fluent-bit.conf](docker/fluent-bit.conf)
- [order-workflow.json](docker/grafana/provisioning/dashboards/order-workflow.json) · [service-assurance.json](docker/grafana/provisioning/dashboards/service-assurance.json) · [ntn-amr-slos.json](docker/grafana/provisioning/dashboards/ntn-amr-slos.json)
