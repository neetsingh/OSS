export interface Snapshot {
  subscriberPresent: boolean;
  subscriberState: string;
  imsi: string;
  msisdn: string;
  apn: string;
  dataMode: string;
  qosTier: string;
  allowedRegions: string[];
  roamingRoutes: string[];
  inventoryState: string;
}

export interface DriftVerification {
  title: string;
  steps: { source: string; detail: string }[];
  rule: string;
  probe: string;
}

export interface DriftCase {
  id: string;
  label: string;
  group: string;
  description: string;
  action: string;
  observed: Partial<Snapshot>;
  verification?: DriftVerification;
}

export interface SnapshotFinding {
  field: string;
  expectedSource: string;
  observedSource: string;
  expected: string;
  observed: string;
}

interface Comparison {
  key: keyof Snapshot;
  label: string;
  expectedSource: string;
  observedSource: string;
  requiresSubscriber?: boolean;
}

const BASELINE: Snapshot = {
  subscriberPresent: true,
  subscriberState: 'ACTIVE',
  imsi: '999990123456789',
  msisdn: '15551234567',
  apn: 'oss.iot.nidd',
  dataMode: 'NIDD',
  qosTier: 'STANDARD',
  allowedRegions: ['US', 'CA', 'IN'],
  roamingRoutes: ['S6a', 'S8', 'SGd'],
  inventoryState: 'ACTIVE'
};

const COMPARISONS: Comparison[] = [
  { key: 'subscriberPresent', label: 'Subscriber record', expectedSource: 'Activation order', observedSource: 'HSS/UDM snapshot' },
  { key: 'subscriberState', label: 'Subscriber state', expectedSource: 'Activation order', observedSource: 'HSS/UDM snapshot', requiresSubscriber: true },
  { key: 'imsi', label: 'IMSI/SUPI', expectedSource: 'Activation order', observedSource: 'HSS/UDM snapshot', requiresSubscriber: true },
  { key: 'msisdn', label: 'MSISDN', expectedSource: 'Activation order', observedSource: 'HSS/UDM snapshot', requiresSubscriber: true },
  { key: 'apn', label: 'APN', expectedSource: 'Activation order', observedSource: 'Connectivity policy snapshot' },
  { key: 'dataMode', label: 'Data mode', expectedSource: 'Activation order', observedSource: 'Connectivity policy snapshot' },
  { key: 'qosTier', label: 'QoS tier', expectedSource: 'Activation order', observedSource: 'QoS policy snapshot' },
  { key: 'allowedRegions', label: 'Allowed regions', expectedSource: 'Activation order', observedSource: 'Regional policy snapshot' },
  { key: 'roamingRoutes', label: 'Roaming routes', expectedSource: 'Roaming activation intent', observedSource: 'Partner routing snapshot' },
  { key: 'inventoryState', label: 'Service state', expectedSource: 'Completed activation intent', observedSource: 'TMF638 inventory snapshot' }
];

export const OSS_DRIFT_CASES: DriftCase[] = [
  {
    id: 'missing-subscriber',
    label: 'Subscriber missing',
    group: 'SUBSCRIBER',
    description: 'The order expects a subscriber record, but the HSS/UDM snapshot has none.',
    action: 'Investigate provisioning status and retry or escalate after confirming the subscriber is absent.',
    observed: { subscriberPresent: false },
    verification: {
      title: 'HOW TO VERIFY MISSING SUBSCRIBER',
      steps: [
        { source: '1. TMF641 Order Ledger', detail: 'Confirm the activation order was accepted and not cancelled or rejected.' },
        { source: '2. Activation Stub / Core Log', detail: 'Check for a timeout or transient error where the core never committed the record.' },
        { source: '3. Core (HSS/UDM)', detail: 'Query by IMSI and MSISDN to confirm no subscriber exists under a different key.' }
      ],
      rule: 'If order is valid and HSS/UDM has no record, safely replay/reprovision idempotently. If cancelled in BSS, mark inventory terminated.',
      probe: 'curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/am-data" -H "Authorization: Bearer $TOKEN"'
    }
  },
  {
    id: 'parked-subscriber',
    label: 'Subscriber still parked',
    group: 'SUBSCRIBER',
    description: 'The order expects ACTIVE, but the subscriber remains PARKED.',
    action: 'Verify the activation trigger and promote the subscriber only after validating the order.',
    observed: { subscriberState: 'PARKED' },
    verification: {
      title: 'HOW TO VERIFY SUBSCRIBER STATE',
      steps: [
        { source: '1. Partner BSS / Billing', detail: 'Confirm the subscription is active and billing-eligible (not suspended or pre-provisioned).' },
        { source: '2. TMF641 Order Ledger', detail: 'Verify the latest completed order requested subscriberState = ACTIVE.' },
        { source: '3. Core (HSS/UDM)', detail: 'Check whether the activate trigger was dropped or blocked by policy.' }
      ],
      rule: 'If BSS + order confirm ACTIVE, promote PARKED → ACTIVE in HSS/UDM. If suspended in BSS, update inventory to match.',
      probe: 'curl -sS "$UDM_URL/nudm-uecm/v1/imsi-<IMSI>/registrations/amf-3gpp-access"'
    }
  },
  {
    id: 'imsi-mismatch',
    label: 'IMSI/SUPI mismatch',
    group: 'SUBSCRIBER',
    description: 'The subscriber record is associated with a different IMSI than the order.',
    action: 'Validate the device-to-subscriber mapping and route conflicting identities for review.',
    observed: { imsi: '999990123456780' },
    verification: {
      title: 'HOW TO VERIFY THE CORRECT IMSI',
      steps: [
        { source: '1. Partner BSS / SM-DP+', detail: 'Highest authority — confirm which IMSI and MSISDN are bound to the subscriber ICCID / EID.' },
        { source: '2. TMF641 Order Ledger', detail: 'Check the latest completed order for any newer SIM swap or profile update.' },
        { source: '3. Core (HSS/UDM)', detail: 'Runtime auth state only — compare against BSS and order intent before editing.' }
      ],
      rule: 'If BSS + latest order agree, fix the disagreeing side. If HSS/UDM reflects a newer SIM swap, update TMF638 inventory. Otherwise escalate/quarantine.',
      probe: 'curl -sS "$SMDP_URL/gsma/rsp2/es2plus/profileStatus?iccid=<ICCID>" && curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/id-translation-result"'
    }
  },
  {
    id: 'msisdn-mismatch',
    label: 'MSISDN mismatch',
    group: 'SUBSCRIBER',
    description: 'The subscriber MSISDN differs from the MSISDN in the activation order.',
    action: 'Check the partner BSS subscriber binding before correcting the MSISDN.',
    observed: { msisdn: '15559999999' },
    verification: {
      title: 'HOW TO VERIFY THE SUBSCRIBER MSISDN',
      steps: [
        { source: '1. Partner BSS / Subscription Registry', detail: 'Confirm the active E.164 MSISDN assigned to the subscriber profile.' },
        { source: '2. TMF641 Order Ledger', detail: 'Check the MSISDN submitted on the activation order.' },
        { source: '3. Core (HSS/UDM)', detail: 'Verify the MSISDN stored in the subscriber am-data profile.' }
      ],
      rule: 'If BSS and the latest valid order agree on MSISDN, update HSS/UDM; otherwise escalate for number-portability review.',
      probe: 'curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/am-data" | jq ".gpsIs, .msisdn"'
    }
  },
  {
    id: 'apn-mismatch',
    label: 'APN binding mismatch',
    group: 'CONNECTIVITY',
    description: 'The connectivity policy has an APN different from the ordered APN.',
    action: 'Validate the service specification and correct the APN binding.',
    observed: { apn: 'oss.iot.ip' },
    verification: {
      title: 'HOW TO VERIFY THE CORRECT APN',
      steps: [
        { source: '1. Service Catalog (Spec)', detail: 'Check the allowed APN/DNN bindings defined for the ordered product specification.' },
        { source: '2. TMF641 Order Ledger', detail: 'Verify the exact apnName characteristic requested by the partner.' },
        { source: '3. Connectivity Policy (PCF/SMF)', detail: 'Compare the active APN binding configured in the core network.' }
      ],
      rule: 'If catalog + order agree on apnName, update the core APN binding. If the order requested an invalid APN, reject for correction.',
      probe: 'curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/sm-data?dnn=<APN>"'
    }
  },
  {
    id: 'mode-mismatch',
    label: 'Data mode mismatch',
    group: 'CONNECTIVITY',
    description: 'The order requests NIDD but the provisioned policy is IP.',
    action: 'Review the requested connectivity mode and update the policy after validation.',
    observed: { dataMode: 'IP' },
    verification: {
      title: 'HOW TO VERIFY DATA MODE (NIDD VS IP)',
      steps: [
        { source: '1. Device & Product Spec', detail: 'Confirm whether the device firmware and product tier support NIDD or IP.' },
        { source: '2. TMF641 Order Ledger', detail: 'Check the dataMode characteristic on the latest completed order.' },
        { source: '3. Connectivity Policy', detail: 'Inspect the provisioned PDN/PDU session type in the core.' }
      ],
      rule: 'Align core policy to the ordered dataMode only when compatible with the device spec and APN (NIDD vs IP APNs are usually distinct).',
      probe: 'curl -sS "$SMF_URL/nsmf-pdusession/v1/sm-contexts?supi=imsi-<IMSI>" # check pduSessionType: UNSTRUCTURED (NIDD) vs IPV4'
    }
  },
  {
    id: 'qos-mismatch',
    label: 'QoS tier mismatch',
    group: 'POLICY',
    description: 'The QoS policy does not match the tier requested by the order.',
    action: 'Compare the entitlement with the provisioned QoS policy and correct the policy.',
    observed: { qosTier: 'PRIORITY' },
    verification: {
      title: 'HOW TO VERIFY QOS TIER',
      steps: [
        { source: '1. Partner Entitlement / SLA', detail: 'Confirm which QoS tier (e.g. STANDARD vs PRIORITY) the partner is billed/entitled for.' },
        { source: '2. TMF641 Order Ledger', detail: 'Check the qosTier requested in the latest order or upgrade.' },
        { source: '3. QoS Policy (PCF / 5QI)', detail: 'Inspect the active priority/ARP/rate-limit profile in the core.' }
      ],
      rule: 'Prevent unauthorized over-provisioning: align PCF to the billed entitlement and latest valid order, not an unapproved core value.',
      probe: 'curl -sS "$PCF_URL/npcf-smpolicycontrol/v1/sm-policies/<POLICY_ID>" # inspect 5qi / arp / sessionAmbr'
    }
  },
  {
    id: 'region-mismatch',
    label: 'Regional policy mismatch',
    group: 'POLICY',
    description: 'The provisioned regional permissions omit a region in the order.',
    action: 'Confirm partner permissions and reconcile the allowed-region policy.',
    observed: { allowedRegions: ['US', 'CA'] },
    verification: {
      title: 'HOW TO VERIFY ALLOWED REGIONS',
      steps: [
        { source: '1. Regulatory & Partner Contract', detail: 'Confirm spectrum/service coverage approval for every requested country code.' },
        { source: '2. TMF641 Order Ledger', detail: 'Compare the requested allowedRegions list against the partner contract.' },
        { source: '3. Regional Policy (AMF/MME)', detail: 'Check which region/PLMN restrictions are enforced in the core.' }
      ],
      rule: 'Add missing regions only if approved in the partner contract and regulatory zone; otherwise update the order/inventory.',
      probe: 'curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/am-data" | jq ".serviceAreaRestriction, .forbiddenAreas"'
    }
  },
  {
    id: 'roaming-route-missing',
    label: 'Roaming route missing',
    group: 'PARTNER ROUTING',
    description: 'A required roaming route is absent from the partner routing policy.',
    action: 'Validate the partner agreement and restore the missing route or escalate to the MNO.',
    observed: { roamingRoutes: ['S6a', 'S8'] },
    verification: {
      title: 'HOW TO VERIFY ROAMING ROUTES',
      steps: [
        { source: '1. MNO Agreement / IR.21', detail: 'Confirm the contracted 4G/NB-IoT NTN (S6a, S8, SGd, S6c, T6a, T6b) and 5G NR-NTN (N8/N12/N13, N9, N20/N21, N29/N33) interfaces.' },
        { source: '2. TMF641 Order Ledger', detail: 'Verify imsiType = MNO_ROAMING and the required roamingRoutes list.' },
        { source: '3. Partner Routing (DRA/SEPP)', detail: 'Check active signaling routes and peer health for the missing interface.' }
      ],
      rule: 'Restore missing contracted routes in DRA/SEPP (or escalate to MNO peer ops) before marking the roaming service healthy.',
      probe: 'curl -sS "$DRA_URL/admin/v1/peers?realm=<MNO_REALM>&app=S6a,S8,SGd,S6c,T6a,T6b" && curl -sS "$SEPP_URL/admin/v1/peers?plmn=<HPLMN>&svc=N8,N12,N13,N9,N20,N21,N29,N33"'
    }
  },
  {
    id: 'inventory-state-mismatch',
    label: 'Inventory state mismatch',
    group: 'INVENTORY',
    description: 'The completed activation expects an active service, but inventory remains pending.',
    action: 'Confirm provisioning evidence before correcting the TMF638 inventory state.',
    observed: { inventoryState: 'PENDING' },
    verification: {
      title: 'HOW TO VERIFY INVENTORY STATE',
      steps: [
        { source: '1. Core / activation_stub Record', detail: 'Confirm the activation operation is completed with matching IMSI/MSISDN.' },
        { source: '2. TMF641 Order Ledger', detail: 'Check whether the order timed out after core commit or failed the inventory write.' },
        { source: '3. TMF638 Service Inventory', detail: 'Compare service state against actual core record before promoting.' }
      ],
      rule: 'If core record is verified complete, reconcile TMF638 inventory PENDING → ACTIVE (no need to reprovision the core).',
      probe: 'curl -sS "$OSS_URL/tmf-api/serviceInventory/v4/service?deviceId=<IMSI>" && curl -sS "$STUB_URL/operations/<OPERATION_ID>"'
    }
  }
];

function display(value: Snapshot[keyof Snapshot]): string {
  if (typeof value === 'boolean') return value ? 'Present' : 'Missing';
  return Array.isArray(value) ? [...value].sort().join(', ') : value;
}

export function compareSnapshots(expected: Snapshot, observed: Snapshot): SnapshotFinding[] {
  return COMPARISONS.flatMap(({ key, label, expectedSource, observedSource, requiresSubscriber }) => {
    if (requiresSubscriber && (!expected.subscriberPresent || !observed.subscriberPresent)) return [];
    const expectedValue = expected[key];
    const observedValue = observed[key];
    let equal: boolean;
    if (Array.isArray(expectedValue) && Array.isArray(observedValue)) {
      const sortedExpected = [...expectedValue].sort();
      const sortedObserved = [...observedValue].sort();
      equal = sortedExpected.length === sortedObserved.length &&
        sortedExpected.every((value, index) => value === sortedObserved[index]);
    } else {
      equal = expectedValue === observedValue;
    }
    return equal ? [] : [{
      field: label, expectedSource, observedSource, expected: display(expectedValue), observed: display(observedValue)
    }];
  });
}

export function runOssDriftCase(driftCase: DriftCase, expected: Snapshot = BASELINE): SnapshotFinding[] {
  const observed = { ...expected, ...driftCase.observed };
  if (driftCase.id === 'imsi-mismatch' && observed.imsi === expected.imsi) {
    observed.imsi = expected.imsi.slice(0, -1) + (expected.imsi.endsWith('0') ? '1' : '0');
  }
  return compareSnapshots(expected, observed);
}
