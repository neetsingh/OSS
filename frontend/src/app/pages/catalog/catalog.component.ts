import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Subject, takeUntil } from 'rxjs';
import { ActivationMetadataValue, hasCompleteSpecificationDefaults } from '../../models';
import { OrderService } from '../../services/order.service';

@Component({
  selector: 'app-catalog',
  standalone: true,
  imports: [RouterLink],
  template: `
    <main id="main-content" tabindex="-1" class="workspace directory">
      <div class="workspace-heading"><div><div class="eyebrow">OSS / SERVICE CATALOG</div><h1>Service specifications<span>.</span></h1></div></div>
      <p class="intro">Active reference values for the simulated order workflow. Illustrative definitions describe example offerings, not commercial plans or actual network capabilities.</p>
      <div [attr.aria-busy]="loading()">
        @if (loading()) {
          <p class="directory-message" role="status">Loading catalog reference values…</p>
        } @else if (error()) {
          <p class="directory-error" role="alert">{{ error() }}</p>
          <button class="directory-action" type="button" (click)="load()">Retry</button>
        } @else {
          <section aria-labelledby="specifications-title">
            <div class="catalog-section-header">
              <h2 id="specifications-title" class="catalog-title">Service specifications <span>{{ specifications().length }}</span></h2>
              <p>Complete templates prefill editable order fields.</p>
            </div>
            @if (!specifications().length) {
              <p class="directory-message">No active service specifications found. You can still enter a specification manually in the order lab.</p>
            } @else {
              <div class="table-scroll" role="region" aria-label="Service specifications table" tabindex="0">
                <table class="catalog-table spec-table" aria-labelledby="specifications-title">
                  <thead><tr><th scope="col">Specification</th><th scope="col">QoS</th><th scope="col">Mode</th><th scope="col">APN</th><th scope="col">Priority</th><th scope="col">Description</th><th scope="col">Action</th></tr></thead>
                  <tbody>
                    @for (product of specifications(); track product.code) {
                      <tr>
                        <th scope="row">
                          {{ product.label }}
                          <span class="spec-code">{{ product.code }}</span>
                          @if (product.is_illustrative) { <span class="illustrative">Illustrative</span> }
                          @if (!hasCompleteDefaults(product.defaults)) { <span class="template-warning">Incomplete or unsupported template; defaults will not be applied.</span> }
                        </th>
                        <td>{{ product.defaults?.qosTier || 'Not configured' }}</td>
                        <td>{{ product.defaults?.dataMode || 'Not configured' }}</td>
                        <td>{{ product.defaults?.apnName || 'Not configured' }}</td>
                        <td>{{ product.defaults?.priority || 'Not configured' }}</td>
                        <td class="description">{{ product.description || 'No service definition available.' }}</td>
                        <td><a class="directory-action" routerLink="/orders" [queryParams]="{ product: product.code }"
                               [attr.aria-label]="'Create order for ' + product.label">Create order</a></td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
          </section>
          <section aria-labelledby="qos-title">
            <div class="catalog-section-header">
              <h2 id="qos-title" class="catalog-title">QoS tiers <span>{{ qosTiers().length }}</span></h2>
              <p>Advisory only; does not configure network QoS.</p>
            </div>
            @if (!qosTiers().length) {
              <p class="directory-message">No active QoS tiers found. You can still enter a tier manually in the order lab.</p>
            } @else {
              <div class="table-scroll" role="region" aria-label="QoS tiers table" tabindex="0">
                <table class="catalog-table qos-table" aria-labelledby="qos-title">
                  <thead><tr><th scope="col">Tier</th><th scope="col">Code</th><th scope="col">Reference</th></tr></thead>
                  <tbody>
                    @for (tier of qosTiers(); track tier.code) {
                      <tr><th scope="row">{{ tier.label }}</th><td>{{ tier.code }}</td><td>{{ tier.is_illustrative ? 'Illustrative' : '-' }}</td></tr>
                    }
                  </tbody>
                </table>
              </div>
            }
          </section>
        }
      </div>
    </main>
  `,
  styleUrls: ['../assurance-demo/assurance-demo.component.css', '../directory.css'],
  styles: [`
    .directory { padding-top: 20px; }
    .intro { margin-bottom: 14px; }
    .catalog-section-header { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 12px; margin: 18px 0 8px; }
    .catalog-title { margin: 0; color: var(--text-primary); font-size: 15px; font-weight: 600; }
    .catalog-title span { margin-left: 6px; color: var(--text-muted); font-family: var(--font-mono); font-size: 12px; font-variant-numeric: tabular-nums; }
    .catalog-section-header p { color: var(--text-muted); font-size: 12px; }
    .table-scroll { max-width: 100%; overflow-x: auto; border: 1px solid var(--border-subtle); border-radius: var(--radius-lg); background: var(--bg-surface); }
    .catalog-table { width: 100%; border-collapse: collapse; color: var(--text-secondary); font-size: 12px; text-align: left; }
    .spec-table { min-width: 880px; }
    .catalog-table th, .catalog-table td { padding: 11px 12px; border-bottom: 1px solid var(--border-subtle); vertical-align: top; }
    .catalog-table thead th { background: var(--bg-subtle); color: var(--text-muted); font-size: 11px; font-weight: 600; white-space: nowrap; }
    .catalog-table tbody tr:last-child > * { border-bottom: 0; }
    .catalog-table tbody tr:hover { background: var(--bg-canvas); }
    .spec-table tbody th { min-width: 190px; color: var(--text-primary); font-weight: 600; }
    .spec-code, .illustrative, .template-warning { display: block; margin-top: 3px; font-size: 11px; font-weight: 400; overflow-wrap: anywhere; }
    .spec-code { color: var(--text-muted); font-family: var(--font-mono); }
    .illustrative { color: var(--text-subtle); }
    .template-warning { color: var(--amber-text); line-height: 1.4; }
    .description { min-width: 220px; color: var(--text-muted); line-height: 1.45; overflow-wrap: anywhere; }
    .spec-table .directory-action { padding: 0 11px; white-space: nowrap; }
    .qos-table { min-width: 360px; }
  `]
})
export class CatalogPageComponent implements OnInit, OnDestroy {
  readonly hasCompleteDefaults = hasCompleteSpecificationDefaults;
  private readonly orderService = inject(OrderService);
  private readonly destroy$ = new Subject<void>();
  readonly metadata = signal<ActivationMetadataValue[]>([]);
  readonly specifications = computed(() => this.metadata().filter(value => value.type_key === 'serviceSpecification'));
  readonly qosTiers = computed(() => this.metadata().filter(value => value.type_key === 'qosTier'));
  readonly loading = signal(false);
  readonly error = signal('');

  ngOnInit(): void { this.load(); }

  load(): void {
    if (this.loading()) return;
    this.loading.set(true);
    this.error.set('');
    this.orderService.getActivationMetadata().pipe(takeUntil(this.destroy$)).subscribe({
      next: values => { this.metadata.set(values); this.loading.set(false); },
      error: () => { this.error.set('Unable to load catalog reference values. Check the backend connection.'); this.loading.set(false); }
    });
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }
}
