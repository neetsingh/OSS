import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { Subject, takeUntil } from 'rxjs';
import { TmfService } from '../../models';
import { OrderService } from '../../services/order.service';
import { ReconciliationConsoleComponent } from './reconciliation-console.component';
import { TraceViewerComponent } from './trace-viewer.component';

@Component({
  selector: 'app-inventory',
  standalone: true,
  imports: [CommonModule, ReactiveFormsModule, ReconciliationConsoleComponent, TraceViewerComponent],
  templateUrl: './inventory.component.html',
  styleUrls: ['../assurance-demo/assurance-demo.component.css', './inventory.component.css']
})
export class InventoryPageComponent implements OnInit, OnDestroy {
  private readonly orderService = inject(OrderService);
  private readonly fb = inject(FormBuilder);
  private readonly destroy$ = new Subject<void>();
  readonly services = signal<TmfService[]>([]);
  readonly servicesLoading = signal(false);
  readonly servicesError = signal('');
  readonly tab = signal<'inventory' | 'reconciliation'>('inventory');
  readonly traceOrder = signal('');
  readonly inspectedService = signal<TmfService | null>(null);
  readonly drawerTab = signal<'details' | 'traces' | 'payload'>('details');
  readonly stateOptions = [
    { value: '', label: 'All' },
    { value: 'ACTIVE', label: 'Active' },
    { value: 'PARKED', label: 'Parked' },
    { value: 'DRIFTED', label: 'Drifted' },
    { value: 'FAILED', label: 'Error / Failed' },
    { value: 'TERMINATED', label: 'Terminated' }
  ];
  readonly selectedState = signal('');
  readonly stateTone = (state: string): string => {
    const s = state.toUpperCase();
    if (s === 'ACTIVE') return 'emerald';
    if (s === 'PARKED' || s === 'DRIFTED') return 'amber';
    if (s === 'FAILED') return 'rose';
    return 'slate';
  };
  readonly formatServiceJson = (service: TmfService): string => JSON.stringify(service, null, 2);
  readonly filters = this.fb.nonNullable.group({ deviceId: '', partnerId: '', state: '' });

  filterByState(state: string): void {
    this.filters.patchValue({ state });
    this.loadServices();
  }

  inspectService(service: TmfService): void {
    this.inspectedService.set(service);
    this.drawerTab.set('details');
    this.traceOrder.set(service.orderId ?? '');
  }

  closeDrawer(): void {
    this.inspectedService.set(null);
    this.traceOrder.set('');
  }

  selectTab(tab: 'inventory' | 'reconciliation'): void {
    this.tab.set(tab);
  }

  navigateTabs(event: KeyboardEvent): void {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const tab = event.key === 'Home' ? 'inventory' : event.key === 'End' ? 'reconciliation'
      : this.tab() === 'inventory' ? 'reconciliation' : 'inventory';
    this.selectTab(tab);
    const tabList = event.currentTarget as HTMLElement;
    tabList.querySelector<HTMLButtonElement>(`#tab-${tab}`)?.focus();
  }

  ngOnInit(): void {
    this.loadServices();
  }

  loadServices(): void {
    if (this.servicesLoading()) return;
    const raw = this.filters.getRawValue();
    this.selectedState.set(raw.state);
    this.servicesLoading.set(true);
    this.servicesError.set('');
    this.orderService.listTmfServices(raw).pipe(takeUntil(this.destroy$)).subscribe({
      next: services => {
        this.services.set(services);
        this.servicesLoading.set(false);
      },
      error: error => {
        this.servicesLoading.set(false);
        this.servicesError.set(this.errorText(error, 'Unable to load services. Check the filters and retry.'));
      }
    });
  }

  private errorText(error: unknown, fallback: string): string {
    return error instanceof HttpErrorResponse && typeof error.error?.detail === 'string'
      ? error.error.detail : fallback;
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }
}
