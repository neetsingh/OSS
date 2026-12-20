import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of, throwError } from 'rxjs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { InventoryOrder, OrderEvent } from '../../models';
import { OrderService } from '../../services/order.service';
import { InventoryPageComponent } from './inventory.component';
import { OrderHistoryPageComponent } from '../order-history/order-history.component';

const order: InventoryOrder = {
  order_id: 'a74202a5-1a91-4192-a32a-181443d0d39d', partner_id: 'partner',
  external_partner_id: 'demo-partner', partner_order_ref: 'demo-order', status: 'manual_review',
  service_id: null, product_ref: null, device_ref: null, configuration_state: null,
  connection_verification_state: null, created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z'
};
const event: OrderEvent = {
  event_id: 1, occurred_at: '2026-01-01T00:00:00Z', tier: 'API', level: 'INFO',
  code: 'order.accepted', message: 'Order accepted', trace_id: '1234567890abcdef1234567890abcdef'
};
const cursor = { created_at: order.created_at, order_id: order.order_id };

describe('order inventory', () => {
  afterEach(() => TestBed.resetTestingModule());

  it('paginates orders and opens recorded event traces', () => {
    const service = {
      listOrders: vi.fn().mockReturnValueOnce(of({ orders: [order], next_cursor: cursor }))
        .mockReturnValueOnce(of({ orders: [order], next_cursor: null }))
        .mockReturnValueOnce(of({ orders: [order], next_cursor: cursor })),
      listTmfServices: vi.fn().mockReturnValue(of([])),
      getEvents: vi.fn().mockReturnValue(of([event]))
    };
    TestBed.configureTestingModule({
      imports: [OrderHistoryPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: service }]
    });
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    fixture.detectChanges();
    expect(service.listTmfServices).not.toHaveBeenCalled();
    expect(fixture.nativeElement.textContent).toContain('Not recorded');
    const toggle: HTMLButtonElement = fixture.nativeElement.querySelector('.timeline-toggle');
    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(fixture.nativeElement.querySelector('.timeline').textContent).toContain('Order accepted');
    const traceBtn: HTMLButtonElement = fixture.nativeElement.querySelector('.timeline .trace-link');
    expect(traceBtn).not.toBeNull();
    traceBtn.click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.timeline app-trace-viewer')).not.toBeNull();
    fixture.componentInstance.nextPage();
    fixture.detectChanges();
    expect(service.listOrders).toHaveBeenLastCalledWith(cursor);
    expect(fixture.nativeElement.querySelector('.timeline')).toBeNull();
    expect(fixture.componentInstance.pageNumber()).toBe(2);
    fixture.componentInstance.previousPage();
    expect(service.listOrders).toHaveBeenLastCalledWith(null);
    fixture.destroy();
  });

  it('shows activation inputs alongside order details and identifies unavailable legacy values', () => {
    const activationOrder: InventoryOrder = {
      ...order, product_ref: 'iot-spec', device_ref: '356938035643809', service_id: 'service-1',
      configuration_state: 'parked', connection_verification_state: 'unverified',
      ntn_payload: {
        category: 'NTN_ACTIVATION', priority: '2', serviceOrderItem: [{ service: {
          serviceSpecification: { id: 'iot-spec', name: 'IoT connectivity' },
          serviceCharacteristic: [
            { name: 'imsi', value: '999990123456789' }, { name: 'msisdn', value: '15551234567' },
            { name: 'imsiType', value: 'MNO_ROAMING' }, { name: 'subscriberState', value: 'PARKED' },
            { name: 'dataMode', value: 'NIDD' }, { name: 'apnName', value: 'example.apn' },
            { name: 'allowedRegions', value: ['US', 'CA'] }, { name: 'qosTier', value: 'STANDARD' },
            { name: 'roamingRoutes', value: ['S6a', 'SGd'] }
          ]
        } }]
      }
    };
    const service = {
      listOrders: vi.fn().mockReturnValue(of({
        orders: [activationOrder, { ...order, order_id: 'legacy-order', device_ref: 'legacy-device' }],
        next_cursor: null
      }))
    };
    TestBed.configureTestingModule({
      imports: [OrderHistoryPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: service }]
    });
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    fixture.detectChanges();
    const drawerFields = () => Object.fromEntries(
      Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.drawer-dl > div'), row => [
        row.querySelector('dt')?.textContent?.trim(), row.querySelector('dd')?.textContent?.trim()
      ])
    );
    fixture.componentInstance.expandedOrder.set(order.order_id);
    fixture.componentInstance.drawerTab.set('details');
    fixture.detectChanges();
    expect(drawerFields()).toMatchObject({
      'Order ID': order.order_id, Partner: 'demo-partner', 'Partner ID': 'partner',
      'Specification ID': 'iot-spec', 'Service ID': 'service-1',
      'Device Reference': '356938035643809', IMSI: '999990123456789', MSISDN: '15551234567',
      'IMSI Type': 'MNO_ROAMING', 'Requested State': 'PARKED', 'Data Mode': 'NIDD', APN: 'example.apn',
      Regions: 'US, CA', 'QoS / Priority': 'STANDARD / 2', 'Roaming Routes': 'S6a, SGd',
      Configuration: 'parked', Connectivity: 'unverified'
    });
    fixture.componentInstance.expandedOrder.set('legacy-order');
    fixture.componentInstance.drawerTab.set('details');
    fixture.detectChanges();
    expect(drawerFields()).toMatchObject({
      'Device Reference': 'legacy-device', IMSI: 'Not recorded', MSISDN: 'Not recorded',
      'Roaming Routes': 'Not recorded'
    });
    fixture.destroy();
  });

  it('surfaces list and timeline failures and handles missing traces', () => {
    const service = {
      listOrders: vi.fn().mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 503 })))
        .mockReturnValue(of({ orders: [order], next_cursor: null })),
      listTmfServices: vi.fn().mockReturnValue(of([])),
      getEvents: vi.fn().mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 503 })))
        .mockReturnValueOnce(of([{ ...event, trace_id: null }]))
        .mockReturnValue(of([]))
    };
    TestBed.configureTestingModule({
      imports: [OrderHistoryPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: service }]
    });
    const fixture = TestBed.createComponent(OrderHistoryPageComponent);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Unable to load orders');
    fixture.componentInstance.refresh();
    fixture.componentInstance.toggleTimeline(order.order_id);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Unable to load the timeline');
    fixture.componentInstance.retryTimeline();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Trace not recorded');
    expect(fixture.nativeElement.querySelector('.timeline a')).toBeNull();
    fixture.componentInstance.toggleTimeline(order.order_id);
    fixture.componentInstance.toggleTimeline(order.order_id);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('No events recorded for this order');
    fixture.destroy();
  });

  it('filters services and renders their correlation fields', () => {
    const service = {
      listOrders: vi.fn().mockReturnValue(of({ orders: [], next_cursor: null })),
      reconciliationHistory: vi.fn().mockReturnValue(of({ runs: [], next_cursor: null })),
      reconciliationConfig: vi.fn().mockReturnValue(of({ mode: 'REPORT_ONLY', intervalSeconds: 60 })),
      listTmfServices: vi.fn().mockReturnValue(of([{ id: 'service-1', partnerId: 'partner-1',
        deviceId: 'device-1', state: 'ACTIVE', serviceSpec: 'spec', orderId: 'order-1',
        externalId: 'external-1', activationRef: 'activation-1', updatedAt: '2026-01-01T00:00:00Z' },
        { id: 'service-2', partnerId: 'partner-1', deviceId: 'device-2', state: 'PARKED',
          serviceSpec: 'spec', orderId: null, externalId: null, activationRef: null, updatedAt: '2026-01-01T00:00:00Z' }]))
    };
    TestBed.configureTestingModule({
      imports: [InventoryPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: service }]
    });
    const fixture = TestBed.createComponent(InventoryPageComponent);
    fixture.detectChanges();
    expect(service.listOrders).not.toHaveBeenCalled();
    expect(fixture.nativeElement.querySelector('.order-list')).toBeNull();
    fixture.componentInstance.filters.setValue({ deviceId: 'device-1', partnerId: 'partner-1', state: 'ACTIVE' });
    fixture.componentInstance.loadServices();
    fixture.detectChanges();
    expect(service.listTmfServices).toHaveBeenLastCalledWith({ deviceId: 'device-1', partnerId: 'partner-1', state: 'ACTIVE' });
    const records: NodeListOf<HTMLTableRowElement> = fixture.nativeElement.querySelectorAll('.service-record');
    records[0].querySelector('button')!.click();
    fixture.detectChanges();
    const drawer: HTMLElement = fixture.nativeElement.querySelector('.drawer-panel');
    expect(drawer.textContent).toContain('order-1');
    expect(drawer.textContent).toContain('activation-1');
    fixture.componentInstance.drawerTab.set('traces');
    fixture.detectChanges();
    expect(drawer.querySelector('app-trace-viewer')).not.toBeNull();
    fixture.componentInstance.closeDrawer();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.drawer-panel')).toBeNull();
    const inventoryTab: HTMLButtonElement = fixture.nativeElement.querySelector('#tab-inventory');
    inventoryTab.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#tab-reconciliation').getAttribute('aria-selected')).toBe('true');
    expect(fixture.nativeElement.querySelector('#panel-inventory').hidden).toBe(true);
    expect(fixture.nativeElement.querySelector('#panel-reconciliation').hidden).toBe(false);
    fixture.destroy();
  });
});
