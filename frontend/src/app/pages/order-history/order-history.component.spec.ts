import { TestBed } from '@angular/core/testing';
import { of, throwError } from 'rxjs';
import { vi } from 'vitest';
import { OrderService } from '../../services/order.service';
import { OrderHistoryPageComponent } from './order-history.component';

describe('OrderHistoryPageComponent', () => {
  let service: {
    listOrders: ReturnType<typeof vi.fn>;
    getEvents: ReturnType<typeof vi.fn>;
    exportOrdersCsv: ReturnType<typeof vi.fn>;
  };

  beforeEach(async () => {
    service = {
      listOrders: vi.fn().mockReturnValue(of({ orders: [], next_cursor: null })),
      getEvents: vi.fn().mockReturnValue(of([])),
      exportOrdersCsv: vi.fn().mockReturnValue(of(new Blob(['order_id\n'], { type: 'text/csv' })))
    };
    await TestBed.configureTestingModule({
      imports: [OrderHistoryPageComponent],
      providers: [{ provide: OrderService, useValue: service }]
    }).compileComponents();
  });

  it('loads orders on init', () => {
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    fixture.detectChanges();
    expect(service.listOrders).toHaveBeenCalledWith(null);
    expect(fixture.componentInstance.pageNumber()).toBe(1);
  });

  it('displays the client order reference as a labeled field', () => {
    service.listOrders.mockReturnValue(of({
      orders: [{ order_id: 'order-1', partner_order_ref: 'CLIENT-123', status: 'accepted' }],
      next_cursor: null
    }));
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    fixture.detectChanges();
    const fields = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('dt'));
    const label = fields.find(field => field.textContent?.trim() === 'Client order reference');
    expect(label?.nextElementSibling?.textContent?.trim()).toBe('CLIENT-123');
  });

  it('surfaces error message when listOrders fails', () => {
    service.listOrders.mockReturnValue(throwError(() => new Error('boom')));
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    fixture.detectChanges();
    expect(fixture.componentInstance.listError()).toContain('Unable to load orders');
  });

  it('validates 32-hex trace IDs', () => {
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    const valid = 'a'.repeat(32);
    expect(fixture.componentInstance.traceId({ trace_id: valid } as any)).toBe(valid);
    expect(fixture.componentInstance.traceId({ trace_id: 'short' } as any)).toBeNull();
  });

  it('rejects an inverted time range without calling exportOrdersCsv', () => {
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    const cmp = fixture.componentInstance;
    cmp.exportStart.set('2026-12-20T10:00');
    cmp.exportEnd.set('2026-12-19T10:00');
    cmp.exportCsv();
    expect(cmp.exportError()).toContain('before or equal');
    expect(service.exportOrdersCsv).not.toHaveBeenCalled();
  });

  it('exports CSV for a valid time range and clears exportError', () => {
    const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock');
    const revokeUrl = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    try {
      const fixture = TestBed.createComponent(OrderHistoryPageComponent);
      const cmp = fixture.componentInstance;
      cmp.exportStart.set('2026-12-01T00:00');
      cmp.exportEnd.set('2026-12-02T00:00');
      cmp.exportCsv();
      expect(service.exportOrdersCsv).toHaveBeenCalledWith(
        new Date('2026-12-01T00:00').toISOString(),
        new Date('2026-12-02T00:00').toISOString()
      );
      expect(clickSpy).toHaveBeenCalledOnce();
      expect(cmp.exportError()).toBe('');
      expect(cmp.exporting()).toBe(false);
    } finally {
      createUrl.mockRestore();
      revokeUrl.mockRestore();
      clickSpy.mockRestore();
    }
  });
});
