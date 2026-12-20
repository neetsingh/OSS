-- Fresh-installation PostgreSQL 16+ schema for the NTN OSS application.
-- Creates the oss schema and all active tables, constraints, and indexes.
BEGIN;

CREATE SCHEMA IF NOT EXISTS oss;
CREATE EXTENSION IF NOT EXISTS btree_gist;
SET LOCAL search_path = oss, public;

CREATE TABLE IF NOT EXISTS oss.schema_migration (
    version     text PRIMARY KEY,
    description text NOT NULL,
    applied_at  timestamptz NOT NULL DEFAULT now()
);

-- Core partner & local operator auth tables
CREATE TABLE IF NOT EXISTS oss.partner (
    partner_id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    external_partner_id text NOT NULL UNIQUE,
    status              text NOT NULL
);

-- Role & permission metadata (RBAC)
CREATE TABLE IF NOT EXISTS oss.role (
    role_key    text PRIMARY KEY CHECK (role_key ~ '\S'),
    label       text NOT NULL CHECK (label ~ '\S'),
    description text
);

CREATE TABLE IF NOT EXISTS oss.permission (
    permission_key text PRIMARY KEY CHECK (permission_key ~ '\S'),
    label          text NOT NULL CHECK (label ~ '\S'),
    category       text NOT NULL CHECK (category ~ '\S'),
    description    text
);

CREATE TABLE IF NOT EXISTS oss.role_permission (
    role_key       text NOT NULL REFERENCES oss.role(role_key) ON DELETE CASCADE,
    permission_key text NOT NULL REFERENCES oss.permission(permission_key) ON DELETE CASCADE,
    PRIMARY KEY (role_key, permission_key)
);

CREATE TABLE IF NOT EXISTS oss.user_account (
    user_id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    username              text NOT NULL CHECK (username = btrim(username) AND length(username) BETWEEN 1 AND 200),
    password_hash         text NOT NULL,
    role_key              text NOT NULL DEFAULT 'readonly' REFERENCES oss.role(role_key),
    is_admin              boolean NOT NULL DEFAULT false,
    is_active             boolean NOT NULL DEFAULT true,
    must_change_password  boolean NOT NULL DEFAULT false,
    failed_login_attempts integer NOT NULL DEFAULT 0,
    locked_until          timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now(),
    updated_at            timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS user_account_username_lower_idx
    ON oss.user_account (lower(username));

CREATE TABLE IF NOT EXISTS oss.user_partner_membership (
    user_id    uuid NOT NULL REFERENCES oss.user_account(user_id) ON DELETE CASCADE,
    partner_id uuid NOT NULL REFERENCES oss.partner(partner_id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, partner_id)
);
CREATE INDEX IF NOT EXISTS user_partner_membership_partner_idx
    ON oss.user_partner_membership (partner_id);

CREATE TABLE IF NOT EXISTS oss.user_session (
    session_hash bytea PRIMARY KEY,
    user_id      uuid NOT NULL REFERENCES oss.user_account(user_id) ON DELETE CASCADE,
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS user_session_user_idx ON oss.user_session (user_id);
CREATE INDEX IF NOT EXISTS user_session_expiry_idx ON oss.user_session (expires_at);

-- Service inventory & ordering tables
CREATE TABLE IF NOT EXISTS oss.service_instance (
    service_id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    partner_id                    uuid NOT NULL REFERENCES oss.partner(partner_id),
    product_ref                   text NOT NULL,
    protected_device_ref          text NOT NULL,
    configuration_state           text NOT NULL,
    connection_verification_state text NOT NULL,
    updated_at                    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (service_id, partner_id)
);

CREATE TABLE IF NOT EXISTS oss.service_order (
    batch_id          text,
    order_id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    partner_id        uuid NOT NULL REFERENCES oss.partner(partner_id),
    partner_order_ref text NOT NULL,
    idempotency_key   text NOT NULL,
    request_digest    text NOT NULL,
    service_id        uuid,
    status            text NOT NULL,
    correlation_id    text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (partner_id, partner_order_ref),
    UNIQUE (partner_id, idempotency_key),
    FOREIGN KEY (service_id, partner_id) REFERENCES oss.service_instance(service_id, partner_id)
);
CREATE INDEX IF NOT EXISTS service_order_created_id_idx
    ON oss.service_order (created_at DESC, order_id DESC);
CREATE INDEX IF NOT EXISTS service_order_batch_id_idx
    ON oss.service_order (batch_id)
    WHERE batch_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS oss.order_request (
    order_id    uuid PRIMARY KEY REFERENCES oss.service_order(order_id),
    product_ref text NOT NULL,
    device_ref  text NOT NULL,
    iccid       text,
    ntn_payload jsonb
);

CREATE TABLE IF NOT EXISTS oss.order_idempotency (
    partner_id      uuid NOT NULL REFERENCES oss.partner(partner_id),
    idempotency_key text NOT NULL,
    order_id        uuid NOT NULL REFERENCES oss.service_order(order_id),
    PRIMARY KEY (partner_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS oss.activation_operation (
    operation_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id        uuid NOT NULL REFERENCES oss.service_order(order_id),
    operation_kind  text NOT NULL,
    target_ref      text NOT NULL,
    status          text NOT NULL,
    attempt_count   integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    next_attempt_at timestamptz,
    last_checked_at timestamptz,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (order_id, operation_kind, target_ref)
);

CREATE TABLE IF NOT EXISTS oss.outbox_event (
    event_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id      uuid REFERENCES oss.service_order(order_id),
    event_type    text NOT NULL,
    routing_key   text NOT NULL,
    payload       jsonb NOT NULL,
    trace_context jsonb,
    created_at    timestamptz NOT NULL DEFAULT now(),
    published_at  timestamptz,
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    last_error    text
);

CREATE TABLE IF NOT EXISTS oss.order_event (
    event_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id        uuid NOT NULL REFERENCES oss.service_order(order_id) ON DELETE CASCADE,
    occurred_at     timestamptz NOT NULL DEFAULT clock_timestamp(),
    tier            text NOT NULL,
    level           text NOT NULL,
    code            text NOT NULL,
    message         text NOT NULL,
    trace_id        text,
    source_service  text,
    source_instance text,
    broker_node     text
);
CREATE INDEX IF NOT EXISTS order_event_order_time_idx
    ON oss.order_event (order_id, occurred_at, event_id);

CREATE TABLE IF NOT EXISTS oss.simulator_operation (
    operation_id uuid PRIMARY KEY,
    product_ref  text NOT NULL,
    device_ref   text NOT NULL,
    status       text NOT NULL CHECK (status IN ('completed')),
    ntn_context  jsonb,
    completed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS simulator_operation_device_idx
    ON oss.simulator_operation (device_ref);

-- Advisory reference metadata for activation orders
CREATE TABLE IF NOT EXISTS oss.activation_metadata_value (
    type_key        text NOT NULL CHECK (type_key IN (
        'category', 'action', 'state', 'priority', 'serviceSpecification',
        'imsiType', 'dataMode', 'apnName', 'region', 'qosTier',
        'subscriberState', 'roamingRoute'
    )),
    code            text NOT NULL CHECK (code ~ '\S' AND length(code) <= 200),
    label           text NOT NULL CHECK (label ~ '\S' AND length(label) <= 200),
    sort_order      integer NOT NULL DEFAULT 0,
    is_active       boolean NOT NULL DEFAULT true,
    is_illustrative boolean NOT NULL DEFAULT false,
    description     text,
    PRIMARY KEY (type_key, code)
);

CREATE TABLE IF NOT EXISTS oss.activation_specification_default (
    specification_type  text NOT NULL DEFAULT 'serviceSpecification'
        CHECK (specification_type = 'serviceSpecification'),
    specification_code  text NOT NULL,
    characteristic_type text NOT NULL
        CHECK (characteristic_type IN ('qosTier', 'apnName', 'dataMode', 'priority')),
    value_code          text NOT NULL,
    is_illustrative     boolean NOT NULL DEFAULT false,
    PRIMARY KEY (specification_code, characteristic_type),
    FOREIGN KEY (specification_type, specification_code)
        REFERENCES oss.activation_metadata_value(type_key, code),
    FOREIGN KEY (characteristic_type, value_code)
        REFERENCES oss.activation_metadata_value(type_key, code),
    CHECK (characteristic_type <> 'dataMode' OR value_code IN ('IP', 'NIDD'))
);

-- Reconciliation history and evidence
CREATE TABLE IF NOT EXISTS oss.reconciliation_run (
    run_id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source           text NOT NULL CHECK (source IN ('manual', 'scheduled')),
    mode             text NOT NULL CHECK (mode IN ('REPORT_ONLY', 'AUTO_FIX')),
    status           text NOT NULL CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    requested_at     timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    finished_at      timestamptz,
    counts           jsonb,
    remaining_counts jsonb,
    fix_count        integer,
    error            text
);
CREATE INDEX IF NOT EXISTS reconciliation_run_requested_idx
    ON oss.reconciliation_run (requested_at DESC, run_id DESC);

CREATE TABLE IF NOT EXISTS oss.reconciliation_snapshot (
    snapshot_hash text PRIMARY KEY,
    devices       jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS oss.reconciliation_evidence (
    run_id        uuid PRIMARY KEY REFERENCES oss.reconciliation_run(run_id) ON DELETE CASCADE,
    captured_at   timestamptz NOT NULL DEFAULT now(),
    snapshot_hash text NOT NULL REFERENCES oss.reconciliation_snapshot(snapshot_hash),
    remaining     jsonb
);
CREATE INDEX IF NOT EXISTS reconciliation_evidence_captured_idx
    ON oss.reconciliation_evidence (captured_at);

CREATE TABLE IF NOT EXISTS oss.reconciliation_action (
    run_id    uuid NOT NULL REFERENCES oss.reconciliation_evidence(run_id) ON DELETE CASCADE,
    device_id text NOT NULL,
    action    jsonb NOT NULL,
    PRIMARY KEY (run_id, device_id)
);

-- OpenTelemetry trace collector storage
CREATE TABLE IF NOT EXISTS oss.trace_collection_settings (
    singleton  boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    enabled    boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS oss.trace_span (
    trace_id    text NOT NULL CHECK (trace_id ~ '^[0-9a-f]{32}$'),
    span_id     text NOT NULL CHECK (span_id ~ '^[0-9a-f]{16}$'),
    captured_at timestamptz NOT NULL DEFAULT now(),
    span        jsonb NOT NULL,
    PRIMARY KEY (trace_id, span_id)
);
CREATE INDEX IF NOT EXISTS trace_span_captured_idx ON oss.trace_span (captured_at);

INSERT INTO oss.schema_migration (version, description) VALUES
    ('001-oss-schema', 'fresh-install OSS schema with batch_id first on service_order')
ON CONFLICT (version) DO NOTHING;

COMMIT;
