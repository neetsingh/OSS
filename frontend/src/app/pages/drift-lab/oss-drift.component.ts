import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { Subject, finalize, takeUntil } from 'rxjs';
import { v4 as uuidv4 } from 'uuid';
import { NtnActivationInput, Partner, ServiceOrder, TraceSpan } from '../../models';
import { OrderService } from '../../services/order.service';
import { TraceViewerComponent } from '../inventory/trace-viewer.component';
import { ACTIVATION_TIMELINE_STEPS } from '../orders/order-workflow';
import { DriftCase, OSS_DRIFT_CASES, Snapshot, SnapshotFinding, runOssDriftCase } from './oss-drift-cases';

interface StoryStep {
  kind: 'prepare' | 'order' | 'drift' | 'detect' | 'review';
  phase: string;
  title: string;
  description: string;
}

@Component({
  selector: 'app-oss-drift',
  standalone: true,
  imports: [TraceViewerComponent],
  templateUrl: './oss-drift.component.html',
  styleUrls: ['../assurance-demo/assurance-demo.component.css', './oss-drift.component.css']
})
export class OssDriftComponent implements OnInit, OnDestroy {
  private readonly orderService = inject(OrderService);
  private readonly destroy$ = new Subject<void>();
  readonly cases = OSS_DRIFT_CASES;
  readonly selected = signal<DriftCase>(this.cases[0]);
  readonly findings = signal<SnapshotFinding[] | null>(null);
  readonly displayedFindings = computed(() => {
    const input = this.attempt();
    return this.findings() ?? runOssDriftCase(this.selected(), this.order() && input ? this.snapshotFor(input) : undefined);
  });
  readonly driftTraceSpans = computed<TraceSpan[]>(() => {
    const found = this.findings();
    const submitted = this.order();
    const item = this.selected();
    if (!found || !found.length || !submitted) return [];

    const stepIndex = this.storyStep();
    const driftIndex = this.story.findIndex(s => s.kind === 'drift');
    const detectIndex = this.story.findIndex(s => s.kind === 'detect');
    const reviewIndex = this.story.findIndex(s => s.kind === 'review');
    const traceId = `drift-${submitted.order_id.replaceAll('-', '').slice(0, 24)}`;
    const baseNs = BigInt(Date.now()) * 1_000_000n;
    const spans: TraceSpan[] = [];

    const serviceForPhase: Record<string, string> = {
      API: 'oss-api',
      DATABASE: 'oss-api',
      KAFKA: 'oss-order-relay',
      ORCHESTRATOR: 'oss-order-orchestrator',
      activation_stub: 'activation_stub',
      INVENTORY: 'oss-inventory',
    };

    let prevId = '';
    for (let i = 0; i <= Math.min(stepIndex, driftIndex - 1); i++) {
      const step = this.story[i];
      const service = serviceForPhase[step.phase];
      if (!service) continue;
      const startNs = baseNs + BigInt(i * 40) * 1_000_000n;
      const endNs = startNs + 28n * 1_000_000n;
      const spanId = `sim-step-${i}`;
      spans.push({
        trace_id: traceId,
        span_id: spanId,
        parent_span_id: prevId,
        name: `${step.phase} · ${step.title}`,
        display_name: `${step.phase} · ${step.title}`,
        start_time_unix_nano: startNs.toString(),
        end_time_unix_nano: endNs.toString(),
        kind: 'SPAN_KIND_INTERNAL',
        status: { code: 'STATUS_CODE_OK' },
        resource: { attributes: [{ key: 'service.name', value: { string_value: service } }] },
        attributes: [
          { key: 'simulation', value: { string_value: 'true' } },
          { key: 'simulation.story.step', value: { int_value: String(i + 1) } },
          { key: 'simulation.story.phase', value: { string_value: step.phase } },
          { key: 'http.response.status_code', value: { int_value: '200' } }
        ]
      });
      prevId = spanId;
    }

    if (stepIndex >= driftIndex) {
      found.forEach((finding, idx) => {
        const startNs = baseNs + BigInt((driftIndex + idx) * 45) * 1_000_000n;
        const endNs = startNs + 42n * 1_000_000n;
        spans.push({
          trace_id: traceId,
          span_id: `drift-${item.id.slice(0, 8)}-${idx}`,
          parent_span_id: prevId,
          name: `POST /operations/${submitted.order_id} (simulated drift: ${item.id})`,
          display_name: `activation_stub.drift · ${finding.field} (${finding.expected} → ${finding.observed})`,
          start_time_unix_nano: startNs.toString(),
          end_time_unix_nano: endNs.toString(),
          kind: 'SPAN_KIND_SERVER',
          status: {
            code: 'STATUS_CODE_ERROR',
            message: `${item.label}: ${item.description} Expected "${finding.expected}" (${finding.expectedSource}) vs observed "${finding.observed}" (${finding.observedSource}).`
          },
          resource: {
            attributes: [{ key: 'service.name', value: { string_value: 'activation_stub' } }]
          },
          attributes: [
            { key: 'simulation', value: { string_value: 'true' } },
            { key: 'simulation.drift.case', value: { string_value: item.id } },
            { key: 'simulation.drift.group', value: { string_value: item.group } },
            { key: 'simulation.drift.field', value: { string_value: finding.field } },
            { key: 'simulation.drift.expected', value: { string_value: finding.expected } },
            { key: 'simulation.drift.expected_source', value: { string_value: finding.expectedSource } },
            { key: 'simulation.drift.observed', value: { string_value: finding.observed } },
            { key: 'simulation.drift.observed_source', value: { string_value: finding.observedSource } },
            { key: 'simulation.failure.code', value: { string_value: `DRIFT_${item.id.replaceAll('-', '_').toUpperCase()}` } },
            { key: 'simulation.failure.reason', value: { string_value: item.description } },
            { key: 'simulation.suggested_action', value: { string_value: item.action } },
            { key: 'error.type', value: { string_value: 'drift_detected' } },
            { key: 'http.response.status_code', value: { int_value: '200' } }
          ],
          events: [
            {
              name: 'activation_stub.drift_response',
              attributes: [
                { key: 'field', value: { string_value: finding.field } },
                { key: 'expected', value: { string_value: finding.expected } },
                { key: 'observed', value: { string_value: finding.observed } },
                { key: 'source', value: { string_value: finding.observedSource } }
              ]
            }
          ]
        });
      });
    }

    if (stepIndex >= detectIndex && detectIndex >= 0) {
      const startNs = baseNs + BigInt((detectIndex + found.length) * 45) * 1_000_000n;
      spans.push({
        trace_id: traceId,
        span_id: 'sim-step-detect',
        parent_span_id: prevId,
        name: 'reconciliation.compare_snapshots',
        display_name: `RECONCILIATION · Compare snapshots (${found.length} drift)`,
        start_time_unix_nano: startNs.toString(),
        end_time_unix_nano: (startNs + 24n * 1_000_000n).toString(),
        kind: 'SPAN_KIND_INTERNAL',
        status: { code: 'STATUS_CODE_ERROR', message: `${found.length} drift discrepancy detected` },
        resource: { attributes: [{ key: 'service.name', value: { string_value: 'oss-reconciliation' } }] },
        attributes: [
          { key: 'simulation', value: { string_value: 'true' } },
          { key: 'simulation.drift.case', value: { string_value: item.id } },
          { key: 'reconciliation.drift_count', value: { int_value: String(found.length) } }
        ]
      });
    }

    if (stepIndex >= reviewIndex && reviewIndex >= 0) {
      const startNs = baseNs + BigInt((reviewIndex + found.length + 1) * 45) * 1_000_000n;
      spans.push({
        trace_id: traceId,
        span_id: 'sim-step-review',
        parent_span_id: 'sim-step-detect',
        name: 'reconciliation.review_action',
        display_name: 'RECONCILIATION · Review suggested action',
        start_time_unix_nano: startNs.toString(),
        end_time_unix_nano: (startNs + 15n * 1_000_000n).toString(),
        kind: 'SPAN_KIND_INTERNAL',
        status: { code: 'STATUS_CODE_OK' },
        resource: { attributes: [{ key: 'service.name', value: { string_value: 'oss-reconciliation' } }] },
        attributes: [
          { key: 'simulation', value: { string_value: 'true' } },
          { key: 'simulation.suggested_action', value: { string_value: item.action } }
        ]
      });
    }

    return spans;
  });
  readonly storyStep = signal(0);
  readonly playingStory = signal(false);
  readonly partners = signal<Partner[]>([]);
  readonly partnerId = signal('');
  readonly partnersLoading = signal(false);
  readonly partnerError = signal('');
  readonly submitting = signal(false);
  readonly submitError = signal('');
  readonly order = signal<ServiceOrder | null>(null);
  readonly attempt = signal<NtnActivationInput | null>(null);
  private storyTimer?: ReturnType<typeof setInterval>;
  readonly story: StoryStep[] = [
    ...ACTIVATION_TIMELINE_STEPS.map(step => ({
      kind: step.tier === 'PREPARE' ? 'prepare' as const : 'order' as const,
      phase: step.tier,
      title: step.title,
      description: step.description
    })),
    { kind: 'drift', phase: 'DRIFT', title: 'Observe a discrepancy', description: 'The selected scenario changes one synthetic observed snapshot.' },
    { kind: 'detect', phase: 'DETECT', title: 'Compare snapshots', description: 'Compare the synthetic order intent with the synthetic observed attributes.' },
    { kind: 'review', phase: 'REVIEW', title: 'Review evidence', description: 'Review the differences and a suggested operator action.' }
  ];

  ngOnInit(): void {
    this.loadPartners();
  }

  loadPartners(): void {
    if (this.partnersLoading()) return;
    this.partnersLoading.set(true);
    this.partnerError.set('');
    this.orderService.getPartners().pipe(takeUntil(this.destroy$), finalize(() => this.partnersLoading.set(false))).subscribe({
      next: partners => {
        const active = partners.filter(partner => partner.status === 'active');
        this.partners.set(active);
        this.partnerId.set(active[0]?.partner_id ?? '');
      },
      error: () => this.partnerError.set('Cannot load active partners. Check the backend connection and retry.')
    });
  }

  chooseCase(item: DriftCase): void {
    if (this.attempt() !== null || this.submitting()) return;
    this.pauseStory();
    this.selected.set(item);
    this.storyStep.set(0);
  }

  playCase(): void {
    if (this.findings() !== null || this.submitting()) return;
    this.ensureOrder(() => {
      const input = this.attempt();
      if (!input) return;
      this.findings.set(runOssDriftCase(this.selected(), this.snapshotFor(input)));
      this.pauseStory();
      if (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        this.storyStep.set(this.story.length - 1);
      } else {
        this.storyStep.set(0);
        this.startStory();
      }
    });
  }

  private ensureOrder(onReady: () => void): void {
    if (this.order()) {
      onReady();
      return;
    }
    if (this.submitting() || !this.partnerId()) return;
    const input = this.attempt() ?? this.newOrder();
    this.attempt.set(input);
    this.submitting.set(true);
    this.submitError.set('');
    this.orderService.createServiceOrder(input).pipe(takeUntil(this.destroy$), finalize(() => this.submitting.set(false))).subscribe({
      next: order => {
        this.order.set(order);
        onReady();
      },
      error: (error: unknown) => {
        const detail = error instanceof HttpErrorResponse && typeof error.error?.detail?.message === 'string'
          ? error.error.detail.message : 'Order submission failed or its response was lost.';
        this.submitError.set(`${detail} Retry to reuse the same order reference; it may already exist.`);
      }
    });
  }

  private newOrder(): NtnActivationInput {
    const id = uuidv4();
    const digits = (BigInt(`0x${id.replaceAll('-', '')}`) % 100_000_000_000_000_000n).toString().padStart(17, '0');
    const roaming = this.selected().id === 'roaming-route-missing';
    return {
      partnerId: this.partnerId(), externalId: `DRIFT-${this.selected().id}-${id}`,
      priority: '1', specificationId: 'NTN_IoT_NIDD_CFS', specificationName: 'NTN IoT NIDD Connectivity',
      imsi: `99999${digits.slice(7)}`, msisdn: `1555${digits.slice(0, 7)}`,
      imsiType: roaming ? 'MNO_ROAMING' : 'OSS_LOCAL', dataMode: 'NIDD',
      apnName: 'oss.iot.nidd', allowedRegions: ['US', 'CA', 'IN'], qosTier: 'STANDARD',
      subscriberState: 'ACTIVE', ...(roaming ? { roamingRoutes: ['S6a', 'S8', 'SGd'] } : {})
    };
  }

  private snapshotFor(input: NtnActivationInput): Snapshot {
    return {
      subscriberPresent: true, subscriberState: input.subscriberState, imsi: input.imsi,
      msisdn: input.msisdn, apn: input.apnName, dataMode: input.dataMode,
      qosTier: input.qosTier, allowedRegions: input.allowedRegions,
      roamingRoutes: input.roamingRoutes ?? [], inventoryState: 'ACTIVE'
    };
  }

  reset(): void {
    if (this.submitting()) return;
    this.pauseStory();
    this.findings.set(null);
    this.order.set(null);
    this.attempt.set(null);
    this.submitError.set('');
    this.storyStep.set(0);
  }

  selectStoryStep(index: number): void {
    if (index < 0 || index >= this.story.length) return;
    this.pauseStory();
    this.storyStep.set(index);
  }

  toggleStory(): void {
    if (this.playingStory()) {
      this.pauseStory();
      return;
    }
    if (this.submitting()) return;
    this.ensureOrder(() => this.startStory());
  }

  private startStory(): void {
    if (this.storyStep() === this.story.length - 1) this.storyStep.set(0);
    this.playingStory.set(true);
    this.storyTimer = setInterval(() => {
      this.storyStep.update(step => Math.min(step + 1, this.story.length - 1));
      if (this.storyStep() === this.story.length - 1) this.pauseStory();
    }, 3000);
  }

  pauseStory(): void {
    if (this.storyTimer !== undefined) clearInterval(this.storyTimer);
    this.storyTimer = undefined;
    this.playingStory.set(false);
  }

  ngOnDestroy(): void {
    this.pauseStory();
    this.destroy$.next();
    this.destroy$.complete();
  }
}
