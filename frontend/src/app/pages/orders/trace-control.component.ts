import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { Subject, finalize, takeUntil } from 'rxjs';
import { TraceCollectionConfig } from '../../models';
import { LocalAuthService } from '../../services/local-auth.service';
import { OrderService } from '../../services/order.service';

@Component({
  selector: 'app-trace-control',
  standalone: true,
  template: `
    <section class="trace-control" aria-labelledby="tracing-control-title" [attr.aria-busy]="busy()">
      <div class="controls">
        <strong id="tracing-control-title">Global trace collection</strong>
        @if (config(); as state) {
          @if (isAdmin()) {
            <button type="button" role="switch" aria-labelledby="tracing-control-title"
              [attr.aria-checked]="state.enabled" (click)="setEnabled(!state.enabled)" [disabled]="busy()">
              {{ state.enabled ? 'On' : 'Off' }}
            </button>
          } @else {
            <span class="readonly-pill" [class.enabled]="state.enabled" aria-label="Read-only trace collection status">
              {{ state.enabled ? 'On' : 'Off' }}
            </span>
          }
        } @else if (busy()) {
          <span class="status" role="status">Loading status…</span>
        } @else {
          <button type="button" (click)="refresh()">Retry</button>
        }
      </div>
      @if (error()) { <p class="error" role="alert">{{ error() }}</p> }
    </section>
  `,
  styles: [`
    :host { display:inline-flex; min-width:0; max-width:100%; }
    .trace-control { display:inline-flex; align-items:center; gap:6px; padding:2px 4px 2px 9px; border:1px solid var(--border-subtle); border-radius:var(--radius-full); background:var(--bg-surface); color:var(--text-secondary); white-space:nowrap; }
    .controls { display:inline-flex; align-items:center; gap:6px; }
    strong { font-size:11px; font-weight:600; color:var(--text-primary); }
    .status { font-size:10px; color:var(--text-muted); }
    button { min-height:24px; padding:0 9px; border:1px solid var(--border-default); border-radius:var(--radius-full); background:var(--bg-subtle); color:var(--text-secondary); font:inherit; font-size:10.5px; font-weight: 600; cursor:pointer; }
    button[aria-checked="true"] { background:var(--accent); border-color:var(--accent); color:#fff; }
    button:disabled { opacity:.6; cursor:not-allowed; }
    .readonly-pill { display:inline-flex; align-items:center; min-height:22px; padding:0 8px; border:1px solid var(--border-default); border-radius:var(--radius-full); background:var(--bg-subtle); color:var(--text-muted); font-size:10.5px; font-weight:600; }
    .readonly-pill.enabled { background:var(--emerald-bg); border-color:var(--emerald-border); color:var(--emerald-text); }
    p { margin:0; font-size:10px; line-height:1.2; }
    .error { color:var(--rose-text); }
  `]
})
export class TraceControlComponent implements OnInit, OnDestroy {
  private readonly service = inject(OrderService, { optional: true });
  private readonly auth = inject(LocalAuthService, { optional: true });
  private readonly destroy$ = new Subject<void>();
  readonly isAdmin = computed(() => this.auth ? this.auth.hasPermission('traces:manage') : true);
  readonly config = signal<TraceCollectionConfig | null>(null);
  readonly busy = signal(false);
  readonly error = signal('');

  ngOnInit(): void {
    this.refresh();
  }

  refresh(): void {
    if (this.busy() || !this.service?.traceConfig) return;
    this.busy.set(true);
    this.error.set('');
    this.service.traceConfig().pipe(takeUntil(this.destroy$), finalize(() => this.busy.set(false))).subscribe({
      next: result => this.config.set(result),
      error: () => this.fail()
    });
  }

  setEnabled(enabled: boolean): void {
    if (!this.isAdmin() || this.busy() || !this.service?.setTraceCollection) return;
    this.busy.set(true);
    this.error.set('');
    this.service.setTraceCollection(enabled).pipe(takeUntil(this.destroy$), finalize(() => this.busy.set(false))).subscribe({
      next: result => this.config.set(result),
      error: () => this.fail()
    });
  }

  private fail(): void {
    this.config.set(null);
    this.error.set('Unable to access trace settings. Check the service.');
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }
}
