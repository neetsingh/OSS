export interface Partner {
  partner_id: string;
  external_partner_id: string;
  status: 'active' | 'suspended' | 'inactive';
}

export interface ActivationMetadataValue {
  type_key: string;
  code: string;
  label: string;
  is_illustrative: boolean;
  description?: string | null;
  defaults?: Partial<SpecificationDefaults>;
}

export interface SpecificationDefaults {
  qosTier: string;
  apnName: string;
  dataMode: 'IP' | 'NIDD';
  priority: string;
}

export function hasCompleteSpecificationDefaults(defaults: Partial<SpecificationDefaults> | undefined): defaults is SpecificationDefaults {
  return !!defaults?.qosTier && !!defaults.apnName && !!defaults.priority &&
    (defaults.dataMode === 'IP' || defaults.dataMode === 'NIDD');
}

export interface ServiceOrder {
  order_id: string;
  partner_id: string;
  partner_order_ref: string;
  batch_id?: string | null;
  status: 'accepted' | 'processing' | 'pending_retry' | 'completed' | 'failed' | 'manual_review' | 'outcome_unknown' | 'retry_wait';
  service_id: string | null;
  created_at: string;
  updated_at: string;
  product_ref?: string;
  device_ref?: string;
  correlation_id?: string | null;
}

export interface TmfNtnOrder {
  id: string;
  externalId: string;
  partnerId: string;
  batchId?: string | null;
  state: 'acknowledged' | 'inProgress' | 'completed' | 'failed' | 'held';
  correlationId: string | null;
  createdAt: string;
  updatedAt: string;
  simulation: true;
  simulationScope: 'ntn-intent-simulation';
}

export type RoamingRoute =
  | 'S6a' | 'N8' | 'N12' | 'N13'
  | 'S8' | 'N9'
  | 'SGd' | 'S6c' | 'N20' | 'N21'
  | 'T6a' | 'T6b' | 'N29' | 'N33';

export interface NtnActivationInput {
  batchId?: string;
  partnerId: string;
  externalId: string;
  priority: string;
  specificationId: string;
  specificationName: string;
  imsi: string;
  msisdn: string;
  imsiType: 'OSS_LOCAL' | 'MNO_ROAMING';
  dataMode: 'IP' | 'NIDD';
  apnName: string;
  allowedRegions: string[];
  qosTier: string;
  subscriberState: 'ACTIVE' | 'PARKED';
  roamingRoutes?: RoamingRoute[];
}

export interface BulkActivationResult {
  batchId?: string | null;
  accepted: number;
  created?: number;
  replayed?: number;
  rejected: number;
  results: {
    row: number;
    reference: string;
    status: 'accepted' | 'rejected';
    created?: boolean;
    message: string;
    orderId?: string;
    batchId?: string | null;
  }[];
}

export interface TmfService {
  id: string;
  partnerId: string;
  deviceId: string;
  state: 'ACTIVE' | 'PARKED' | 'TERMINATED' | 'FAILED' | 'DRIFTED';
  serviceSpec: string;
  orderId: string | null;
  externalId: string | null;
  batchId?: string | null;
  activationRef: string | null;
  updatedAt: string;
  reconciled?: boolean;
  driftType?: string | null;
}

export interface InventoryFilters {
  deviceId: string;
  partnerId: string;
  state: string;
}

export interface InventoryOrder extends Omit<ServiceOrder, 'product_ref' | 'device_ref'> {
  external_partner_id: string;
  product_ref: string | null;
  device_ref: string | null;
  configuration_state: string | null;
  connection_verification_state: string | null;
  ntn_payload?: {
    category: string;
    priority?: string | null;
    serviceOrderItem: {
      service: {
        serviceSpecification: { id: string; name?: string | null };
        serviceCharacteristic: { name: string; value: string | string[] }[];
      };
    }[];
  } | null;
}

export interface OrderCursor {
  created_at: string;
  order_id: string;
}

export interface OrderPage {
  orders: InventoryOrder[];
  next_cursor: OrderCursor | null;
}

export interface OrderEvent {
  event_id: number;
  occurred_at: string;
  tier: string;
  level: string;
  code: string;
  message: string;
  trace_id: string | null;
  source_service?: string | null;
  source_instance?: string | null;
  broker_node?: string | null;
}

export interface TraceAttribute {
  key: string;
  value?: { string_value?: string; stringValue?: string; int_value?: string | number; intValue?: string | number };
}

export interface TraceSpan {
  display_name?: string;
  trace_id: string;
  span_id: string;
  parent_span_id: string;
  name: string;
  start_time_unix_nano?: string;
  end_time_unix_nano?: string;
  resource?: { attributes?: TraceAttribute[] };
  attributes?: TraceAttribute[];
  status?: { code?: string | number; message?: string };
  events?: { name?: string; attributes?: TraceAttribute[] }[];
  [key: string]: unknown;
}

export interface TraceRecord {
  trace_id: string;
  spans: TraceSpan[];
}

export interface TraceCollectionConfig {
  enabled: boolean;
  updated_at: string;
}

export interface ServiceInstance {
  service_id: string;
  partner_id: string;
  product_ref: string;
  protected_device_ref: string;
  configuration_state: 'unknown' | 'configured' | 'parked' | 'failed';
  connection_verification_state: 'unknown' | 'verified' | 'failed';
}

export interface Product {
  ref: string;
  name: string;
  description: string;
}

export interface DriftFinding {
  driftType: 'MISSING_IN_STUB' | 'MISSING_IN_INVENTORY' | 'STATE_MISMATCH';
  deviceId: string;
  serviceId?: string | null;
  activationRef?: string | null;
  reason?: string;
}

export interface ReconciliationRun {
  run_id: string;
  source: 'manual' | 'scheduled';
  mode: 'REPORT_ONLY' | 'AUTO_FIX';
  status: 'queued' | 'running' | 'completed' | 'failed';
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  counts: Record<string, number | undefined> | null;
  remaining_counts: Record<string, number | undefined> | null;
  fix_count: number | null;
  device_count?: number | null;
  error: string | null;
}

export interface ReconciliationCursor {
  requested_at: string;
  run_id: string;
}

export interface ReconciliationHistoryPage {
  runs: ReconciliationRun[];
  next_cursor: ReconciliationCursor | null;
}

export interface ReconciliationReport {
  runId: string;
  mode: 'REPORT_ONLY';
  counts: Record<string, number>;
  findings: DriftFinding[];
}

export interface ReconciliationConfig {
  mode: 'REPORT_ONLY' | 'AUTO_FIX';
  intervalSeconds: number;
}
