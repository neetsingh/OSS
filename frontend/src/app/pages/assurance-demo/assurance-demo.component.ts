import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { TraceSpan } from '../../models';
import { TraceViewerComponent } from '../inventory/trace-viewer.component';
import { scenarios } from './scenarios';
import { AssuranceTelemetryService } from './assurance-telemetry.service';

@Component({
  selector: 'app-assurance-demo',
  standalone: true,
  imports: [TraceViewerComponent],
  templateUrl: './assurance-demo.component.html',
  styleUrl: './assurance-demo.component.css'
})
export class AssuranceDemoComponent implements OnInit, OnDestroy {
  readonly telemetry = inject(AssuranceTelemetryService);
  readonly scenarios = scenarios;
  readonly selected = signal(scenarios[0]);
  readonly step = signal(0);
  readonly playing = signal(false);
  readonly detail = signal<'evidence' | 'impact' | 'playbook'>('evidence');
  readonly current = computed(() => this.selected().snapshots[this.step()]);
  readonly visibleEvents = computed(() => this.selected().snapshots.slice(0, this.step() + 1));
  readonly burn = computed(() => ((100 - this.current().success) / 1).toFixed(1));
  readonly amr = computed(() => {
    const id = this.selected().id;
    const snap = this.current();
    const s = snap.success;
    const acc = id === 'a' || id === 'b' ? s : 99.4;
    const mob = id === 'a' ? 99.8 : id === 'b' ? (snap.severity === 'critical' ? 98.5 : 99.2) : s;
    const ret = id === 'a' ? (snap.severity === 'critical' ? 99.2 : 99.6) : s;
    const hssAuth = id === 'a' && (snap.severity === 'warning' || snap.severity === 'critical') ? s : 99.9;
    const hssPending = id === 'a' && (snap.severity === 'warning' || snap.severity === 'critical') ? snap.affected : 0;
    const udmLatency = id === 'a' && (snap.severity === 'warning' || snap.severity === 'critical')
      ? Math.round(180 + (100 - s) * 7.5)
      : (snap.severity === 'critical' ? 74 : 52);
    return {
      accessibility: acc.toFixed(1),
      accBurn: ((100 - acc) / 1).toFixed(1),
      mobility: mob.toFixed(1),
      mobBurn: ((100 - mob) / 1).toFixed(1),
      retainability: ret.toFixed(1),
      retBurn: ((100 - ret) / 1).toFixed(1),
      hssAuth: hssAuth.toFixed(1),
      hssPending,
      udmLatency
    };
  });
  readonly chartPoints = computed(() => this.visibleEvents().map((event, index) =>
    `${20 + index * (360 / (this.selected().snapshots.length - 1))},${110 - (event.success - 90) * 8}`
  ).join(' '));
  readonly assuranceTraceSpans = computed<TraceSpan[]>(() => {
    const scenario = this.selected();
    const currentStep = this.step();
    const baseNs = BigInt(Date.now()) * 1_000_000n;
    const traceId = `slo-${scenario.id.padEnd(28, '0').slice(0, 28)}`;
    return scenario.snapshots.slice(0, currentStep + 1).map((snap, idx) => {
      const startNs = baseNs + BigInt(idx * 120) * 1_000_000n;
      const durationMs = Math.max(snap.latency, 40);
      const endNs = startNs + BigInt(durationMs) * 1_000_000n;
      const layer = scenario.layers[snap.focus] ?? 'oss-assurance';
      const isError = snap.severity === 'critical';
      const isWarn = snap.severity === 'warning';
      const spanId = `slo-${scenario.id}-${idx}`;
      const parentId = idx === 0 ? '' : `slo-${scenario.id}-${idx - 1}`;
      const burnRate = ((100 - snap.success) / 1).toFixed(1);
      return {
        trace_id: traceId,
        span_id: spanId,
        parent_span_id: parentId,
        name: `${snap.phase} · ${snap.title}`,
        display_name: `${snap.phase} · ${snap.title} (${snap.success.toFixed(1)}% · ${snap.latency}ms)`,
        start_time_unix_nano: startNs.toString(),
        end_time_unix_nano: endNs.toString(),
        kind: isError ? 'SPAN_KIND_SERVER' : 'SPAN_KIND_INTERNAL',
        status: isError || isWarn
          ? { code: 'STATUS_CODE_ERROR', message: `${snap.alarm} — ${snap.alarmDetail}` }
          : { code: 'STATUS_CODE_OK' },
        resource: {
          attributes: [{ key: 'service.name', value: { string_value: layer.toLowerCase().replaceAll(' ', '-') } }]
        },
        attributes: [
          { key: 'simulation', value: { string_value: 'true' } },
          { key: 'slo.scenario', value: { string_value: scenario.name } },
          { key: 'slo.phase', value: { string_value: snap.phase } },
          { key: 'slo.success_pct', value: { string_value: `${snap.success.toFixed(1)}%` } },
          { key: 'slo.latency_ms', value: { int_value: String(snap.latency) } },
          { key: 'slo.affected', value: { int_value: String(snap.affected) } },
          { key: 'slo.error_budget_burn', value: { string_value: `${burnRate}x` } },
          ...(snap.ops ? [
            { key: 'ntn.step.action', value: { string_value: snap.ops.label } },
            { key: 'ntn.step.source', value: { string_value: snap.ops.source } },
            { key: 'ntn.step.command', value: { string_value: snap.ops.command } },
          ] : []),
          ...(isError || isWarn ? [
            { key: 'simulation.failure.code', value: { string_value: `${snap.severity.toUpperCase()}_${snap.phase}` } },
            { key: 'simulation.failure.reason', value: { string_value: `${snap.alarm}: ${snap.alarmDetail}` } },
            { key: 'simulation.suggested_action', value: { string_value: snap.action } },
          ] : []),
          { key: 'http.response.status_code', value: { int_value: isError ? '503' : '200' } }
        ],
        events: [
          ...(snap.ops ? [{
            name: `ntn.${snap.phase.toLowerCase().replaceAll(' ', '_')}_command`,
            attributes: [
              { key: 'source', value: { string_value: snap.ops.source } },
              { key: 'command', value: { string_value: snap.ops.command } }
            ]
          }] : []),
          {
            name: 'action.taken',
            attributes: [{ key: 'detail', value: { string_value: scenario.actionsTaken[idx] ?? snap.action } }]
          },
          ...snap.evidence.map((item, evIdx) => ({
            name: `evidence.${evIdx + 1}`,
            attributes: [{ key: 'finding', value: { string_value: item } }]
          }))
        ]
      };
    });
  });
  private timer?: ReturnType<typeof setInterval>;

  ngOnInit(): void {
    this.publish();
  }

  private publish(): void {
    this.telemetry.publish(this.selected(), this.step());
  }

  select(id: string): void {
    const scenario = this.scenarios.find(item => item.id === id);
    if (!scenario) return;
    this.pause();
    this.selected.set(scenario);
    this.step.set(0);
    this.publish();
  }

  selectStep(index: number): void {
    if (index < 0 || index >= this.selected().snapshots.length) return;
    this.pause();
    this.step.set(index);
    this.publish();
  }

  next(): void {
    if (this.step() < this.selected().snapshots.length - 1) {
      this.step.update(value => value + 1);
      this.publish();
    }
    if (this.step() === this.selected().snapshots.length - 1) this.pause();
  }

  previous(): void {
    this.pause();
    this.step.update(value => Math.max(0, value - 1));
    this.publish();
  }

  reset(): void {
    this.pause();
    this.step.set(0);
    this.publish();
  }

  togglePlay(): void {
    if (this.playing()) {
      this.pause();
      return;
    }
    if (this.step() === this.selected().snapshots.length - 1) {
      this.step.set(0);
      this.publish();
    }
    this.playing.set(true);
    this.timer = setInterval(() => this.next(), 3000);
  }

  pause(): void {
    if (this.timer !== undefined) clearInterval(this.timer);
    this.timer = undefined;
    this.playing.set(false);
  }

  ngOnDestroy(): void {
    this.pause();
  }
}
