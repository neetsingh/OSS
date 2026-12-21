import { Injectable } from '@angular/core';
import { HttpClient, HttpResponse } from '@angular/common/http';
import { Observable, map } from 'rxjs';
import { v4 as uuidv4 } from 'uuid';
import { ActivationMetadataValue, BulkActivationResult, InventoryFilters, NtnActivationInput, OrderCursor, OrderEvent, OrderPage, Partner, ReconciliationConfig, ReconciliationCursor, ReconciliationHistoryPage, ReconciliationReport, ServiceOrder, ServiceInstance, TmfNtnOrder, TmfService, TraceCollectionConfig, TraceRecord } from '../models';

@Injectable({
  providedIn: 'root'
})
export class OrderService {
  private apiUrl = 'http://localhost:8000';

  constructor(private http: HttpClient) { }

  createServiceOrder(input: NtnActivationInput): Observable<ServiceOrder> {
    const states: Record<TmfNtnOrder['state'], ServiceOrder['status']> = {
      acknowledged: 'accepted', inProgress: 'processing', completed: 'completed',
      failed: 'failed', held: 'manual_review'
    };
    return this.http.post<TmfNtnOrder>(`${this.apiUrl}/tmf-api/serviceOrdering/v4/serviceOrder`, {
      ...(input.batchId ? { batchId: input.batchId } : {}),
      externalId: input.externalId,
      partnerId: input.partnerId,
      category: 'NTN_ACTIVATION',
      priority: input.priority,
      serviceOrderItem: [{
        id: '1',
        action: 'add',
        service: {
          serviceSpecification: {
            id: input.specificationId,
            ...(input.specificationName.trim() ? { name: input.specificationName } : {})
          },
          serviceCharacteristic: [
            { name: 'imsi', value: input.imsi },
            { name: 'msisdn', value: input.msisdn },
            { name: 'imsiType', value: input.imsiType },
            { name: 'dataMode', value: input.dataMode },
            { name: 'apnName', value: input.apnName },
            { name: 'allowedRegions', value: input.allowedRegions },
            { name: 'qosTier', value: input.qosTier },
            { name: 'subscriberState', value: input.subscriberState },
            ...(input.roamingRoutes ? [{ name: 'roamingRoutes', value: input.roamingRoutes }] : [])
          ]
        }
      }]
    }, {
      headers: { 'X-Correlation-ID': uuidv4() }
    }).pipe(map(order => ({
      order_id: order.id, partner_id: order.partnerId, partner_order_ref: order.externalId,
      batch_id: order.batchId ?? null,
      status: states[order.state], service_id: null, created_at: order.createdAt, updated_at: order.updatedAt,
      correlation_id: order.correlationId
    })));
  }

  downloadActivationTemplate(): Observable<Blob> {
    return this.http.get(`${this.apiUrl}/activation-orders/bulk/template`, { responseType: 'blob' });
  }

  downloadSampleOrders(count: number, partnerId?: string): Observable<HttpResponse<Blob>> {
    const params: Record<string, string> = { count: String(count) };
    if (partnerId?.trim()) {
      params['partner_id'] = partnerId.trim();
    }
    return this.http.get(`${this.apiUrl}/activation-orders/bulk/sample`, { params, responseType: 'blob', observe: 'response' });
  }

  importActivationOrders(file: File): Observable<BulkActivationResult> {
    return this.http.post<BulkActivationResult>(`${this.apiUrl}/activation-orders/bulk/import`, file, {
      headers: { 'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }
    });
  }

  getOrder(orderId: string): Observable<ServiceOrder> {
    return this.http.get<ServiceOrder>(`${this.apiUrl}/service-orders/${orderId}`);
  }

  listOrders(cursor: OrderCursor | null = null, status: string = ''): Observable<OrderPage> {
    const params: Record<string, string> = { limit: '20' };
    if (status && status !== 'all') {
      params['status'] = status;
    }
    if (cursor) {
      params['before_created_at'] = cursor.created_at;
      params['before_order_id'] = cursor.order_id;
    }
    return this.http.get<OrderPage>(`${this.apiUrl}/service-orders`, { params });
  }

  listOrdersByBatch(batchId: string): Observable<OrderPage> {
    return this.http.get<OrderPage>(`${this.apiUrl}/service-orders`, {
      params: { batch_id: batchId.trim(), limit: '500' }
    });
  }

  exportOrdersCsv(startAt: string, endAt: string): Observable<Blob> {
    return this.http.get(`${this.apiUrl}/service-orders/export`, {
      params: { start_at: startAt, end_at: endAt },
      responseType: 'blob'
    });
  }

  getEvents(orderId: string): Observable<OrderEvent[]> {
    return this.http.get<OrderEvent[]>(`${this.apiUrl}/service-orders/${orderId}/events`);
  }

  getPartners(): Observable<Partner[]> {
    return this.http.get<Partner[]>(`${this.apiUrl}/partners`);
  }

  getActivationMetadata(): Observable<ActivationMetadataValue[]> {
    return this.http.get<ActivationMetadataValue[]>(`${this.apiUrl}/activation-metadata`);
  }

  reconciliationHistory(cursor: ReconciliationCursor | null = null, onlyFixed = true): Observable<ReconciliationHistoryPage> {
    const params: Record<string, string> = {};
    if (onlyFixed) params['only_fixed'] = 'true';
    if (cursor) {
      params['before_requested_at'] = cursor.requested_at;
      params['before_run_id'] = cursor.run_id;
    }
    return this.http.get<ReconciliationHistoryPage>(`${this.apiUrl}/reconciliation/history`, { params });
  }

  reconciliationConfig(): Observable<ReconciliationConfig> {
    return this.http.get<ReconciliationConfig>(`${this.apiUrl}/reconciliation/config`);
  }

  runReconciliation(mode: 'REPORT_ONLY' | 'AUTO_FIX' = 'REPORT_ONLY'): Observable<ReconciliationReport> {
    const params: Record<string, string> = mode === 'AUTO_FIX' ? { mode } : {};
    return this.http.post<ReconciliationReport>(`${this.apiUrl}/reconciliation/run`, {}, { params });
  }

  exportReconciliation(runId: string): Observable<Blob> {
    return this.http.get(`${this.apiUrl}/reconciliation/history/${encodeURIComponent(runId)}/export`, {
      responseType: 'blob'
    });
  }

  exportReconciliationRange(startAt: string, endAt: string): Observable<Blob> {
    return this.http.get(`${this.apiUrl}/reconciliation/history/export`, {
      params: { start_at: startAt, end_at: endAt },
      responseType: 'blob'
    });
  }

  traceConfig(): Observable<TraceCollectionConfig> {
    return this.http.get<TraceCollectionConfig>(`${this.apiUrl}/tracing/config`);
  }

  setTraceCollection(enabled: boolean): Observable<TraceCollectionConfig> {
    return this.http.put<TraceCollectionConfig>(`${this.apiUrl}/tracing/config`, { enabled });
  }

  traceById(traceId: string): Observable<TraceRecord> {
    return this.http.get<TraceRecord>(`${this.apiUrl}/tracing/traces/${encodeURIComponent(traceId)}`);
  }

  tracesForOrder(orderId: string): Observable<{ order_id: string; traces: TraceRecord[] }> {
    return this.http.get<{ order_id: string; traces: TraceRecord[] }>(`${this.apiUrl}/tracing/orders/${encodeURIComponent(orderId)}`);
  }

  listTmfServices(filters: InventoryFilters): Observable<TmfService[]> {
    const params: Record<string, string> = {};
    for (const [key, value] of Object.entries(filters)) {
      if (value.trim()) params[key] = value.trim();
    }
    return this.http.get<TmfService[]>(`${this.apiUrl}/tmf-api/serviceInventory/v4/service`, { params });
  }

  listServices(partnerId: string): Observable<{ services: ServiceInstance[]; count: number }> {
    return this.http.get<{ services: ServiceInstance[]; count: number }>(`${this.apiUrl}/services`, {
      params: { partner_id: partnerId }
    });
  }

  healthCheck(): Observable<any> {
    return this.http.get(`${this.apiUrl}/health`);
  }
}
