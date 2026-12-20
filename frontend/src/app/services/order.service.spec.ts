import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { OrderService } from './order.service';

describe('OrderService TMF contracts', () => {
  const base = 'http://localhost:8000/tmf-api';
  let service: OrderService;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    service = TestBed.inject(OrderService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('sends only populated inventory filters', () => {
    service.listTmfServices({ deviceId: 'device', partnerId: '', state: 'ACTIVE' }).subscribe();
    const request = http.expectOne(req => req.url === `${base}/serviceInventory/v4/service`);
    expect(request.request.params.keys().sort()).toEqual(['deviceId', 'state']);
    expect(request.request.params.get('deviceId')).toBe('device');
    expect(request.request.params.get('state')).toBe('ACTIVE');
    request.flush([]);
  });

  it('loads activation reference data from the backend', () => {
    const values = [{ type_key: 'region', code: 'US', label: 'United States', is_illustrative: true }];
    service.getActivationMetadata().subscribe(result => expect(result).toEqual(values));
    http.expectOne('http://localhost:8000/activation-metadata').flush(values);
  });

  it('requests report-only reconciliation through the backend', () => {
    service.runReconciliation().subscribe();
    const request = http.expectOne('http://localhost:8000/reconciliation/run');
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({});
    request.flush({ runId: 'run', mode: 'REPORT_ONLY', counts: {}, findings: [] });
  });

  it('uses trace and evidence endpoints without an operator token', () => {
    service.traceConfig().subscribe();
    service.setTraceCollection(false).subscribe();
    service.traceById('trace').subscribe();
    service.tracesForOrder('order').subscribe();
    service.exportReconciliation('run').subscribe();
    const requests = http.match(() => true);
    expect(requests.length).toBe(5);
    for (const request of requests) {
      expect(request.request.headers.has('X-OSS-Operator-Token')).toBe(false);
      request.flush(request.request.responseType === 'blob' ? new Blob() : {});
    }
  });

  it('submits NTN characteristics and maps the held state for the existing workflow view', () => {
    let status = '';
    service.createServiceOrder({
      partnerId: 'partner', externalId: 'reference', priority: '1',
      specificationId: 'spec', specificationName: 'Connectivity',
      imsi: '999990123456789', msisdn: '15551234567', imsiType: 'MNO_ROAMING',
      dataMode: 'NIDD', apnName: 'oss.iot.nidd', allowedRegions: ['US', 'CA'], qosTier: 'STANDARD',
      subscriberState: 'ACTIVE', roamingRoutes: ['S6a']
    }).subscribe(order => status = order.status);
    const request = http.expectOne(`${base}/serviceOrdering/v4/serviceOrder`);
    expect(request.request.headers.has('Idempotency-Key')).toBe(false);
    expect(request.request.headers.get('X-Correlation-ID')).toBeTruthy();
    expect(request.request.body).toEqual({
      externalId: 'reference', partnerId: 'partner', category: 'NTN_ACTIVATION', priority: '1',
      serviceOrderItem: [{ id: '1', action: 'add', service: {
        serviceSpecification: { id: 'spec', name: 'Connectivity' },
        serviceCharacteristic: [
          { name: 'imsi', value: '999990123456789' }, { name: 'msisdn', value: '15551234567' },
          { name: 'imsiType', value: 'MNO_ROAMING' }, { name: 'dataMode', value: 'NIDD' },
          { name: 'apnName', value: 'oss.iot.nidd' }, { name: 'allowedRegions', value: ['US', 'CA'] },
          { name: 'qosTier', value: 'STANDARD' }, { name: 'subscriberState', value: 'ACTIVE' },
          { name: 'roamingRoutes', value: ['S6a'] }
        ]
      } }]
    });
    request.flush({ id: 'order-1', partnerId: 'partner', externalId: 'reference', state: 'held',
      simulation: true, simulationScope: 'ntn-intent-simulation',
      correlationId: 'correlation', createdAt: 'now', updatedAt: 'now' });
    expect(status).toBe('manual_review');
  });

  it('serializes selected subscriber state and partner roaming routes', () => {
    service.createServiceOrder({
      partnerId: 'partner', externalId: 'reference', priority: '1',
      specificationId: 'spec', specificationName: 'Connectivity',
      imsi: '999990123456789', msisdn: '15551234567', imsiType: 'MNO_ROAMING',
      subscriberState: 'PARKED', roamingRoutes: ['S6a', 'SGd'],
      dataMode: 'NIDD', apnName: 'oss.iot.nidd', allowedRegions: ['US'], qosTier: 'STANDARD'
    }).subscribe();
    const request = http.expectOne(`${base}/serviceOrdering/v4/serviceOrder`);
    const characteristics = request.request.body.serviceOrderItem[0].service.serviceCharacteristic;
    expect(characteristics).toContainEqual({ name: 'subscriberState', value: 'PARKED' });
    expect(characteristics).toContainEqual({ name: 'roamingRoutes', value: ['S6a', 'SGd'] });
    request.flush({ id: 'order-1', partnerId: 'partner', externalId: 'reference', state: 'acknowledged',
      correlationId: 'correlation', createdAt: 'now', updatedAt: 'now' });
  });
});
