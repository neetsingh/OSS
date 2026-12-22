export interface StepOpsCommand {
  label: string;
  source: string;
  command: string;
}

export interface Snapshot {
  time: string;
  title: string;
  phase: string;
  description: string;
  action: string;
  success: number;
  latency: number;
  affected: number;
  alarm: string;
  alarmDetail: string;
  severity: 'normal' | 'warning' | 'critical' | 'resolved';
  focus: number;
  evidence: string[];
  ops?: StepOpsCommand;
}

export interface ScenarioOpsGuide {
  detectionSource: string;
  detectCommand: string;
  fixCommand: string;
  verifyCommand: string;
}

export interface Scenario {
  id: string;
  label: string;
  name: string;
  subtitle: string;
  kpiPillar: string;
  metric: string;
  target: string;
  baseline: string;
  location: string;
  layers: string[];
  context: string;
  actionsTaken: string[];
  ops?: ScenarioOpsGuide;
  snapshots: Snapshot[];
}

export const scenarios: Scenario[] = [
  {
    id: 'a', label: '01 / INCIDENT A', name: 'Active, but not attached',
    subtitle: 'Accessibility failure: a successful provisioning response is not proof of NAS attach.',
    kpiPillar: 'Accessibility (NAS Attach & PDU Setup)',
    metric: 'Accessibility · Batch attach %', target: 'Illustrative target ≥ 99%', baseline: '1,000 activated devices',
    location: 'Partner A · mixed regions', layers: ['OSS', 'Subscriber core', 'SIM / policy', 'Partner', 'Device'],
    context: 'Confirmed RCA: 80 subscriber records stayed pending HSS/UDM synchronization after the activation API returned 200 OK. OSS, SIM/eSIM, subscriber MSISDN/IMSI binding, and policy/NIDD were systematically ruled out before batch-scoped remediation.',
    actionsTaken: [
      'OSS recorded the healthy 1,000-device batch (100% attached) as the comparison baseline before starting the new batch.',
      'On-call accepted the partner escalation, flagged the 80 unreachable devices (92% attach), and noted zero automated alarms fired.',
      'OSS team checked TMF641 orders, outbox, and DLQ — all 1,000 succeeded, ruling out dropped orders and exposing the missing attach-verify alert.',
      'SIM ops checked SM-DP+ / SMPS profiles for the 80 devices — all are active, NTN-enabled, and match ICCID/EID, ruling out SIM issues.',
      'Device team checked subscriber IMSI/MSISDN binding in UDM, GNSS lock, SIB31/32, and modem AT+CEER logs — RF and bindings passed, but core returned EMM Cause 7 across regions.',
      'Policy team compared UDM sm-data, APN (oss.iot.nidd), NIDD/SCEF, and S8 roaming — all match the spec, ruling out policy mismatch.',
      'Core team queried UDM Nudm_SDM and AMF — confirmed all 80 IMSIs are missing am-data (unsynced in HSS/UDM), locking the root cause.',
      'Core team re-synced only the 80 failed records (leaving 920 untouched), ran reconciliation, confirmed 1,000/1,000 attach, and added a batch-attach SLI alert.'
    ],
    snapshots: [
      {
        time: 'T − 24h', phase: 'BASELINE', title: 'Reference batch healthy',
        description: 'Previous 1,000-device batch completed activation and attached cleanly across regions.',
        action: 'Record order, activation operation, and batch correlation IDs as reference.',
        success: 100, latency: 340, affected: 0, alarm: 'No alarm',
        alarmDetail: 'Reference batch attached at 100% (1,000 / 1,000).',
        severity: 'normal', focus: 0,
        evidence: [
          'Reference batch: 1,000 / 1,000 attached',
          'New batch: activation submitted and ACKed',
          'Portal status: ACTIVE'
        ],
        ops: {
          label: 'BASELINE CHECK',
          source: 'OSS TMF638 Inventory · Batch correlation',
          command: 'curl -sS "$OSS_URL/tmf-api/serviceInventory/v4/service?state=ACTIVE"'
        }
      },
      {
        time: 'T + 00m', phase: 'DETECT', title: 'Partner reports 8% offline',
        description: '80 of 1,000 devices activated yesterday show ACTIVE in the portal but cannot attach. No alarms fired.',
        action: 'Inspect Grafana activation vs post-attach panel, Loki (oss.provisioning_gw vs AMF), Tempo traces, and Ephemeris DB.',
        success: 92.0, latency: 355, affected: 80, alarm: 'Partner-reported incident',
        alarmDetail: 'Provisioning GW logs 200 OK while AMF logs ATTACH_FAILED / IMSI_MISSING; Tempo span ends at Provisioning GW.',
        severity: 'critical', focus: 3,
        evidence: [
          'Grafana Ops Console: 100% OSS ACTIVE diverges from 92% live NAS attach',
          'Loki / Tempo: Provisioning GW 200 OK with no downstream UDM/HSS/UPF child span; AMF logs ATTACH_FAILED / IMSI_MISSING',
          'Alarms fired: 0 (no post-activation attach SLI; Ephemeris DB confirms no planned coverage gap)'
        ],
        ops: {
          label: 'DETECT',
          source: 'PromQL (nas_attach_success_total vs activation_completed_total) · UDM Nudm_UECM',
          command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=1 - (sum(rate(nas_attach_success_total[15m])) / sum(rate(nas_attach_attempts_total[15m])))\' && curl -sS "$UDM_URL/nudm-uecm/v1/imsi-<IMSI>/registrations/amf-3gpp-access"'
        }
      },
      {
        time: 'T + 15m', phase: 'OSS', title: 'Rule out OSS order drop',
        description: 'Audit TMF641 completed orders, transactional outbox, Kafka DLQ, and reconciliation runs.',
        action: 'Verify every order reached the Provisioning GW / core and check for skipped reconciliation.',
        success: 91.8, latency: 362, affected: 82, alarm: 'OSS ruled out',
        alarmDetail: 'All 1,000 orders accepted; failure occurred downstream of API 200 OK.',
        severity: 'warning', focus: 0,
        evidence: [
          'Consider OSS if: time() - reconciliation_last_success_timestamp_seconds > 3600 or 0 activation_operation rows',
          'Rule out OSS: Recon ran <1h ago (0 drift), TMF641 1,000/1,000 completed, DLQ = 0, all orders have operation_id',
          'Gap found: no scheduled attach-verify SLI or drift alert'
        ],
        ops: {
          label: 'CHECK OSS',
          source: 'OSS TMF641 Order Ledger · Reconciliation PromQL',
          command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=time() - reconciliation_last_success_timestamp_seconds > 3600\' && curl -sS "$OSS_URL/reconciliation/history?only_fixed=false"'
        }
      },
      {
        time: 'T + 30m', phase: 'SIM/eSIM', title: 'Rule out SIM/eSIM profile',
        description: 'Check SM-DP+ / SMPS lifecycle state, NTN-enablement flag, and IMSI/Ki/OPc delivery timestamps.',
        action: 'Verify the 80 failures do not cluster on one eSIM vendor, batch, or parked profile.',
        success: 91.5, latency: 370, affected: 85, alarm: 'SIM/eSIM ruled out',
        alarmDetail: 'All 80 profiles are active, NTN-enabled, and match partner ICCID/EID.',
        severity: 'warning', focus: 2,
        evidence: [
          'SM-DP+ profileStatus: Enabled (NTN flag = true)',
          'IMSI / Ki / OPc sync timestamp matches order batch',
          'No clustering by SIM vendor or profile batch'
        ],
        ops: {
          label: 'CHECK SM-DP+',
          source: 'GSMA SM-DP+ ES2+ · SIM Management (SMPS)',
          command: 'curl -sS "$SMDP_URL/gsma/rsp2/es2plus/profileStatus?iccid=<ICCID>"'
        }
      },
      {
        time: 'T + 45m', phase: 'DEVICE', title: 'Check MSISDN, GNSS & NAS cause',
        description: 'Validate subscriber IMSI/MSISDN binding in UDM, confirm GNSS fix and SIB31/32 decode, and inspect modem reject codes.',
        action: 'Rule out indoor/sky-view radio errors and capture exact EMM/ESM NAS cause.',
        success: 91.2, latency: 378, affected: 88, alarm: 'EMM Cause 7 observed',
        alarmDetail: 'Handsets pass GNSS/RF checks and MSISDN/IMSI bindings match, but core returns EPS services not allowed.',
        severity: 'critical', focus: 4,
        evidence: [
          'UDM: IMSI + MSISDN binding matches partner activation order',
          'Modem logs: valid GNSS lock + SIB31/SIB32 decoded',
          'NAS reject: EMM Cause 7 (EPS services not allowed) across regions'
        ],
        ops: {
          label: 'CHECK SUBSCRIBER & NAS',
          source: 'UDM (Nudm_SDM) · Device modem AT logs',
          command: 'curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/am-data" | jq ".gpsIs, .msisdn" # modem: AT+CEER'
        }
      },
      {
        time: 'T + 60m', phase: 'POLICY', title: 'Rule out APN / NIDD / S8',
        description: 'Compare ordered apnName/dataMode against UDM sm-data, SCEF NIDD bindings, and S8 roaming agreement.',
        action: 'Rule out ESM Cause 27/33 (wrong APN/PDN type) and roaming bearer blocks.',
        success: 91.6, latency: 368, affected: 84, alarm: 'Policy ruled out',
        alarmDetail: 'Expected NIDD APN (oss.iot.nidd) and S8 roaming profile are correctly defined.',
        severity: 'warning', focus: 2,
        evidence: [
          'No ESM Cause 27 / 33 (APN mismatch) observed',
          'Catalog & order both specify dataMode=NIDD, APN=oss.iot.nidd',
          'S8 roaming & SCEF bindings healthy for other 920 devices'
        ],
        ops: {
          label: 'CHECK POLICY',
          source: 'UDM sm-data · SMF / SCEF (NIDD)',
          command: 'curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/sm-data?dnn=oss.iot.nidd"'
        }
      },
      {
        time: 'T + 75m', phase: 'RCA', title: 'Confirm HSS/UDM sync gap',
        description: 'Direct query confirms the 80 subscriber records are missing/unsynced in HSS/UDM (S6a / Nudm_SDM).',
        action: 'Lock RCA to the 80 affected IMSIs; prepare targeted idempotent resync.',
        success: 92.0, latency: 360, affected: 80, alarm: 'RCA confirmed: HSS/UDM',
        alarmDetail: '80 records missing am-data despite portal ACTIVE state — causes EMM Cause 7.',
        severity: 'critical', focus: 1,
        evidence: [
          'Consider HSS/UDM if: max by(region)(udm_hss_sync_pending_records) > 0 & AMF logs EMM Cause 7',
          'UDM Nudm_SDM am-data: 404 / unsynced for all 80 IMSIs (AMF UE context absent)',
          'Root cause: async core commit not verified before marking ACTIVE (rule out only when pending == 0)'
        ],
        ops: {
          label: 'CONFIRM RCA',
          source: 'AMF (TS 29.518 Namf_MT) · UDM (TS 29.503 Nudm_SDM)',
          command: 'curl -sS "$AMF_URL/namf-mt/v1/ue-contexts/imsi-<IMSI>" && curl -sS "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/am-data"'
        }
      },
      {
        time: 'T + 2h', phase: 'REMEDIATE', title: 'Resync, verify & prevent',
        description: 'Idempotently re-sync only the 80 records to UDM/HSS, run OSS reconciliation, and verify attach recovery.',
        action: 'Close after 1,000/1,000 attach verified; deploy post-activation attach SLI + batch alert.',
        success: 100, latency: 345, affected: 0, alarm: 'Resolved & verified',
        alarmDetail: '1,000 / 1,000 devices attached; attach-verify SLI alert enabled to prevent recurrence.',
        severity: 'resolved', focus: 1,
        evidence: [
          'Re-synced: 80 affected records (idempotent PUT; 920 untouched) — udm_hss_sync_pending_records == 0',
          'Resolution Gate: 100 canary activations VERIFIED, batch nas_attach_success_rate >= 98% (15m), recon drift = 0%',
          'Prevention: Two-stage state (CONFIGURED -> VERIFIED), 30s attach check worker & strict provisioning contract (MTTD < 5m)'
        ],
        ops: {
          label: 'FIX & VERIFY',
          source: 'UDM Nudm_SDM · OSS Reconciliation · Nudm_UECM',
          command: 'curl -sS -X PUT "$UDM_URL/nudm-sdm/v2/imsi-<IMSI>/am-data" -H "Content-Type: application/json" -d \'{"nssai":{"defaultSingleNssais":[{"sst":1}]}}\' && curl -sS -X POST "$OSS_URL/reconciliation/run?mode=AUTO_FIX" && curl -sS "$UDM_URL/nudm-uecm/v1/imsi-<IMSI>/registrations/amf-3gpp-access"'
        }
      }
    ]
  },
  {
    id: 'b', label: '02 / INCIDENT B', name: 'The slow burn',
    subtitle: 'Accessibility & Retainability decline hides beneath a static threshold and healthy CPU.',
    kpiPillar: 'Accessibility & Retainability (PDU Setup & Drops)',
    metric: 'Accessibility & Retainability %', target: '30-day SLO ≥ 99.0%', baseline: 'Same beam & pass baseline 99.2%',
    location: 'APAC · BEAM-5 · Partner A', layers: ['Satellite / beam', 'Feeder link', 'Gateway', 'vRAN', 'Core', 'Partner'],
    context: 'Illustrative diagnosis: congestion in BEAM-5 during a scheduled pass. Compare beam, feeder link, gateway, vRAN, core and partner evidence; missing SINR or topology data must be marked unknown, not healthy.',
    actionsTaken: [
      'Assurance saved BEAM-5’s healthy pass (99.2% success, 350 ms latency) as the same-beam, same-pass baseline.',
      'Compared the new pass to that baseline — spotted 98.6% success and 400 ms latency while the static 95% threshold stayed silent.',
      'Multi-window burn-rate alerting fired (3.5% error rate = 3.5× burn on the 1% SLO budget; companion 14.4× fast-burn rule watches 5m/1h spikes) at 96.5% success and 490 ms latency.',
      'Correlated all 6 layers — beam queue grew 2.5× while feeder link, gateway, vRAN, core, and partner stayed normal; flagged missing SINR to satellite ops.',
      'RAN ops steered 35% of eligible IoT traffic from BEAM-5 to BEAM-6 and verified the next pass recovered to 99.2% / 350 ms.'
    ],
    ops: {
      detectionSource: 'SMF/UPF PM counters (TS 28.552 Nsmf_PDUSession) · vRAN/gNB beam queue · Satellite ephemeris pass schedule',
      detectCommand: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=1 - (sum(rate(smf_pdu_session_estab_success_total{beam="BEAM-5"}[1h])) / sum(rate(smf_pdu_session_estab_attempt_total{beam="BEAM-5"}[1h])))\'',
      fixCommand: 'curl -sS -X POST "$RAN_RIC_URL/v1/beams/BEAM-5/traffic-steering" -H "Content-Type: application/json" -d \'{"targetBeam":"BEAM-6","eligibleSlice":"sst-1-iot","maxRatio":0.35}\'',
      verifyCommand: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=histogram_quantile(0.50, sum by (le) (rate(upf_ul_latency_seconds_bucket{beam="BEAM-5"}[15m])))\''
    },
    snapshots: [
      { time: 'DAY 0', phase: 'BASELINE', title: 'A healthy pass window', description: 'BEAM-5 delivers 99.2% session success and 350 ms median uplink latency.', action: 'Establish a per-beam, same-pass historical baseline.', success: 99.2, latency: 350, affected: 80, alarm: 'No alarm', alarmDetail: 'PDU success is above the 99% SLO.', severity: 'normal', focus: 0, evidence: ['10,000 session attempts per observation (illustrative)', 'Pass-aware success baseline: 99.2%', 'Gateway, vRAN, core and interconnect: nominal'], ops: { label: 'BASELINE CHECK', source: 'SMF TS 28.552 PM counters · Prometheus', command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=sum(rate(smf_pdu_session_estab_success_total{beam="BEAM-5"}[1h])) / sum(rate(smf_pdu_session_estab_attempt_total{beam="BEAM-5"}[1h]))\'' } },
      { time: 'DAY 4', phase: 'DEGRADE', title: 'A gradual decline begins', description: 'Success drops to 98.6%; latency rises. The 95% static threshold still passes.', action: 'Compare the same beam and pass window, not the global average.', success: 98.6, latency: 400, affected: 140, alarm: 'Static threshold: silent', alarmDetail: '98.6% is above 95%, but below the 99% SLO.', severity: 'warning', focus: 0, evidence: ['140 failed / 10,000 attempts in this observation', 'Global aggregation masks a regional change', 'Latency and session failures move together'], ops: { label: 'DETECT TREND', source: 'UPF uplink latency histogram · Prometheus', command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=histogram_quantile(0.50, sum by (le) (rate(upf_ul_latency_seconds_bucket{beam="BEAM-5"}[6h])))\'' } },
      { time: 'DAY 10', phase: 'DETECT', title: 'Burn rate exposes the decline', description: 'Session success reaches 96.5% and median latency reaches 490 ms: 40% above baseline.', action: 'Inspect Grafana 30d beam trend, time-of-day heatmap, and Mimir 6h slow-burn rule (excluding ephemeris gaps).', success: 96.5, latency: 490, affected: 350, alarm: 'Slow-burn alert', alarmDetail: '6h slow-burn rule fires at 1.5x–3.5x budget drain before 30d SLO breaks (excludes ephemeris_planned_gap_active == 1).', severity: 'critical', focus: 0, evidence: ['350 failed / 10,000 attempts in this observation (MTTD cut from 10d to <6h)', 'Static 95% threshold & 24h avg masked 650 ms pass-window spikes', 'Multi-window rules: 5m (10×), 1h (5×), 6h (≥1×) + ephemeris baseline z-score < -2.5σ'], ops: { label: 'DETECT BURN', source: 'Grafana Mimir 6h Slow-Burn PromQL (IoT Data 99.0% SLO)', command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=((1 - (increase(pdu_session_success_total{service_type="IOT_DATA"}[6h]) / increase(pdu_session_attempts_total{service_type="IOT_DATA"}[6h]))) / 0.01 >= 1) and on(region)(ephemeris_planned_gap_active == 0)\'' } },
      { time: 'DAY 10 + 30m', phase: 'LOCALIZE', title: 'Correlate all six layers', description: 'Tempo trace waterfall & 5-layer NTN PromQL isolate BEAM-5 congestion while GW, vRAN, Core, Policy, and NNI are nominal.', action: 'Apply Consider/Rule-out PromQL across all 5 NTN layers and confirm beam congestion with satellite ops.', success: 95.8, latency: 515, affected: 420, alarm: 'Beam anomaly correlated', alarmDetail: 'Consider Satellite/Beam RF (SINR <8 dB, queue drops >50); rule out GW (<0.1% loss), Core (UPF q <200), PCF (<100 ms), NNI (<150 ms).', severity: 'critical', focus: 0, evidence: ['Consider Beam RF: sat_beam_sinr_db < 8 or queue_drops > 50 (2.5× baseline, z-score <-2.5σ)', 'Rule out GW/Core/PCF/NNI: TWAMP loss <0.1%, UPF queue p95 <200, PCF p99 <100 ms, NNI RTT <150 ms', 'SINR telemetry: unavailable; satellite ops confirmation required before steering'], ops: { label: 'LOCALIZE', source: 'Grafana Tempo Waterfall · 5-Layer NTN PromQL', command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=avg by(beam_id)(sat_beam_sinr_db) < 8 or increase(sat_beam_queue_drops_total[1h]) > 50\'' } },
      { time: 'DAY 10 + 2h', phase: 'RECOVER', title: 'Relieve congestion and verify', description: 'Operations shifts eligible traffic to BEAM-6; the next pass windows return to baseline.', action: 'Verify Resolution Gate: 6h burn <1.0×, p99 uplink latency <500 ms over next 2 passes, IoT PDU success ≥99.0%.', success: 99.3, latency: 345, affected: 70, alarm: 'Recovered on next pass', alarmDetail: 'Resolution Gate passed: 6h burn <1.0×, p99 <500 ms for 2 passes, PDU success ≥99.0% with 0 rollbacks.', severity: 'resolved', focus: 0, evidence: ['PDU session success: 99.2% (≥99.0% gate) · Median latency: 350 ms (p99 <500 ms)', '6h burn rate <1.0× · >60% of 30d error budget preserved', 'Partner update: impact, mitigation and next review shared'], ops: { label: 'FIX & VERIFY', source: 'Closed-Loop Beam Steering · UPF Latency', command: 'curl -sS -X POST "$RAN_RIC_URL/v1/beams/BEAM-5/traffic-steering" -H "Content-Type: application/json" -d \'{"targetBeam":"BEAM-6","eligibleSlice":"sst-1-iot","maxRatio":0.35}\'' } }
    ]
  },
  {
    id: 'loop', label: '03 / CLOSED LOOP', name: 'Guarded beam failover',
    subtitle: 'Mobility & Retainability: detect, diagnose, steer beam within blast cap, and verify.',
    kpiPillar: 'Mobility & Retainability (Beam Steering & Retention)',
    metric: 'Mobility & Retainability %', target: '30-day SLO ≥ 99.0%', baseline: '250 devices in eligible batch',
    location: 'APAC · BEAM-5 · Partner A', layers: ['Beam-5', 'Gateway', 'vRAN', 'Core', 'Partner'],
    context: 'Illustrative failover only: 250 devices are within a 500-device cap, one action per beam per hour, and a healthy backup is required. Larger impact or low confidence requires human approval.',
    actionsTaken: [
      'Alerting detected the BEAM-5 timeout spike (96.5% success, 3.5× burn) and scoped impact to 250 Partner A devices.',
      'Automation verified all safety guardrails before acting: 250 ≤ 500 device cap, confidence 0.85 ≥ 0.60, healthy backup BEAM-6, and 1-action/hour limit.',
      'Gateway failover shifted the 250 devices to BEAM-6 and saved the previous route (rollback token rb-beam5-001) plus an audit log.',
      'Post-change monitoring confirmed recovery (99.2% success, 350 ms latency) on the next pass, closed the loop, and notified Partner A.'
    ],
    ops: {
      detectionSource: 'SMF PDU timeout counters (TS 28.552) · Gateway beam-health API · OSS closed-loop guardrail policy',
      detectCommand: 'curl -sS "$GATEWAY_URL/v1/beams/BEAM-5/health" && curl -sS "$GATEWAY_URL/v1/beams/BEAM-6/capacity"',
      fixCommand: 'curl -sS -X POST "$GATEWAY_URL/v1/failover" -H "Content-Type: application/json" -d \'{"sourceBeam":"BEAM-5","targetBeam":"BEAM-6","maxDevices":250,"rollbackToken":"rb-beam5-001"}\'',
      verifyCommand: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=sum(rate(smf_pdu_session_estab_success_total{beam="BEAM-6"}[5m])) / sum(rate(smf_pdu_session_estab_attempt_total{beam="BEAM-6"}[5m]))\''
    },
    snapshots: [
      { time: 'T + 00m', phase: 'DETECT', title: 'Timeouts rise during a pass', description: 'PDU success drops to 96.5% for the affected beam.', action: 'Open a beam-scoped incident and correlate the sustained error rate.', success: 96.5, latency: 490, affected: 250, alarm: 'Beam timeout spike', alarmDetail: 'Illustrative 3.5% errors against a 1% SLO budget = 3.5× burn.', severity: 'critical', focus: 0, evidence: ['Affected batch: 250 devices', 'Scope: BEAM-5, APAC, Partner A', 'Pass schedule: active; impact is not an expected coverage gap'], ops: { label: 'DETECT', source: 'SMF PDU timeout counters (TS 28.552)', command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=1 - (sum(rate(smf_pdu_session_estab_success_total{beam="BEAM-5"}[5m])) / sum(rate(smf_pdu_session_estab_attempt_total{beam="BEAM-5"}[5m])))\'' } },
      { time: 'T + 05m', phase: 'DIAGNOSE', title: 'Check dependencies and guardrails', description: 'The simulation identifies an unhealthy beam path and a healthy eligible backup.', action: 'Check capacity, topology freshness, action rate and blast-radius cap before proceeding.', success: 95.9, latency: 510, affected: 275, alarm: 'Remediation eligible', alarmDetail: '250 ≤ 500 devices; backup healthy; no action in the past hour.', severity: 'warning', focus: 1, evidence: ['Confidence 0.85 (min 0.60, weighted NTN sum): SMF + UPF + gNB beam queue agree (+0.25) + Gateway/vRAN/5GC/interconnect healthy (+0.20) + ephemeris & SINR telemetry fresh (+0.15) + 250 UE batch sustained 1h/6h (+0.12) + active satellite pass (+0.08) + prior BEAM-6 failover success (+0.05)', 'Blast-radius cap: 250 ≤ 500 UEs (safe to automate)', 'Rate limit: 1 action per beam per hour · backup BEAM-6 capacity verified'], ops: { label: 'PRECHECK', source: 'Gateway beam-health & capacity API', command: 'curl -sS "$GATEWAY_URL/v1/beams/BEAM-5/health" && curl -sS "$GATEWAY_URL/v1/beams/BEAM-6/capacity"' } },
      { time: 'T + 06m', phase: 'REMEDIATE', title: 'Simulate a bounded failover', description: 'The eligible batch is moved to the backup path in the simulation.', action: 'Record the decision, previous route and operator-visible audit event.', success: 98.2, latency: 410, affected: 90, alarm: 'Verification pending', alarmDetail: 'A successful command is not yet a recovered service.', severity: 'warning', focus: 1, evidence: ['Action: simulated backup-path failover', 'Rollback point: previous route recorded', 'Audit: actor, scope, decision, time and correlation ID'], ops: { label: 'FIX / FAILOVER', source: 'Gateway failover controller', command: 'curl -sS -X POST "$GATEWAY_URL/v1/failover" -H "Content-Type: application/json" -d \'{"sourceBeam":"BEAM-5","targetBeam":"BEAM-6","maxDevices":250,"rollbackToken":"rb-beam5-001"}\'' } },
      { time: 'T + 10m', phase: 'VERIFY (4m)', title: 'Recovery confirmed', description: '4-minute post-change verification confirms BEAM-6 SLI meets >=99.0% target.', action: 'Close the loop, notify Partner A, and save the immutable audit log.', success: 99.4, latency: 345, affected: 0, alarm: 'Resolved after 4m verify', alarmDetail: 'BEAM-6 SLI 99.2% (>=99.0%) and 350 ms restored.', severity: 'resolved', focus: 4, evidence: ['4m Verify: BEAM-6 PDU success 99.2% (>=99.0%); median latency 350 ms', 'Partner update: mitigation and verified recovery sent', 'Audit Log: Actor · BEAM-5->BEAM-6 · 250 UEs · Score 0.85 · Token rb-beam5-001'], ops: { label: 'VERIFY', source: 'SMF PDU success ratio on BEAM-6', command: 'curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=sum(rate(smf_pdu_session_estab_success_total{beam="BEAM-6"}[5m])) / sum(rate(smf_pdu_session_estab_attempt_total{beam="BEAM-6"}[5m]))\'' } }
    ]
  },
  {
    id: 'rollback', label: '04 / ROLLBACK', name: 'When recovery fails',
    subtitle: 'Mobility & Retainability: safe rollback when beam steering does not restore retention.',
    kpiPillar: 'Mobility & Retainability (Failover Rollback)',
    metric: 'Mobility & Retainability %', target: '30-day SLO ≥ 99.0%', baseline: '250 devices in eligible batch',
    location: 'APAC · BEAM-5 · Partner A', layers: ['Beam-5', 'Gateway', 'vRAN', 'Core', 'Partner'],
    context: 'This alternate outcome demonstrates verification failure and rollback, not a separate real incident. The incident remains open for human investigation.',
    actionsTaken: [
      'Alerting detected the BEAM-5 timeout spike (96.5% success) and scoped the 250-device batch.',
      'Prechecks passed, so the gateway shifted traffic to BEAM-6 while saving the prior route and starting a verification window.',
      'Verification failed (success slipped to 96.4%, latency rose to 500 ms) — automation rolled back to BEAM-5, froze auto-retries for 1 hour, and paged on-call.',
      'Kept the incident OPEN (no false “resolved”), handed full audit evidence to satellite/network teams, and continued partner updates.'
    ],
    ops: {
      detectionSource: 'SMF post-change verification SLI · Gateway failover controller · Alertmanager / on-call escalation',
      detectCommand: 'curl -sS "$GATEWAY_URL/v1/failover/rb-beam5-001/status" && curl -sS "$PROM_URL/api/v1/query" --data-urlencode \'query=sum(rate(smf_pdu_session_estab_success_total{beam="BEAM-6"}[5m])) / sum(rate(smf_pdu_session_estab_attempt_total{beam="BEAM-6"}[5m]))\'',
      fixCommand: 'curl -sS -X POST "$GATEWAY_URL/v1/failover/rb-beam5-001/rollback" -H "Content-Type: application/json" -d \'{"reason":"post_change_sli_degraded","freezeAutoRetrySeconds":3600}\'',
      verifyCommand: 'curl -sS "$GATEWAY_URL/v1/beams/BEAM-5/status" # confirm prior route restored & incident stays open'
    },
    snapshots: [
      { time: 'T + 00m', phase: 'DETECT', title: 'Beam timeout alert fires', description: 'The same beam-scoped batch experiences degraded session success.', action: 'Start a scoped diagnostic and check backup capacity.', success: 96.8, latency: 480, affected: 230, alarm: 'Beam timeout spike', alarmDetail: '250 devices in the eligible batch.', severity: 'critical', focus: 0, evidence: ['BEAM-5 success: 96.5%', 'Batch: 250 devices; cap: 500', 'Human escalation remains available at every step'], ops: { label: 'DETECT', source: 'SMF PDU timeout counters (TS 28.552)', command: 'curl -sS "$GATEWAY_URL/v1/beams/BEAM-5/health"' } },
      { time: 'T + 05m', phase: 'REMEDIATE', title: 'Simulate guarded failover', description: 'Prechecks pass and the batch is moved to a backup path.', action: 'Save the previous route and start the verification window.', success: 96.5, latency: 495, affected: 250, alarm: 'Verification pending', alarmDetail: 'The simulated action is recorded, not assumed successful.', severity: 'warning', focus: 1, evidence: ['Backup health and capacity: passed precheck', 'Prior route saved for rollback', 'Action logged with affected batch and correlation ID'], ops: { label: 'FAILOVER ATTEMPT', source: 'Gateway failover controller', command: 'curl -sS -X POST "$GATEWAY_URL/v1/failover" -H "Content-Type: application/json" -d \'{"sourceBeam":"BEAM-5","targetBeam":"BEAM-6","maxDevices":250,"rollbackToken":"rb-beam5-001"}\'' } },
      { time: 'T + 10m', phase: 'ROLL BACK', title: 'Verification fails', description: 'The backup path does not improve the customer-facing SLI.', action: 'Restore the previous route, stop automatic retries and page the on-call engineer.', success: 95.4, latency: 530, affected: 310, alarm: 'Rollback and escalation', alarmDetail: 'Incident remains open; rollback is not a service recovery.', severity: 'critical', focus: 1, evidence: ['PDU success: 96.4% after simulated action', 'Previous route restored; rate limit blocks repeated action', 'Partner notified that investigation continues'], ops: { label: 'ROLLBACK', source: 'Gateway failover controller · post-change SLI', command: 'curl -sS -X POST "$GATEWAY_URL/v1/failover/rb-beam5-001/rollback" -H "Content-Type: application/json" -d \'{"reason":"post_change_sli_degraded","freezeAutoRetrySeconds":3600}\'' } },
      { time: 'T + 15m', phase: 'ESCALATE', title: 'Human investigation continues', description: 'The service remains degraded after rollback; no automated success is claimed.', action: 'Hand off evidence to satellite and network teams; continue partner updates.', success: 96.2, latency: 505, affected: 265, alarm: 'Open · human investigation', alarmDetail: 'Await a verified fix and a healthy pass before closure.', severity: 'critical', focus: 0, evidence: ['Audit outcome: verification failed; rollback completed', 'Investigate beam, gateway, vRAN, core and partner interconnect', 'SLA impact remains provisional until the reporting window closes'], ops: { label: 'VERIFY ROLLBACK', source: 'Gateway beam status · Alertmanager', command: 'curl -sS "$GATEWAY_URL/v1/beams/BEAM-5/status" # confirm prior route restored & incident stays open' } }
    ]
  }
];
