import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { OrderService } from '../../services/order.service';
import { TraceViewerComponent } from './trace-viewer.component';

describe('activation trace viewer', () => {
  afterEach(() => TestBed.resetTestingModule());

  it('uses resolved operation names in the table while preserving recorded span details in inspector', () => {
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-1', spans: [
        { span_id: 'one', trace_id: 'trace-1', parent_span_id: '',
          name: 'POST /operations/{operation_id}', display_name: 'POST /operations/actual-id' },
        { span_id: 'two', trace_id: 'trace-1', parent_span_id: '',
          name: 'GET /operations/{operation_id}' }
      ]
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    const labels = root.querySelectorAll('.dt-op-name');
    expect(labels[0].textContent?.trim()).toBe('POST /operations/actual-id');
    expect(labels[1].textContent?.trim()).toBe('GET /operations/{operation_id}');

    // Click row to open inspector, then switch to Response JSON tab
    root.querySelectorAll<HTMLTableRowElement>('.dt-row')[0].click();
    fixture.detectChanges();
    expect(root.querySelector('.dt-inspector')).not.toBeNull();
    root.querySelectorAll<HTMLButtonElement>('.dt-tab')[1].click();
    fixture.detectChanges();
    expect(root.querySelector('.dt-json')?.textContent).toContain('POST /operations/{operation_id}');
    fixture.destroy();
  });

  it('loads actual spans for an order and exposes their producer', () => {
    const service = { tracesForOrder: vi.fn().mockReturnValue(of({ order_id: 'order-1', traces: [{
      trace_id: 'trace-1', spans: [{ span_id: 'span-1', trace_id: 'trace-1', parent_span_id: '',
        name: 'activation', resource: { attributes: [{ key: 'service.name', value: { string_value: 'simulator' } }] } }]
    }] })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.orderId = 'order-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    expect(service.tracesForOrder).toHaveBeenCalledWith('order-1');
    expect(fixture.nativeElement.textContent).toContain('activation');
    expect(fixture.nativeElement.textContent).toContain('simulator');
    fixture.destroy();
  });

  it('identifies the activation stub while preserving a legacy recorded service name', () => {
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-1', spans: [{ span_id: 'span-1', trace_id: 'trace-1', parent_span_id: '',
        name: 'activation', resource: { attributes: [{ key: 'service.name',
          value: { string_value: 'oss-activation-simulator' } }] } }]
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('activation_stub (recorded: oss-activation-simulator)');
    fixture.destroy();
  });

  it('provides filter pills by mapped component tier and issues', () => {
    const services = [
      'oss-api', 'oss-order-relay', 'oss-order-orchestrator',
      'activation_stub', 'oss-activation-simulator', 'oss-inventory',
      'oss-inventory-reconcillation', 'oss-inventory-reconciliation',
      'oss-reconciliation', 'custom-service', null
    ];
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-1', spans: services.map((name, index) => ({
        span_id: `span-${index}`, trace_id: 'trace-1', parent_span_id: '',
        name: 'activation_stub.request',
        ...(name ? { resource: { attributes: [{ key: 'service.name', value: { string_value: name } }] } } : {})
      }))
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    const pills = Array.from(root.querySelectorAll('.dt-pill'), el => el.textContent?.trim());
    expect(pills).toEqual(['All', 'API', 'RELAY', 'ORCHESTRATOR', 'activation_stub', 'INVENTORY', 'RECONCILIATION', 'Unmapped', 'ASGI']);

    // Filter to ORCHESTRATOR
    const orchPill = Array.from(root.querySelectorAll<HTMLButtonElement>('.dt-pill'))
      .find(b => b.textContent?.trim() === 'ORCHESTRATOR');
    orchPill?.click();
    fixture.detectChanges();
    expect(root.querySelectorAll('.dt-row').length).toBe(1);
    expect(root.querySelector('.dt-row')?.textContent).toContain('oss-order-orchestrator');

    // Reset to All
    root.querySelectorAll<HTMLButtonElement>('.dt-pill')[0].click();
    fixture.detectChanges();
    expect(root.querySelectorAll('.dt-row').length).toBe(services.length);
    fixture.destroy();
  });

  it('shows precise relative timing and overview waterfall bars', () => {
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-1', spans: [
        { span_id: 'child', trace_id: 'trace-1', parent_span_id: 'root', name: 'provision',
          start_time_unix_nano: '1700000000000000100', end_time_unix_nano: '1700000000000500100',
          resource: { attributes: [{ key: 'service.name', value: { string_value: 'simulator' } }] } },
        { span_id: 'root', trace_id: 'trace-1', parent_span_id: '', name: 'accept',
          start_time_unix_nano: '1700000000000000000', end_time_unix_nano: '1700000000001000000',
          resource: { attributes: [{ key: 'service.name', value: { stringValue: 'api' } }] } },
        { span_id: 'unknown', trace_id: 'trace-1', parent_span_id: 'root', name: 'unavailable timing' }
      ]
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    const rows = root.querySelectorAll('.dt-row');
    expect(rows.length).toBe(3);
    expect(rows[0].textContent).toContain('api');
    expect(rows[1].textContent).toContain('simulator');
    expect(rows[1].textContent).toContain('100 ns');
    expect(rows[1].textContent).toContain('500.00 µs');
    const bars = root.querySelectorAll<HTMLElement>('.dt-bar');
    expect(bars.length).toBe(2);
    expect(bars[1].style.width).toBe('50%');
    expect(rows[2].textContent).toContain('Service not recorded');
    expect(root.textContent).toContain('2 services');
    fixture.destroy();
  });

  it('does not draw a bar for invalid or missing end timestamps', () => {
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-1', spans: [
        { span_id: 'one', trace_id: 'trace-1', parent_span_id: '', name: 'invalid',
          start_time_unix_nano: '1000', end_time_unix_nano: '999' },
        { span_id: 'two', trace_id: 'trace-1', parent_span_id: '', name: 'zero duration',
          start_time_unix_nano: '1000', end_time_unix_nano: '1000' }
      ]
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    const bars = fixture.nativeElement.querySelectorAll('.dt-bar');
    expect(bars.length).toBe(1);
    const rows: NodeListOf<HTMLElement> = fixture.nativeElement.querySelectorAll('.dt-row');
    expect(rows[0].querySelectorAll('td')[5].textContent?.trim()).toBe('—');
    expect(rows[1].querySelectorAll('td')[5].textContent?.trim()).toBe('0 ns');
    fixture.destroy();
  });

  it('orders parents before children and retains missing and cyclic parent descriptions', () => {
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-1', spans: [
        { span_id: 'grandchild', trace_id: 'trace-1', parent_span_id: 'child', name: 'grandchild', start_time_unix_nano: '100' },
        { span_id: 'root', trace_id: 'trace-1', parent_span_id: '', name: 'root', start_time_unix_nano: '200' },
        { span_id: 'child', trace_id: 'trace-1', parent_span_id: 'root', name: 'child', start_time_unix_nano: '300' },
        { span_id: 'sibling', trace_id: 'trace-1', parent_span_id: 'root', name: 'sibling', start_time_unix_nano: '400' },
        { span_id: 'orphan', trace_id: 'trace-1', parent_span_id: 'missing', name: 'orphan', start_time_unix_nano: '500' },
        { span_id: 'cycle-a', trace_id: 'trace-1', parent_span_id: 'cycle-b', name: 'cycle-a', start_time_unix_nano: '600' },
        { span_id: 'cycle-b', trace_id: 'trace-1', parent_span_id: 'cycle-a', name: 'cycle-b', start_time_unix_nano: '700' }
      ]
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    const rows: HTMLElement[] = Array.from(fixture.nativeElement.querySelectorAll('.dt-row'));
    expect(rows.map(row => row.querySelector('.dt-op-name')?.textContent?.trim())).toEqual([
      'root', 'child', 'grandchild', 'sibling', 'orphan', 'cycle-a', 'cycle-b'
    ]);

    // Click orphan to inspect missing parent description
    rows[4].click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.dt-inspector')?.textContent).toContain('Parent not recorded: missing');

    // Click cycle-a to inspect cyclic parent description
    rows[5].click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.dt-inspector')?.textContent).toContain('Cyclic parent relationship: cycle-b');
    fixture.destroy();
  });

  it('marks recorded issues with their reasons and filters via the Issues pill', () => {
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-1', spans: [
        { span_id: 'one', trace_id: 'trace-1', parent_span_id: '', name: 'failure',
          status: { code: 'STATUS_CODE_ERROR', message: 'Simulator request failed' },
          attributes: [{ key: 'http.response.status_code', value: { int_value: '503' } }],
          events: [{ name: 'exception', attributes: [
            { key: 'exception.type', value: { string_value: 'TimeoutError' } },
            { key: 'exception.message', value: { string_value: 'Timed out' } }
          ] }] },
        { span_id: 'two', trace_id: 'trace-1', parent_span_id: '', name: 'no reason',
          status: { code: 2 } },
        { span_id: 'three', trace_id: 'trace-1', parent_span_id: '', name: 'exception only',
          events: [{ name: 'exception', attributes: [{ key: 'exception.message', value: { stringValue: 'Connection lost' } }] }] },
        { span_id: 'four', trace_id: 'trace-1', parent_span_id: '', name: 'http client error',
          attributes: [{ key: 'http.status_code', value: { intValue: 404 } }] },
        { span_id: 'five', trace_id: 'trace-1', parent_span_id: '', name: 'unknown status',
          attributes: [{ key: 'http.response.status_code', value: { int_value: '200' } }] }
      ]
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-1';
    fixture.componentInstance.load();
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.textContent).toContain('4 issues');

    // Open inspector for first failing span
    root.querySelectorAll<HTMLTableRowElement>('.dt-row')[0].click();
    fixture.detectChanges();
    const inspectorText = root.querySelector('.dt-inspector')?.textContent ?? '';
    expect(inspectorText).toContain('Status: Simulator request failed');
    expect(inspectorText).toContain('Exception: TimeoutError — Timed out');
    expect(inspectorText).toContain('HTTP response: 503');

    // Filter to Issues pill
    const issuesPill = Array.from(root.querySelectorAll<HTMLButtonElement>('.dt-pill'))
      .find(b => b.textContent?.trim() === 'Issues');
    issuesPill?.click();
    fixture.detectChanges();
    expect(root.querySelectorAll('.dt-row').length).toBe(4);
    fixture.destroy();
  });

  it('flags activation_stub timeout spans recorded with simulation.failure attributes even on HTTP 200', () => {
    const service = { traceById: vi.fn().mockReturnValue(of({
      trace_id: 'trace-timeout', spans: [
        { span_id: 'stub-timeout', trace_id: 'trace-timeout', parent_span_id: '',
          name: 'POST /operations/{operation_id}',
          status: {},
          attributes: [
            { key: 'http.status_code', value: { int_value: '200' } },
            { key: 'simulation.failure.code', value: { string_value: 'ACTIVATION_RESPONSE_TIMEOUT' } },
            { key: 'simulation.failure.reason', value: { string_value: 'The provisioning response was delayed after the simulator recorded activation.' } }
          ],
          resource: { attributes: [{ key: 'service.name', value: { string_value: 'activation_stub' } }] } }
      ]
    })) };
    TestBed.configureTestingModule({ imports: [TraceViewerComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceViewerComponent);
    fixture.componentInstance.traceId = 'trace-timeout';
    fixture.componentInstance.load();
    fixture.detectChanges();
    const root: HTMLElement = fixture.nativeElement;
    expect(root.textContent).toContain('1 issues');
    expect(root.querySelector('tbody .col-status')?.textContent?.trim()).toBe('TIMEOUT');
    root.querySelector<HTMLTableRowElement>('.dt-row')?.click();
    fixture.detectChanges();
    const inspectorText = root.querySelector('.dt-inspector')?.textContent ?? '';
    expect(inspectorText).toContain('Timeout');
    expect(inspectorText).toContain('ACTIVATION_RESPONSE_TIMEOUT');
    expect(inspectorText).toContain('The provisioning response was delayed after the simulator recorded activation.');
    fixture.destroy();
  });
});
