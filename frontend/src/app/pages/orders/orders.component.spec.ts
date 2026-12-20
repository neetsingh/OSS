import { TestBed } from '@angular/core/testing';
import { HttpErrorResponse } from '@angular/common/http';
import { provideRouter } from '@angular/router';
import { Subject, of, throwError } from 'rxjs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { OrderService } from '../../services/order.service';
import { ActivationMetadataValue, OrderEvent, ServiceOrder } from '../../models';
import { OssDriftComponent } from '../drift-lab/oss-drift.component';
import { OrdersPageComponent } from './orders.component';

const order: ServiceOrder = {
  order_id: 'a74202a5-1a91-4192-a32a-181443d0d39d', partner_id: 'partner',
  partner_order_ref: 'ref', status: 'completed', service_id: 'service',
  created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:01Z'
};
const event: OrderEvent = {
  event_id: 1, occurred_at: '2026-01-01T00:00:00Z', tier: 'API', level: 'INFO',
  code: 'order.accepted', message: 'Order accepted', trace_id: '1234567890abcdef1234567890abcdef'
};
const traceConfig = () => of({ enabled: false, updated_at: '2026-01-01' });

describe('order workflow console', () => {
  function create() {
    const service = {
      getPartners: vi.fn().mockReturnValue(of([{ partner_id: 'partner', external_partner_id: 'demo', status: 'active' }])),
      getActivationMetadata: vi.fn().mockReturnValue(of([])),
      createServiceOrder: vi.fn().mockReturnValue(of(order)),
      importActivationOrders: vi.fn().mockReturnValue(of({
        accepted: 1, rejected: 1, results: [
          { row: 2, reference: 'first', status: 'accepted', message: 'Accepted', orderId: 'order-1' },
          { row: 3, reference: 'duplicate', status: 'rejected', message: 'Duplicate order' }
        ]
      })),
      downloadActivationTemplate: vi.fn(),
      getOrder: vi.fn().mockReturnValue(of(order)),
      getEvents: vi.fn().mockReturnValue(of([event])),
      listTmfServices: vi.fn().mockReturnValue(of([]))
    };
    TestBed.configureTestingModule({ providers: [{ provide: OrderService, useValue: service }] });
    const component = TestBed.runInInjectionContext(() => new OrdersPageComponent());
    component.ngOnInit();
    return { component, service };
  }

  afterEach(() => {
    TestBed.resetTestingModule();
    vi.useRealTimers();
  });

  it('uses recorded events rather than inferring completed steps from order status', () => {
    vi.useFakeTimers();
    const { component } = create();
    component.watchOrder(order.order_id);
    vi.advanceTimersByTime(1);
    expect(component.order()?.status).toBe('completed');
    expect(component.observedCount()).toBe(1);
    expect(component.stepState(6)).toBe('Waiting');
    component.logFilter.set('API');
    expect(component.visibleEvents()).toEqual([event]);
    component.logFilter.set('activation_stub');
    expect(component.visibleEvents()).toEqual([]);
    component.ngOnDestroy();
  });

  it('filters both current and legacy activation events under activation_stub', () => {
    const { component } = create();
    const legacy = { ...event, event_id: 2, tier: 'ACTIVATION', code: 'activation.rejected' };
    const current = { ...event, event_id: 3, tier: 'activation_stub', code: 'activation.completed' };
    component.events.set([event, legacy, current]);
    component.logFilter.set('activation_stub');
    expect(component.visibleEvents()).toEqual([current, legacy]);
    expect(component.stepEvents()[5]).toEqual(current);
    component.ngOnDestroy();
  });

  it('uses the Drift Lab activation sequence without treating preparation or drift as recorded events', () => {
    const service = {
      getPartners: vi.fn().mockReturnValue(of([])),
      getActivationMetadata: vi.fn().mockReturnValue(of([]))
    };
    TestBed.configureTestingModule({
      imports: [OrdersPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: { ...service, traceConfig } }]
    });
    const fixture = TestBed.createComponent(OrdersPageComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    expect(fixture.nativeElement.querySelector('app-trace-control')).toBeNull();
    expect(fixture.nativeElement.querySelector('.view-switch')).toBeNull();
    expect(fixture.nativeElement.querySelector('.order-main > .order-form-panel + .log-console')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('.inspector')).toBeNull();
    const timeline = fixture.nativeElement.querySelector('.sequence');
    const titles = Array.from(timeline.querySelectorAll('.node-copy strong'), (element: Element) => element.textContent?.trim());
    const drift = TestBed.runInInjectionContext(() => new OssDriftComponent());
    expect(titles).toEqual(drift.story.filter(step => step.kind === 'prepare' || step.kind === 'order').map(step => step.title));
    expect(timeline.textContent).toContain('0 / 6 recorded');
    expect(timeline.textContent).toContain('Form step');
    expect(timeline.textContent).not.toContain('Compare snapshots');
    expect(fixture.nativeElement.querySelector('.sequence .current-step').textContent)
      .toContain('Form preparation is not a recorded event');

    component.events.set([event]);
    component.trackingError.set('Unable to refresh this order. Retrying.');
    component.order.set({ ...order, status: 'failed' });
    fixture.detectChanges();
    expect(component.currentStep().tier).toBe('activation_stub');
    expect(component.stepState(component.currentIndex())).toBe('Needs review');
    expect(timeline.textContent).toContain('1 / 6 recorded');
    expect(fixture.nativeElement.querySelector('.order-form [role="alert"]').textContent).toContain('Unable to refresh');
    fixture.destroy();
  });

  it('surfaces polling errors and stops polling after destruction', () => {
    vi.useFakeTimers();
    const { component, service } = create();
    service.getEvents.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 503 })));
    component.watchOrder(order.order_id);
    vi.advanceTimersByTime(1);
    expect(component.trackingError()).toContain('Unable to refresh');
    component.ngOnDestroy();
    vi.advanceTimersByTime(4000);
    expect(service.getEvents).toHaveBeenCalledTimes(1);
  });

  it('validates NTN identifiers and sends trimmed regions for one activation', () => {
    vi.useFakeTimers();
    const { component, service } = create();
    component.orderForm.controls.clientOrderId.setValue('ntn-ref');
    component.ntnForm.patchValue({ imsi: '123', msisdn: '15551234567', allowedRegions: 'US,,CA' });
    component.submitNtn();
    expect(service.createServiceOrder).not.toHaveBeenCalled();
    expect(component.ntnForm.controls.imsi.invalid).toBe(true);
    expect(component.ntnForm.controls.allowedRegions.invalid).toBe(true);
    component.ntnForm.patchValue({ imsi: '999990123456789', allowedRegions: ' US, CA, IN ', imsiType: 'MNO_ROAMING' });
    component.roamingRoutes.patchValue({ S6a: true });
    component.submitNtn();
    expect(service.createServiceOrder).toHaveBeenCalledWith(expect.objectContaining({
      partnerId: 'partner', externalId: 'ntn-ref', imsi: '999990123456789',
      msisdn: '15551234567', imsiType: 'MNO_ROAMING', allowedRegions: ['US', 'CA', 'IN']
    }));
    expect(component.trackingOrderId()).toBe(order.order_id);
    expect(component.ntnStatus()).toContain('simulated');
    component.ngOnDestroy();
  });

  it('imports a selected workbook and retains row-level results', () => {
    const { component, service } = create();
    component.importBulkOrders();
    expect(component.bulkError()).toContain('Choose');
    const file = new File(['workbook'], 'orders.xlsx');
    component.bulkFile.set(file);
    component.importBulkOrders();
    expect(service.importActivationOrders).toHaveBeenCalledWith(file);
    expect(component.bulkResult()?.results[1].message).toContain('Duplicate');
    expect(component.bulkImporting()).toBe(false);
    component.ngOnDestroy();
  });

  it('warns that outcomes may be unknown if an import fails', () => {
    const { component, service } = create();
    service.importActivationOrders.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 503 })));
    component.bulkFile.set(new File(['workbook'], 'orders.xlsx'));
    component.importBulkOrders();
    expect(component.bulkError()).toContain('may already have been accepted');
    component.ngOnDestroy();
  });

  it('displays bulk import results with row numbers and reasons', () => {
    const service = {
      getPartners: vi.fn().mockReturnValue(of([])),
      getActivationMetadata: vi.fn().mockReturnValue(of([])),
      traceConfig,
      importActivationOrders: vi.fn().mockReturnValue(of({
        accepted: 0, rejected: 1,
        results: [{ row: 3, reference: 'duplicate', status: 'rejected', message: 'Duplicate order' }]
      }))
    };
    TestBed.configureTestingModule({
      imports: [OrdersPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: service }]
    });
    const fixture = TestBed.createComponent(OrdersPageComponent);
    fixture.detectChanges();
    fixture.componentInstance.bulkFile.set(new File(['workbook'], 'orders.xlsx'));
    fixture.componentInstance.importBulkOrders();
    fixture.detectChanges();
    const result = fixture.nativeElement.querySelector('.bulk-results tbody tr');
    expect(result.textContent).toContain('3');
    expect(result.textContent).toContain('duplicate');
    expect(result.textContent).toContain('Duplicate order');
    expect(fixture.nativeElement.querySelector('label[for="bulk-file"]')).not.toBeNull();
    fixture.destroy();
  });

  it('generates editable synthetic identifiers and submits the chosen values', () => {
    const service = {
      getPartners: vi.fn().mockReturnValue(of([{ partner_id: 'partner', external_partner_id: 'demo', status: 'active' }])),
      getActivationMetadata: vi.fn().mockReturnValue(of([])),
      createServiceOrder: vi.fn().mockReturnValue(throwError(() => new HttpErrorResponse({ status: 503 })))
    };
    TestBed.configureTestingModule({
      imports: [OrdersPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: { ...service, traceConfig } }]
    });
    const fixture = TestBed.createComponent(OrdersPageComponent);
    fixture.detectChanges();
    const component = fixture.componentInstance;
    const reference: HTMLInputElement = fixture.nativeElement.querySelector('#ntn-reference');
    const imsi: HTMLInputElement = fixture.nativeElement.querySelector('#ntn-imsi');
    const msisdn: HTMLInputElement = fixture.nativeElement.querySelector('#ntn-msisdn');
    const referenceButton = reference.parentElement!.querySelector('button')!;
    const imsiButton = imsi.parentElement!.querySelector('button')!;
    const msisdnButton = msisdn.parentElement!.querySelector('button')!;
    reference.value = 'manual-reference';
    reference.dispatchEvent(new Event('input'));
    referenceButton.click();
    fixture.detectChanges();
    expect(reference.value).toMatch(/^ORD-[0-9a-f]{8}$/);
    expect(component.orderForm.controls.clientOrderId.dirty).toBe(true);
    expect(service.createServiceOrder).not.toHaveBeenCalled();
    const generatedReference = reference.value;
    imsi.value = '123456789';
    imsi.dispatchEvent(new Event('input'));
    expect(component.ntnForm.controls.imsi.value).toBe('123456789');
    imsiButton.click();
    msisdnButton.click();
    fixture.detectChanges();
    expect(imsi.value).toMatch(/^99999\d{10}$/);
    expect(msisdn.value).toMatch(/^1555\d{7}$/);
    const generatedImsi = imsi.value;
    msisdn.value = '15551234567';
    msisdn.dispatchEvent(new Event('input'));
    component.ntnForm.controls.allowedRegions.setValue('US');
    component.submitNtn();
    expect(service.createServiceOrder).toHaveBeenCalledWith(expect.objectContaining({
      externalId: generatedReference, imsi: generatedImsi, msisdn: '15551234567'
    }));
    reference.value = 'user-reference';
    reference.dispatchEvent(new Event('input'));
    component.submitNtn();
    expect(service.createServiceOrder).toHaveBeenLastCalledWith(expect.objectContaining({ externalId: 'user-reference' }));
    fixture.destroy();
  });

  it('requires routes for roaming and submits the selected parked intent', () => {
    const { component, service } = create();
    component.ntnForm.patchValue({
      imsi: '999990123456789', msisdn: '15551234567', allowedRegions: 'US',
      imsiType: 'MNO_ROAMING', subscriberState: 'PARKED'
    });
    component.submitNtn();
    expect(service.createServiceOrder).not.toHaveBeenCalled();
    expect(component.roamingError()).toContain('Select at least one');
    component.roamingRoutes.patchValue({ S6a: true, SGd: true });
    component.submitNtn();
    expect(service.createServiceOrder).toHaveBeenCalledWith(expect.objectContaining({
      subscriberState: 'PARKED', roamingRoutes: ['S6a', 'SGd']
    }));
    component.ngOnDestroy();
  });

  it('retains NTN input and reference after a submission failure', () => {
    const { component, service } = create();
    service.createServiceOrder.mockReturnValue(throwError(() => new HttpErrorResponse({
      status: 409, error: { detail: { message: 'Order conflict' } }
    })));
    component.orderForm.controls.clientOrderId.setValue('ntn-ref');
    component.ntnForm.patchValue({ imsi: '999990123456789', msisdn: '15551234567', allowedRegions: 'US' });
    component.submitNtn();
    expect(component.submitError()).toBe('Order conflict');
    expect(component.ntnForm.controls.imsi.value).toBe('999990123456789');
    expect(component.orderForm.controls.clientOrderId.value).toBe('ntn-ref');
    component.ngOnDestroy();
  });

  it('surfaces structured TMF validation errors', () => {
    const { component, service } = create();
    service.createServiceOrder.mockReturnValue(throwError(() => new HttpErrorResponse({
      status: 400, error: { code: 'INVALID_REQUEST', errors: [{ msg: 'Invalid IMSI' }] }
    })));
    component.ntnForm.patchValue({ imsi: '999990123456789', msisdn: '15551234567', allowedRegions: 'US' });
    component.submitNtn();
    expect(component.submitError()).toBe('Invalid request: Invalid IMSI');
    component.ngOnDestroy();
  });

  it('exposes NTN validation and simulation limits in the form', () => {
    const service = {
      getPartners: vi.fn().mockReturnValue(of([{ partner_id: 'partner', external_partner_id: 'demo', status: 'active' }])),
      getActivationMetadata: vi.fn().mockReturnValue(of([]))
    };
    TestBed.configureTestingModule({
      imports: [OrdersPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: { ...service, traceConfig } }]
    });
    const fixture = TestBed.createComponent(OrdersPageComponent);
    fixture.detectChanges();
    const form: HTMLFormElement = fixture.nativeElement.querySelector('.order-form');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    fixture.detectChanges();
    const imsi: HTMLInputElement = fixture.nativeElement.querySelector('#ntn-imsi');
    expect(imsi.getAttribute('aria-invalid')).toBe('true');
    expect(imsi.getAttribute('aria-describedby')).toContain('ntn-form-error');
    expect(fixture.nativeElement.querySelector('.ntn-notice').textContent).toContain('Simulation only');
    fixture.destroy();
  });

  it('offers advisory master-data suggestions while retaining custom values', () => {
    const metadata = [
      { type_key: 'serviceSpecification', code: 'CUSTOM_SPEC', label: 'Custom spec', is_illustrative: false,
        defaults: { qosTier: 'GOLD', apnName: 'example.apn', dataMode: 'IP', priority: '2' } },
      { type_key: 'serviceSpecification', code: 'OTHER_SPEC', label: 'Other spec', is_illustrative: true },
      { type_key: 'apnName', code: 'example.apn', label: 'Example APN', is_illustrative: true },
      { type_key: 'region', code: 'CA', label: 'Canada', is_illustrative: true },
      { type_key: 'qosTier', code: 'GOLD', label: 'Gold', is_illustrative: true },
      { type_key: 'priority', code: '2', label: '2', is_illustrative: true }
    ];
    const service = {
      getPartners: vi.fn().mockReturnValue(of([])),
      getActivationMetadata: vi.fn().mockReturnValue(of(metadata))
    };
    TestBed.configureTestingModule({
      imports: [OrdersPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: { ...service, traceConfig } }]
    });
    const fixture = TestBed.createComponent(OrdersPageComponent);
    fixture.detectChanges();
    const specificationChoice: HTMLSelectElement = fixture.nativeElement.querySelector('#ntn-spec-selection');
    expect(Array.from(specificationChoice.options).map(option => option.value)).toEqual(expect.arrayContaining(['CUSTOM_SPEC', 'OTHER_SPEC']));
    specificationChoice.value = 'CUSTOM_SPEC';
    specificationChoice.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(fixture.componentInstance.ntnForm.getRawValue()).toEqual(expect.objectContaining({
      specificationId: 'CUSTOM_SPEC', specificationName: 'Custom spec',
      qosTier: 'GOLD', apnName: 'example.apn', dataMode: 'IP', priority: '2'
    }));
    expect(fixture.nativeElement.querySelector('#ntn-apns option').value).toBe('example.apn');
    expect(fixture.nativeElement.querySelector('#ntn-region-options option').value).toBe('CA');
    expect(fixture.nativeElement.querySelector('#ntn-region-choice')).toBeNull();
    const manualId: HTMLInputElement = fixture.nativeElement.querySelector('#ntn-spec');
    manualId.value = 'USER_SPEC';
    manualId.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(specificationChoice.value).toBe('USER_SPEC');
    expect(fixture.componentInstance.ntnForm.controls.specificationId.value).toBe('USER_SPEC');
    expect(fixture.componentInstance.defaultsNotice()).toContain('review them manually');
    fixture.componentInstance.ntnForm.controls.apnName.setValue('another.apn');
    expect(fixture.componentInstance.ntnForm.controls.apnName.valid).toBe(true);
    fixture.destroy();
  });

  it('reports metadata lookup failures and permits retry', () => {
    const { component, service } = create();
    service.getActivationMetadata.mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 503 })));
    component.loadMetadata();
    expect(component.metadataError()).toContain('enter values manually');
    service.getActivationMetadata.mockReturnValueOnce(of([
      { type_key: 'region', code: 'US', label: 'United States', is_illustrative: true }
    ]));
    component.loadMetadata();
    expect(component.metadataError()).toBe('');
    expect(component.metadataFor('region')[0].code).toBe('US');
    component.ngOnDestroy();
  });

  it('restores dropdown choices after a metadata error without losing a custom ID', () => {
    const getActivationMetadata = vi.fn()
      .mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 503 })))
      .mockReturnValueOnce(of([
        { type_key: 'serviceSpecification', code: 'SPEC_A', label: 'Service A', is_illustrative: true }
      ]));
    TestBed.configureTestingModule({
      imports: [OrdersPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: { getPartners: () => of([]), getActivationMetadata, traceConfig } }]
    });
    const fixture = TestBed.createComponent(OrdersPageComponent);
    fixture.detectChanges();
    const manualId: HTMLInputElement = fixture.nativeElement.querySelector('#ntn-spec');
    manualId.value = 'MANUAL_SPEC';
    manualId.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    fixture.nativeElement.querySelector('.metadata-retry').click();
    fixture.detectChanges();
    const selection: HTMLSelectElement = fixture.nativeElement.querySelector('#ntn-spec-selection');
    expect(selection.value).toBe('MANUAL_SPEC');
    expect(Array.from(selection.options).some(option => option.value === 'SPEC_A')).toBe(true);
    expect(fixture.componentInstance.ntnForm.controls.specificationId.value).toBe('MANUAL_SPEC');
    fixture.destroy();
  });

  it('replaces all four defaults when a known specification is selected', () => {
    const { component, service } = create();
    service.getActivationMetadata.mockReturnValueOnce(of([
      { type_key: 'serviceSpecification', code: 'NTN_IoT_Connectivity_CFS', label: 'Default', is_illustrative: true,
        defaults: { qosTier: 'STANDARD', apnName: 'initial.apn', dataMode: 'NIDD', priority: '2' } },
      { type_key: 'serviceSpecification', code: 'SPEC_A', label: 'A', is_illustrative: true,
        defaults: { qosTier: 'STANDARD', apnName: 'a.apn', dataMode: 'NIDD', priority: '2' } },
      { type_key: 'serviceSpecification', code: 'SPEC_B', label: 'B', is_illustrative: true,
        defaults: { qosTier: 'PREMIUM', apnName: 'b.apn', dataMode: 'IP', priority: '1' } }
    ]));
    component.loadMetadata();
    component.ntnForm.controls.specificationId.setValue('SPEC_A');
    component.ntnForm.patchValue({ qosTier: 'CUSTOM', apnName: 'custom.apn', dataMode: 'NIDD', priority: '9' });
    component.ntnForm.controls.specificationId.setValue('SPEC_B');
    expect(component.ntnForm.getRawValue()).toEqual(expect.objectContaining({
      qosTier: 'PREMIUM', apnName: 'b.apn', dataMode: 'IP', priority: '1'
    }));
    component.ntnForm.controls.specificationId.setValue('UNKNOWN');
    expect(component.ntnForm.controls.apnName.value).toBe('b.apn');
    expect(component.defaultsNotice()).toContain('review them manually');
    component.resetNtnForm();
    expect(component.ntnForm.getRawValue()).toEqual(expect.objectContaining({
      qosTier: 'STANDARD', apnName: 'initial.apn', dataMode: 'NIDD', priority: '2'
    }));
    component.ngOnDestroy();
  });

  it('preserves edits made while defaults load, including on retry', () => {
    const { component, service } = create();
    const pending = new Subject<ActivationMetadataValue[]>();
    const values: ActivationMetadataValue[] = [
      { type_key: 'serviceSpecification', code: 'SPEC', label: 'Service', is_illustrative: true,
        defaults: { qosTier: 'PREMIUM', apnName: 'default.apn', dataMode: 'IP', priority: '1' } }
    ];
    service.getActivationMetadata.mockReturnValueOnce(pending);
    component.loadMetadata();
    component.ntnForm.controls.specificationId.setValue('SPEC');
    component.ntnForm.controls.apnName.setValue('edited.apn');
    pending.next(values);
    expect(component.ntnForm.getRawValue()).toEqual(expect.objectContaining({
      qosTier: 'PREMIUM', apnName: 'edited.apn', dataMode: 'IP', priority: '1'
    }));
    expect(component.defaultsNotice()).toContain('Your edits were kept');
    service.getActivationMetadata.mockReturnValueOnce(of(values));
    component.loadMetadata();
    expect(component.ntnForm.controls.apnName.value).toBe('edited.apn');
    component.ntnForm.controls.specificationId.setValue('SPEC');
    expect(component.ntnForm.controls.apnName.value).toBe('default.apn');
    component.ngOnDestroy();
  });

  it('leaves values unchanged when a specification has incomplete defaults', () => {
    const { component, service } = create();
    service.getActivationMetadata.mockReturnValueOnce(of([
      { type_key: 'serviceSpecification', code: 'INCOMPLETE', label: 'Incomplete', is_illustrative: true,
        defaults: { qosTier: 'PREMIUM', dataMode: 'IP', priority: '1' } }
    ]));
    component.loadMetadata();
    const before = component.ntnForm.getRawValue();
    component.ntnForm.controls.specificationId.setValue('INCOMPLETE');
    expect(component.ntnForm.getRawValue()).toEqual(expect.objectContaining({
      qosTier: before.qosTier, apnName: before.apnName, dataMode: before.dataMode, priority: before.priority
    }));
    expect(component.defaultsNotice()).toContain('No complete defaults');
    component.ngOnDestroy();
  });

  it('shows workflow warnings independently of the selected console filter', () => {
    const { component } = create();
    const warning = { ...event, event_id: 2, tier: 'RELAY', level: 'WARNING', message: 'Publish failed' };
    component.events.set([event, warning]);
    component.logFilter.set('API');
    expect(component.visibleEvents()).toEqual([event]);
    expect(component.issues()).toEqual([warning]);
    component.ngOnDestroy();
  });

});
