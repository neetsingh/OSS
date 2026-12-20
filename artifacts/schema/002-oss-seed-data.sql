-- Consolidated idempotent seed and illustrative reference data for NTN OSS.
-- Values are advisory suggestions only and do not configure real network services.
BEGIN;

SET LOCAL search_path = oss, public;

INSERT INTO oss.trace_collection_settings (singleton) VALUES (true)
ON CONFLICT DO NOTHING;

-- Roles & permissions metadata
INSERT INTO oss.role (role_key, label, description) VALUES
    ('admin', 'Administrator', 'Full access to orders, bulk imports, inventory, tracing, and reconciliation.'),
    ('readonly', 'Read-only Operator', 'Read-only access to view orders, inventory, traces, and export reports.')
ON CONFLICT (role_key) DO NOTHING;

INSERT INTO oss.permission (permission_key, label, category, description) VALUES
    ('orders:read', 'View orders', 'orders', 'View activation orders, order history, and event timelines.'),
    ('orders:write', 'Create & import orders', 'orders', 'Submit single activation orders and import bulk Excel workbooks.'),
    ('orders:export', 'Export order reports', 'orders', 'Download order history CSV reports.'),
    ('bulk:template', 'Download bulk templates', 'orders', 'Download blank Excel templates and generate sample workbooks.'),
    ('inventory:read', 'View inventory', 'inventory', 'View provisioned service inventory.'),
    ('traces:read', 'View traces', 'tracing', 'View distributed traces and global trace collection status.'),
    ('traces:manage', 'Manage trace settings', 'tracing', 'Toggle global trace collection on or off.'),
    ('reconciliation:read', 'View & export reconciliation', 'reconciliation', 'View reconciliation runs, config, and export XLSX reports.'),
    ('reconciliation:run', 'Run reconciliation', 'reconciliation', 'Trigger manual reconciliation scans.'),
    ('partners:read', 'View partners & metadata', 'partners', 'View active partners and activation reference metadata.')
ON CONFLICT (permission_key) DO NOTHING;

INSERT INTO oss.role_permission (role_key, permission_key)
SELECT 'admin', permission_key FROM oss.permission
ON CONFLICT (role_key, permission_key) DO NOTHING;

INSERT INTO oss.role_permission (role_key, permission_key) VALUES
    ('readonly', 'orders:read'),
    ('readonly', 'orders:export'),
    ('readonly', 'inventory:read'),
    ('readonly', 'traces:read'),
    ('readonly', 'reconciliation:read'),
    ('readonly', 'partners:read')
ON CONFLICT (role_key, permission_key) DO NOTHING;

INSERT INTO oss.activation_metadata_value (type_key, code, label, sort_order, is_illustrative) VALUES
    ('category', 'NTN_ACTIVATION', 'NTN activation', 10, true),
    ('action', 'add', 'Add', 10, true),
    ('state', 'acknowledged', 'Acknowledged', 10, true),
    ('state', 'inProgress', 'In progress', 20, true),
    ('state', 'completed', 'Completed', 30, true),
    ('state', 'failed', 'Failed', 40, true),
    ('state', 'held', 'Held', 50, true),
    ('priority', '1', '1', 10, true),
    ('priority', '2', '2', 20, true),
    ('priority', '3', '3', 30, true),
    ('serviceSpecification', 'NTN_IoT_Connectivity_CFS', 'NTN IoT Connectivity', 10, true),
    ('serviceSpecification', 'NTN_IoT_IP_CFS', 'NTN IoT IP Connectivity', 20, true),
    ('serviceSpecification', 'NTN_D2D_Connectivity_CFS', 'NTN D2D Connectivity', 30, true),
    ('serviceSpecification', 'NTN_Roaming_Connectivity_CFS', 'NTN Roaming Connectivity', 40, true),
    ('imsiType', 'OSS_LOCAL', 'OSS local', 10, true),
    ('imsiType', 'MNO_ROAMING', 'MNO roaming', 20, true),
    ('dataMode', 'NIDD', 'NIDD', 10, true),
    ('dataMode', 'IP', 'IP', 20, true),
    ('apnName', 'oss.iot.nidd', 'oss.iot.nidd', 10, true),
    ('apnName', 'oss.iot.ip', 'oss.iot.ip', 20, true),
    ('apnName', 'oss.d2d.ip', 'oss.d2d.ip', 30, true),
    ('apnName', 'oss.roaming.ip', 'oss.roaming.ip', 40, true),
    ('region', 'US', 'US', 10, true),
    ('region', 'CA', 'CA', 20, true),
    ('region', 'IN', 'IN', 30, true),
    ('qosTier', 'STANDARD', 'STANDARD', 10, true),
    ('qosTier', 'ECONOMY', 'ECONOMY', 20, true),
    ('qosTier', 'PRIORITY', 'PRIORITY', 30, true),
    ('qosTier', 'PREMIUM', 'PREMIUM', 40, true),
    ('qosTier', 'CRITICAL', 'CRITICAL', 50, true),
    ('subscriberState', 'ACTIVE', 'Active', 10, true),
    ('subscriberState', 'PARKED', 'Parked / pre-provisioned', 20, true),
    ('roamingRoute', 'S6a', 'S6a (4G/NB-IoT · Auth & Mobility · Diameter)', 10, true),
    ('roamingRoute', 'N8', 'N8 (5G NR-NTN · Auth & Mobility · SEPP)', 11, true),
    ('roamingRoute', 'N12', 'N12 (5G NR-NTN · Auth & Mobility · SEPP)', 12, true),
    ('roamingRoute', 'N13', 'N13 (5G NR-NTN · Auth & Mobility · SEPP)', 13, true),
    ('roamingRoute', 'S8', 'S8 (4G/NB-IoT · User Plane · GTP-U/GTP-C)', 20, true),
    ('roamingRoute', 'N9', 'N9 (5G NR-NTN · User Plane · vUPF↔hUPF)', 21, true),
    ('roamingRoute', 'SGd', 'SGd (4G/NB-IoT · SMS & Messaging · Diameter)', 30, true),
    ('roamingRoute', 'S6c', 'S6c (4G/NB-IoT · SMS & Messaging · Diameter)', 31, true),
    ('roamingRoute', 'N20', 'N20 (5G NR-NTN · SMS & Messaging · SMSF)', 32, true),
    ('roamingRoute', 'N21', 'N21 (5G NR-NTN · SMS & Messaging · SMSF)', 33, true),
    ('roamingRoute', 'T6a', 'T6a (4G/NB-IoT · IoT / Non-IP · SCEF)', 40, true),
    ('roamingRoute', 'T6b', 'T6b (4G/NB-IoT · IoT / Non-IP · SCEF)', 41, true),
    ('roamingRoute', 'N29', 'N29 (5G NR-NTN · IoT / Non-IP · NEF)', 42, true),
    ('roamingRoute', 'N33', 'N33 (5G NR-NTN · IoT / Non-IP · NEF)', 43, true)
ON CONFLICT (type_key, code) DO NOTHING;

UPDATE oss.activation_metadata_value AS metadata
SET description = examples.description
FROM (VALUES
    ('NTN_IoT_Connectivity_CFS', 'An example NTN connectivity profile for IoT devices, capturing subscriber identity, data mode, APN, regions and QoS in an activation order.'),
    ('NTN_IoT_IP_CFS', 'An example IoT profile for IP-based data connectivity, recording the subscriber, IP APN, permitted regions and requested QoS.'),
    ('NTN_D2D_Connectivity_CFS', 'An example direct-to-device satellite connectivity profile for a compatible handset, with subscriber, regional and QoS details captured in the order.'),
    ('NTN_Roaming_Connectivity_CFS', 'An example roaming-partner connectivity profile recording a partner subscriber identity and requested regional and QoS settings.')
) AS examples(code, description)
WHERE metadata.type_key = 'serviceSpecification'
  AND metadata.code = examples.code
  AND metadata.is_illustrative
  AND metadata.description IS NULL;

INSERT INTO oss.activation_specification_default
    (specification_code, characteristic_type, value_code, is_illustrative)
SELECT examples.specification_code, characteristic.characteristic_type, characteristic.value_code, true
FROM (VALUES
    ('NTN_IoT_Connectivity_CFS', 'STANDARD', 'oss.iot.nidd', 'NIDD', '2'),
    ('NTN_IoT_IP_CFS', 'STANDARD', 'oss.iot.ip', 'IP', '2'),
    ('NTN_D2D_Connectivity_CFS', 'PRIORITY', 'oss.d2d.ip', 'IP', '2'),
    ('NTN_Roaming_Connectivity_CFS', 'STANDARD', 'oss.roaming.ip', 'IP', '2')
) AS examples(specification_code, qos_tier, apn_name, data_mode, priority)
JOIN oss.activation_metadata_value AS specification
    ON specification.type_key = 'serviceSpecification'
    AND specification.code = examples.specification_code
    AND specification.is_illustrative
CROSS JOIN LATERAL (VALUES
    ('qosTier', examples.qos_tier),
    ('apnName', examples.apn_name),
    ('dataMode', examples.data_mode),
    ('priority', examples.priority)
) AS characteristic(characteristic_type, value_code)
JOIN oss.activation_metadata_value AS reference
    ON reference.type_key = characteristic.characteristic_type
    AND reference.code = characteristic.value_code
ON CONFLICT (specification_code, characteristic_type) DO NOTHING;

INSERT INTO oss.schema_migration (version, description) VALUES
    ('002-seed-data', 'consolidated activation metadata, defaults, and trace collector settings')
ON CONFLICT (version) DO NOTHING;

COMMIT;
