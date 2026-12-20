import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { Subject, Subscription, takeUntil } from 'rxjs';
import { InventoryOrder, OrderCursor, OrderEvent } from '../../models';
import { OrderService } from '../../services/order.service';
import { TraceViewerComponent } from '../inventory/trace-viewer.component';

@Component({
  selector: 'app-order-history',
  standalone: true,
  imports: [CommonModule, TraceViewerComponent],
  templateUrl: './order-history.component.html',
  styleUrls: ['../assurance-demo/assurance-demo.component.css', '../inventory/inventory.component.css', './order-history.component.css']
})
export class OrderHistoryPageComponent implements OnInit, OnDestroy {
  private readonly orderService = inject(OrderService);
  private readonly destroy$ = new Subject<void>();
  private eventRequest?: Subscription;
  private currentCursor: OrderCursor | null = null;
  private previousCursors: (OrderCursor | null)[] = [];

  readonly orders = signal<InventoryOrder[]>([]);
  readonly nextCursor = signal<OrderCursor | null>(null);
  readonly pageNumber = signal(1);
  readonly loading = signal(false);
  readonly listError = signal('');
  readonly expandedOrder = signal<string | null>(null);
  readonly drawerTab = signal<'timeline' | 'traces' | 'details' | 'payload'>('timeline');
  readonly selectedOrder = computed(() => this.orders().find(o => o.order_id === this.expandedOrder()) ?? null);
  readonly statusFilter = signal<'all' | 'completed' | 'pending' | 'retrying' | 'error'>('all');
  readonly activeCount = computed(() => this.orders().filter(o => this.matchesStatusGroup(o.status, 'pending')).length);
  readonly completedCount = computed(() => this.orders().filter(o => this.matchesStatusGroup(o.status, 'completed')).length);
  readonly retryingCount = computed(() => this.orders().filter(o => this.matchesStatusGroup(o.status, 'retrying')).length);
  readonly errorCount = computed(() => this.orders().filter(o => this.matchesStatusGroup(o.status, 'error')).length);
  readonly attentionCount = computed(() => this.retryingCount() + this.errorCount());
  readonly statusFilterOptions = computed(() => [
    { id: 'all' as const, label: 'All', tone: 'accent' },
    { id: 'completed' as const, label: 'Completed', tone: 'emerald' },
    { id: 'pending' as const, label: 'Pending / Active', tone: 'indigo' },
    { id: 'retrying' as const, label: 'Retrying / Held', tone: 'amber' },
    { id: 'error' as const, label: 'Error / Failed', tone: 'rose' },
  ]);
  readonly filteredOrders = computed(() => this.orders());
  readonly successRate = computed(() => {
    const total = this.orders().length;
    if (!total) return '—';
    const done = this.completedCount();
    return `${((done / total) * 100).toFixed(1)}%`;
  });

  setStatusFilter(filter: 'all' | 'completed' | 'pending' | 'retrying' | 'error'): void {
    if (this.statusFilter() === filter) return;
    this.statusFilter.set(filter);
    this.loadPage(null, []);
  }

  private matchesStatusGroup(status: string, group: 'completed' | 'pending' | 'retrying' | 'error'): boolean {
    const s = status.toLowerCase();
    if (group === 'completed') return ['completed', 'active', 'in_sync'].includes(s);
    if (group === 'pending') return ['pending', 'accepted', 'processing', 'inprogress', 'acknowledged'].includes(s);
    if (group === 'retrying') return ['pending_retry', 'retrying', 'held', 'manual_review', 'partial', 'drifted', 'parked'].includes(s);
    return ['failed', 'dlq', 'rejected', 'error'].includes(s);
  }
  readonly events = signal<OrderEvent[]>([]);
  readonly eventsLoading = signal(false);
  readonly eventsError = signal('');
  readonly exportStart = signal(this.toLocalInputValue(new Date(Date.now() - 7 * 24 * 60 * 60 * 1000)));
  readonly exportEnd = signal(this.toLocalInputValue(new Date()));
  readonly exporting = signal(false);
  readonly exportError = signal('');

  ngOnInit(): void { this.loadPage(null, []); }

  refresh(): void { this.loadPage(null, []); }

  exportCsv(): void {
    if (this.exporting()) return;
    const startRaw = this.exportStart().trim();
    const endRaw = this.exportEnd().trim();
    if (!startRaw || !endRaw) {
      this.exportError.set('Select both start and end date/time before exporting.');
      return;
    }
    const startDate = new Date(startRaw);
    const endDate = new Date(endRaw);
    if (Number.isNaN(startDate.getTime()) || Number.isNaN(endDate.getTime())) {
      this.exportError.set('Enter valid start and end date/time values.');
      return;
    }
    if (startDate > endDate) {
      this.exportError.set('Start date/time must be before or equal to end date/time.');
      return;
    }
    this.exporting.set(true);
    this.exportError.set('');
    const startIso = startDate.toISOString();
    const endIso = endDate.toISOString();
    const filename = `order-history-${startIso.slice(0, 10)}-to-${endIso.slice(0, 10)}.csv`;
    this.orderService.exportOrdersCsv(startIso, endIso).pipe(takeUntil(this.destroy$)).subscribe({
      next: blob => {
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename;
        link.click();
        URL.revokeObjectURL(url);
        this.exporting.set(false);
      },
      error: error => {
        this.exporting.set(false);
        this.exportError.set(this.errorText(error, 'Unable to export orders CSV. Try again.'));
      }
    });
  }

  private toLocalInputValue(date: Date): string {
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  nextPage(): void {
    const cursor = this.nextCursor();
    if (cursor) this.loadPage(cursor, [...this.previousCursors, this.currentCursor]);
  }

  previousPage(): void {
    if (this.previousCursors.length) {
      const cursors = this.previousCursors.slice();
      const cursor = cursors.pop() ?? null;
      this.loadPage(cursor, cursors);
    }
  }

  private loadPage(cursor: OrderCursor | null, previous: (OrderCursor | null)[]): void {
    if (this.loading()) return;
    this.loading.set(true);
    this.listError.set('');
    const filter = this.statusFilter();
    const request$ = filter === 'all'
      ? this.orderService.listOrders(cursor)
      : this.orderService.listOrders(cursor, filter);
    request$.pipe(takeUntil(this.destroy$)).subscribe({
      next: page => {
        this.currentCursor = cursor;
        this.previousCursors = previous;
        this.pageNumber.set(previous.length + 1);
        this.orders.set(page.orders);
        this.nextCursor.set(page.next_cursor);
        this.closeTimeline();
        this.loading.set(false);
      },
      error: error => {
        this.loading.set(false);
        this.listError.set(this.errorText(error, 'Unable to load orders. Try again.'));
      }
    });
  }

  toggleTimeline(orderId: string): void {
    if (this.expandedOrder() === orderId) {
      this.closeTimeline();
      return;
    }
    this.eventRequest?.unsubscribe();
    this.expandedOrder.set(orderId);
    this.drawerTab.set('timeline');
    this.events.set([]);
    this.eventsError.set('');
    this.eventsLoading.set(true);
    this.eventRequest = this.orderService.getEvents(orderId).pipe(takeUntil(this.destroy$)).subscribe({
      next: events => {
        this.events.set(events);
        this.eventsLoading.set(false);
      },
      error: error => {
        this.eventsLoading.set(false);
        this.eventsError.set(this.errorText(error, 'Unable to load the timeline. Try again.'));
      }
    });
  }

  closeDrawer(): void {
    this.closeTimeline();
  }

  openTracesTab(): void {
    this.drawerTab.set('traces');
  }

  statusTone(status: string): string {
    const s = status.toLowerCase();
    if (['completed', 'active', 'in_sync'].includes(s)) return 'emerald';
    if (['accepted', 'processing', 'inprogress', 'acknowledged'].includes(s)) return 'indigo';
    if (['manual_review', 'held', 'retrying', 'partial', 'drifted', 'parked'].includes(s)) return 'amber';
    if (['failed', 'dlq', 'rejected', 'error'].includes(s)) return 'rose';
    return 'slate';
  }

  formatPayload(order: InventoryOrder): string {
    return JSON.stringify(order.ntn_payload ?? { order_id: order.order_id, partner_order_ref: order.partner_order_ref, status: order.status }, null, 2);
  }

  retryTimeline(): void {
    const orderId = this.expandedOrder();
    if (orderId) {
      this.expandedOrder.set(null);
      this.toggleTimeline(orderId);
    }
  }

  traceId(event: OrderEvent): string | null {
    return event.trace_id && /^[0-9a-f]{32}$/i.test(event.trace_id) ? event.trace_id : null;
  }

  characteristic(order: InventoryOrder, name: string): string {
    const value = order.ntn_payload?.serviceOrderItem?.[0]?.service?.serviceCharacteristic
      ?.find(item => item.name === name)?.value;
    return (Array.isArray(value) ? value.join(', ') : value) || 'Not recorded';
  }

  private closeTimeline(): void {
    this.eventRequest?.unsubscribe();
    this.expandedOrder.set(null);
    this.events.set([]);
    this.eventsError.set('');
    this.eventsLoading.set(false);
  }

  private errorText(error: unknown, fallback: string): string {
    return error instanceof HttpErrorResponse && typeof error.error?.detail === 'string'
      ? error.error.detail : fallback;
  }

  ngOnDestroy(): void {
    this.eventRequest?.unsubscribe();
    this.destroy$.next();
    this.destroy$.complete();
  }
}
