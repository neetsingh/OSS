-- Test fixtures for local development
BEGIN;

INSERT INTO oss.partner (partner_id, external_partner_id, status)
VALUES (
  '550e8400-e29b-41d4-a716-446655440000'::uuid,
  'partner-dev-1',
  'active'
) ON CONFLICT DO NOTHING;

INSERT INTO oss.source_system (name, owner, domain, interface_name)
VALUES (
  'Development Simulator',
  'oss-team',
  'activation-simulator',
  'HTTP/JSON'
) ON CONFLICT DO NOTHING;

COMMIT;
