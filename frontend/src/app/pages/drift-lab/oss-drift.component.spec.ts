import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Subject, of, throwError } from 'rxjs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { OrderService } from '../../services/order.service';
import { compareSnapshots, OSS_DRIFT_CASES, runOssDriftCase, Snapshot } from './oss-drift-cases';
import { OssDriftComponent } from './oss-drift.component';

const baseline: Snapshot = {
  subscriberPresent: true, subscriberState: 'ACTIVE', imsi: '999990123456789', msisdn: '15551234567',
  apn: 'oss.iot.nidd', dataMode: 'NIDD', qosTier: 'STANDARD', allowedRegions: ['US', 'CA', 'IN'],
  roamingRoutes: ['S6a', 'S8', 'SGd'], inventoryState: 'ACTIVE'
};
const partner = { partner_id: 'partner-1', external_partner_id: 'demo-partner', status: 'active' as const };
const submittedOrder = {
  order_id: 'order-1', partner_id: 'partner-1', partner_order_ref: 'DRIFT-example', status: 'accepted' as const,
  service_id: null, created_at: '', updated_at: ''
};
function mockOrderService() {
  return {
    getPartners: vi.fn().mockReturnValue(of([partner])),
    createServiceOrder: vi.fn().mockReturnValue(of(submittedOrder)),
    tracesForOrder: vi.fn().mockReturnValue(of({ order_id: 'order-1', traces: [{ trace_id: 't1', spans: [{ span_id: 's1', trace_id: 't1', parent_span_id: '', name: 'POST /service-orders' }] }] })),
  };
}

describe('activation drift comparisons', () => {
  afterEach(() => { TestBed.resetTestingModule(); vi.useRealTimers(); vi.unstubAllGlobals(); });

  it('compares values and treats region and route order as insignificant', () => {
    expect(compareSnapshots(baseline, {
      ...baseline, allowedRegions: ['IN', 'US', 'CA'], roamingRoutes: ['SGd', 'S8', 'S6a']
    })).toEqual([]);
    expect(compareSnapshots(baseline, { ...baseline, apn: 'different.apn' })).toEqual([{
      field: 'APN', expectedSource: 'Activation order', observedSource: 'Connectivity policy snapshot',
      expected: 'oss.iot.nidd', observed: 'different.apn'
    }]);
  });

  it('reports a missing subscriber without fabricating subscriber attribute mismatches', () => {
    expect(compareSnapshots(baseline, { ...baseline, subscriberPresent: false, imsi: 'different' })
      .map(finding => finding.field)).toEqual(['Subscriber record']);
  });

  it.each([
    ['missing-subscriber', 'Subscriber record', 'Present', 'Missing'],
    ['parked-subscriber', 'Subscriber state', 'ACTIVE', 'PARKED'],
    ['imsi-mismatch', 'IMSI', '999990123456789', '999990123456780'],
    ['msisdn-mismatch', 'MSISDN', '15551234567', '15559999999'],
    ['apn-mismatch', 'APN', 'oss.iot.nidd', 'oss.iot.ip'],
    ['mode-mismatch', 'Data mode', 'NIDD', 'IP'],
    ['qos-mismatch', 'QoS tier', 'STANDARD', 'PRIORITY'],
    ['region-mismatch', 'Allowed regions', 'CA, IN, US', 'CA, US'],
    ['roaming-route-missing', 'Roaming routes', 'S6a, S8, SGd', 'S6a, S8'],
    ['inventory-state-mismatch', 'Service state', 'ACTIVE', 'PENDING']
  ])('detects %s with expected and observed evidence', (id, field, expected, observed) => {
    const item = OSS_DRIFT_CASES.find(candidate => candidate.id === id);
    expect(item).toBeDefined();
    if (!item) throw new Error(`Missing case ${id}`);
    expect(runOssDriftCase(item)).toEqual([expect.objectContaining({ field, expected, observed })]);
  });

  it('creates a case-tagged order, displays synthetic evidence and requires reset before changing cases', () => {
    const service = mockOrderService();
    TestBed.configureTestingModule({ imports: [OssDriftComponent], providers: [provideRouter([]), { provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(OssDriftComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    const apn = component.cases.find(item => item.id === 'apn-mismatch');
    if (!apn) throw new Error('Missing APN case');
    component.chooseCase(apn);
    component.playCase();
    fixture.detectChanges();
    expect(service.createServiceOrder).toHaveBeenCalledOnce();
    expect(service.createServiceOrder).toHaveBeenCalledWith(expect.objectContaining({
      partnerId: 'partner-1', externalId: expect.stringMatching(/^DRIFT-apn-mismatch-/),
      apnName: 'oss.iot.nidd', dataMode: 'NIDD'
    }));
    expect(fixture.nativeElement.textContent).toContain('Expected (Activation order): oss.iot.nidd');
    expect(fixture.nativeElement.textContent).toContain('Observed (Connectivity policy snapshot): oss.iot.ip');
    expect(fixture.nativeElement.textContent).toContain('SUGGESTED ACTION / NOT EXECUTED');
    component.chooseCase(component.cases[0]);
    expect(component.selected().id).toBe('apn-mismatch');
    component.reset();
    component.chooseCase(component.cases[0]);
    expect(component.selected().id).toBe('missing-subscriber');
    expect(component.findings()).toBeNull();
    fixture.destroy();
  });

  it('previews the selected case without executing it and updates the evidence on selection', () => {
    const service = mockOrderService();
    TestBed.configureTestingModule({ imports: [OssDriftComponent], providers: [provideRouter([]), { provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(OssDriftComponent);
    fixture.detectChanges();
    const inspector: HTMLElement = fixture.nativeElement.querySelector('.inspector');
    expect(inspector.textContent).toContain('PREVIEW');
    expect(inspector.textContent).toContain('Expected (Activation order): Present');
    expect(inspector.textContent).toContain('Observed (HSS/UDM snapshot): Missing');
    const apn = fixture.componentInstance.cases.find(item => item.id === 'apn-mismatch');
    if (!apn) throw new Error('Missing APN case');
    fixture.componentInstance.chooseCase(apn);
    fixture.detectChanges();
    expect(inspector.textContent).toContain('Expected (Activation order): oss.iot.nidd');
    expect(inspector.textContent).toContain('Observed (Connectivity policy snapshot): oss.iot.ip');
    expect(fixture.componentInstance.findings()).toBeNull();
    expect(service.createServiceOrder).not.toHaveBeenCalled();
    fixture.destroy();
  });

  it('creates one order for story playback and reuses it when the case is played', () => {
    vi.useFakeTimers();
    const service = mockOrderService();
    TestBed.configureTestingModule({ imports: [OssDriftComponent], providers: [provideRouter([]), { provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(OssDriftComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    expect(fixture.nativeElement.textContent).toContain('Accept order');
    expect(fixture.nativeElement.textContent).toContain('Record service');
    component.toggleStory();
    vi.advanceTimersByTime((component.story.length - 1) * 3000);
    expect(service.createServiceOrder).toHaveBeenCalledOnce();
    expect(component.findings()).toBeNull();
    expect(component.playingStory()).toBe(false);
    component.playCase();
    expect(service.createServiceOrder).toHaveBeenCalledOnce();
    expect(component.findings()).not.toBeNull();
    fixture.destroy();
  });

  it('does not autoplay after playing a case when reduced motion is enabled', () => {
    vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({ matches: true }));
    TestBed.configureTestingModule({ imports: [OssDriftComponent], providers: [provideRouter([]), { provide: OrderService, useValue: mockOrderService() }] });
    const fixture = TestBed.createComponent(OssDriftComponent);
    fixture.detectChanges();
    fixture.componentInstance.playCase();
    expect(fixture.componentInstance.storyStep()).toBe(fixture.componentInstance.story.length - 1);
    expect(fixture.componentInstance.playingStory()).toBe(false);
    fixture.destroy();
  });

  it('retries an uncertain submission with the same order and blocks duplicate submissions', () => {
    const response = new Subject<typeof submittedOrder>();
    const service = mockOrderService();
    service.createServiceOrder.mockReturnValueOnce(response).mockReturnValueOnce(throwError(() => new Error('offline')))
      .mockReturnValueOnce(of(submittedOrder));
    TestBed.configureTestingModule({ imports: [OssDriftComponent], providers: [provideRouter([]), { provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(OssDriftComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    component.playCase();
    component.toggleStory();
    expect(service.createServiceOrder).toHaveBeenCalledOnce();
    response.error(new Error('timeout'));
    expect(component.submitError()).toContain('may already exist');
    component.playCase();
    expect(component.findings()).toBeNull();
    component.playCase();
    expect(service.createServiceOrder).toHaveBeenCalledTimes(3);
    expect(service.createServiceOrder.mock.calls[0][0]).toEqual(service.createServiceOrder.mock.calls[2][0]);
    expect(component.order()?.order_id).toBe('order-1');
    fixture.destroy();
  });

  it('uses the submitted IMSI for synthetic comparison and requests roaming routes for the roaming case', () => {
    const service = mockOrderService();
    TestBed.configureTestingModule({ imports: [OssDriftComponent], providers: [provideRouter([]), { provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(OssDriftComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    component.chooseCase(component.cases.find(item => item.id === 'imsi-mismatch')!);
    component.playCase();
    expect(component.findings()?.[0].expected).toBe(service.createServiceOrder.mock.calls[0][0].imsi);
    component.reset();
    component.chooseCase(component.cases.find(item => item.id === 'roaming-route-missing')!);
    component.playCase();
    expect(service.createServiceOrder.mock.calls[1][0]).toEqual(expect.objectContaining({
      imsiType: 'MNO_ROAMING', roamingRoutes: ['S6a', 'S8', 'SGd']
    }));
    fixture.destroy();
  });
});
