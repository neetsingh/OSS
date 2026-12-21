import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { FormBuilder, FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { ActivatedRoute } from '@angular/router';
import { EMPTY, Subject, Subscription, catchError, exhaustMap, forkJoin, takeUntil, timer } from 'rxjs';
import { v4 as uuidv4 } from 'uuid';
import { ActivationMetadataValue, BulkActivationResult, hasCompleteSpecificationDefaults, OrderEvent, Partner, ServiceOrder, SpecificationDefaults } from '../../models';
import { LocalAuthService } from '../../services/local-auth.service';
import { OrderService } from '../../services/order.service';
import { TraceViewerComponent } from '../inventory/trace-viewer.component';
import { ACTIVATION_TIMELINE_STEPS, displayEventTier, displayServiceName } from './order-workflow';

@Component({
  selector: 'app-orders',
  standalone: true,
  imports: [CommonModule, ReactiveFormsModule, TraceViewerComponent],
  templateUrl: './orders.component.html',
  styleUrls: ['../assurance-demo/assurance-demo.component.css', './orders.component.css']
})
export class OrdersPageComponent implements OnInit, OnDestroy {
  private readonly fb = inject(FormBuilder);
  private readonly orderService = inject(OrderService);
  private readonly auth = inject(LocalAuthService, { optional: true });
  private readonly route = inject(ActivatedRoute, { optional: true });
  readonly canWriteOrders = computed(() => this.auth ? this.auth.hasPermission('orders:write') : true);
  readonly canDownloadTemplates = computed(() => this.auth ? this.auth.hasPermission('bulk:template') : true);
  private readonly destroy$ = new Subject<void>();
  private tracking?: Subscription;
  private defaultsAtSelection?: SpecificationDefaults;

  readonly steps = ACTIVATION_TIMELINE_STEPS;
  readonly tiers = ['ALL', 'API', 'DATABASE', 'RELAY', 'KAFKA', 'ORCHESTRATOR', 'activation_stub', 'INVENTORY', 'SIMULATION'];
  readonly displayEventTier = displayEventTier;
  readonly displayServiceName = displayServiceName;
  readonly activeTab = signal<'batch' | 'single'>('batch');
  readonly inspectedBatchOrder = signal<{ orderId: string; reference: string; batchId: string } | null>(null);
  readonly partners = signal<Partner[]>([]);
  readonly partnerError = signal('');
  readonly partnersLoading = signal(true);
  readonly metadata = signal<ActivationMetadataValue[]>([]);
  readonly metadataLoading = signal(true);
  readonly metadataError = signal('');
  readonly roamingError = signal('');
  readonly roamingRoutes = this.fb.nonNullable.group({
    S6a: false, N8: false, N12: false, N13: false,
    S8: false, N9: false,
    SGd: false, S6c: false, N20: false, N21: false,
    T6a: false, T6b: false, N29: false, N33: false
  });
  readonly defaultsNotice = signal('');
  readonly specificationSelection = new FormControl('', { nonNullable: true });
  readonly submitting = signal(false);
  readonly submitError = signal('');
  readonly bulkFile = signal<File | null>(null);
  readonly bulkImporting = signal(false);
  readonly bulkError = signal('');
  readonly bulkResult = signal<BulkActivationResult | null>(null);
  readonly sampleCount = signal(10);
  readonly sampleGenerating = signal(false);
  readonly batchLookupId = signal('');
  readonly batchLookupLoading = signal(false);
  readonly batchLookupMode = signal(false);
  readonly ntnStatus = signal('');
  readonly trackingError = signal('');
  readonly trackingOrderId = signal('');
  readonly order = signal<ServiceOrder | null>(null);
  readonly events = signal<OrderEvent[]>([]);
  readonly selectedStep = signal<number | null>(null);
  readonly logFilter = signal('ALL');
  readonly consoleErrors = signal<OrderEvent[]>([]);
  private errorSeq = 0;
  readonly lookup = new FormControl('', { nonNullable: true, validators: [
    Validators.required,
    Validators.pattern(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i)
  ] });
  readonly orderForm = this.fb.nonNullable.group({
    batchId: [this.newBatchId(), [Validators.required, Validators.pattern(/^SB\d{12}_\d{4}$/)]],
    partnerId: ['', Validators.required],
    clientOrderId: [this.newReference(), [Validators.required, Validators.maxLength(200), Validators.pattern(/.*\S.*/)]]
  });
  readonly ntnForm = this.fb.nonNullable.group({
    priority: ['1', [Validators.required, Validators.maxLength(200), Validators.pattern(/.*\S.*/)]],
    specificationId: ['NTN_IoT_Connectivity_CFS', [Validators.required, Validators.maxLength(200), Validators.pattern(/.*\S.*/)]],
    specificationName: ['NTN IoT Connectivity', Validators.maxLength(200)],
    imsi: ['', [Validators.required, Validators.pattern(/^[0-9]{5,15}$/)]],
    msisdn: ['', [Validators.required, Validators.pattern(/^\+?[1-9][0-9]{6,14}$/)]],
    imsiType: this.fb.nonNullable.control<'OSS_LOCAL' | 'MNO_ROAMING'>('OSS_LOCAL', Validators.required),
    subscriberState: this.fb.nonNullable.control<'ACTIVE' | 'PARKED'>('ACTIVE', Validators.required),
    dataMode: this.fb.nonNullable.control<'IP' | 'NIDD'>('NIDD', Validators.required),
    apnName: ['oss.iot.nidd', [Validators.required, Validators.maxLength(200), Validators.pattern(/.*\S.*/)]],
    allowedRegions: ['', [Validators.required, Validators.maxLength(200), Validators.pattern(/^\s*[^,\s]+(?:\s*,\s*[^,\s]+)*\s*$/)]],
    qosTier: ['STANDARD', [Validators.required, Validators.maxLength(200), Validators.pattern(/.*\S.*/)]]
  });
  readonly stepEvents = computed(() => this.steps.map(step =>
    this.events().find(event => step.codes.includes(event.code))
  ));
  readonly currentIndex = computed(() => {
    const chosen = this.selectedStep();
    if (chosen !== null) return chosen;
    const activationIndex = this.steps.findIndex(step => step.tier === 'activation_stub');
    if (['manual_review', 'failed'].includes(this.order()?.status || '') && !this.stepEvents()[activationIndex]) return activationIndex;
    const completed = this.stepEvents().map((event, index) => event ? index : -1);
    return Math.max(0, ...completed);
  });
  readonly currentStep = computed(() => this.steps[this.currentIndex()]);
  readonly currentEvidence = computed(() => this.stepEvents()[this.currentIndex()]);
  readonly observedCount = computed(() => this.stepEvents().filter(Boolean).length);
  readonly visibleEvents = computed(() => {
    const merged = [...this.events(), ...this.consoleErrors()].sort(
      (a, b) => new Date(a.occurred_at).getTime() - new Date(b.occurred_at).getTime()
    );
    const filtered = this.logFilter() === 'ALL'
      ? merged
      : merged.filter(event => displayEventTier(event.tier) === this.logFilter());
    return filtered.reverse();
  });
  readonly issues = computed(() => this.events().filter(event => event.level !== 'INFO').slice().reverse());

  ngOnInit(): void {
    const orderId = this.route?.snapshot.queryParamMap.get('orderId');
    if (orderId) {
      this.lookup.setValue(orderId);
      this.inspectOrder();
    }
    const product = this.route?.snapshot.queryParamMap.get('product');
    if (product && product.length <= 200 && /\S/.test(product)) {
      this.ntnForm.controls.specificationId.setValue(product);
      this.ntnForm.controls.specificationName.setValue('');
    }
    this.specificationSelection.setValue(this.ntnForm.controls.specificationId.value, { emitEvent: false });
    this.specificationSelection.valueChanges.pipe(takeUntil(this.destroy$)).subscribe(id => {
      if (id && id !== this.ntnForm.controls.specificationId.value) {
        this.ntnForm.controls.specificationId.setValue(id);
      }
    });
    this.ntnForm.controls.specificationId.valueChanges.pipe(takeUntil(this.destroy$)).subscribe(id => {
      this.specificationSelection.setValue(id, { emitEvent: false });
      this.defaultsAtSelection = this.currentDefaults();
      if (!this.ntnForm.controls.specificationName.dirty) {
        this.ntnForm.controls.specificationName.setValue(
          this.metadata().find(value => value.type_key === 'serviceSpecification' && value.code === id)?.label ?? ''
        );
      }
      if (!this.metadataLoading()) this.applySpecificationDefaults(true);
    });
    this.defaultsAtSelection = this.currentDefaults();
    this.loadMetadata();
    this.roamingRoutes.valueChanges.pipe(takeUntil(this.destroy$)).subscribe(() => this.roamingError.set(''));
    this.ntnForm.controls.imsiType.valueChanges.pipe(takeUntil(this.destroy$)).subscribe(() => this.roamingError.set(''));
    this.orderService.getPartners().pipe(takeUntil(this.destroy$)).subscribe({
      next: partners => {
        this.partners.set(partners);
        this.partnersLoading.set(false);
        const selected = this.route?.snapshot.queryParamMap.get('partner');
        if (partners.length) this.orderForm.controls.partnerId.setValue(
          partners.find(partner => partner.partner_id === selected)?.partner_id ?? partners[0].partner_id
        );
      },
      error: () => {
        this.partnersLoading.set(false);
        const msg = 'Cannot load active partners. Check the backend connection.';
        this.partnerError.set(msg);
        this.recordConsoleError('API', msg, 'partners');
      }
    });
  }

  loadMetadata(): void {
    this.metadataLoading.set(true);
    this.metadataError.set('');
    this.orderService.getActivationMetadata().pipe(takeUntil(this.destroy$)).subscribe({
      next: values => {
        this.metadata.set(values);
        const specification = values.find(value =>
          value.type_key === 'serviceSpecification' && value.code === this.ntnForm.controls.specificationId.value
        );
        if (specification && !this.ntnForm.controls.specificationName.dirty) {
          this.ntnForm.controls.specificationName.setValue(specification.label);
        }

        this.metadataLoading.set(false);
        this.applySpecificationDefaults(false);
      },
      error: () => {
        this.metadata.set([]);
        this.metadataLoading.set(false);
        const msg = 'Reference suggestions unavailable. You can still enter values manually.';
        this.metadataError.set(msg);
        this.recordConsoleError('API', msg, 'metadata');
      }
    });
  }

  metadataFor(type: string): ActivationMetadataValue[] {
    return this.metadata().filter(value => value.type_key === type);
  }

  isKnownSpecification(code: string): boolean {
    return this.metadata().some(value => value.type_key === 'serviceSpecification' && value.code === code);
  }

  metadataLabel(type: string, code: string, fallback: string): string {
    return this.metadata().find(value => value.type_key === type && value.code === code)?.label ?? fallback;
  }

  generateReference(): void {
    const control = this.orderForm.controls.clientOrderId;
    control.setValue(this.newReference());
    control.markAsDirty();
    control.markAsTouched();
  }

  generateIdentifier(type: 'imsi' | 'msisdn'): void {
    const digits = (BigInt(`0x${uuidv4().replaceAll('-', '')}`) % 1_000_000_000_000n)
      .toString().padStart(12, '0');
    const value = type === 'msisdn' ? `1555${digits.slice(5)}` : `99999${digits.slice(2)}`;
    const control = this.ntnForm.controls[type];
    control.setValue(value);
    control.markAsDirty();
    control.markAsTouched();
  }

  private currentDefaults(): SpecificationDefaults {
    const { qosTier, apnName, dataMode, priority } = this.ntnForm.getRawValue();
    return { qosTier, apnName, dataMode, priority };
  }

  private applySpecificationDefaults(replace: boolean): void {
    const id = this.ntnForm.controls.specificationId.value;
    const defaults = this.metadata().find(value =>
      value.type_key === 'serviceSpecification' && value.code === id
    )?.defaults;
    if (!hasCompleteSpecificationDefaults(defaults)) {
      this.defaultsNotice.set(id.trim() ? 'No complete defaults for this specification. Existing values were not changed; review them manually.' : '');
      return;
    }

    const snapshot = this.defaultsAtSelection ?? this.currentDefaults();
    let preserved = false;
    const controls = this.ntnForm.controls;
    if (replace || controls.qosTier.value === snapshot.qosTier) {
      controls.qosTier.setValue(defaults.qosTier);
      snapshot.qosTier = defaults.qosTier;
    } else preserved = true;
    if (replace || controls.apnName.value === snapshot.apnName) {
      controls.apnName.setValue(defaults.apnName);
      snapshot.apnName = defaults.apnName;
    } else preserved = true;
    if (replace || controls.dataMode.value === snapshot.dataMode) {
      controls.dataMode.setValue(defaults.dataMode);
      snapshot.dataMode = defaults.dataMode;
    } else preserved = true;
    if (replace || controls.priority.value === snapshot.priority) {
      controls.priority.setValue(defaults.priority);
      snapshot.priority = defaults.priority;
    } else preserved = true;
    this.defaultsAtSelection = snapshot;
    this.defaultsNotice.set(preserved
      ? 'Defaults applied to unchanged fields. Your edits were kept; review the values before submitting.'
      : 'Specification defaults applied. You can edit these values before submitting.');
  }

  formErrorMessage(): string {
    const errors: string[] = [];
    const order = this.orderForm.controls;
    const ntn = this.ntnForm.controls;
    if (order.partnerId.touched && order.partnerId.invalid) errors.push('Partner is required.');
    if (order.clientOrderId.touched && order.clientOrderId.invalid) errors.push('Client order reference is required.');
    if (ntn.specificationId.touched && ntn.specificationId.invalid) errors.push('Specification ID is required.');
    if (ntn.imsi.touched && ntn.imsi.invalid) errors.push('IMSI/SUPI must be 5–15 digits.');
    if (ntn.msisdn.touched && ntn.msisdn.invalid) {
      errors.push('MSISDN must be 7–15 digits (optional leading +, cannot start with 0).');
    }
    if (ntn.apnName.touched && ntn.apnName.invalid) errors.push('APN name is required.');
    if (ntn.allowedRegions.touched && ntn.allowedRegions.invalid) {
      errors.push('Allowed regions must be comma-separated non-empty values (e.g. US, CA, IN).');
    }
    if (ntn.qosTier.touched && ntn.qosTier.invalid) errors.push('QoS tier is required.');
    if (ntn.priority.touched && ntn.priority.invalid) errors.push('Priority is required.');
    return errors.length ? errors.join(' ') : 'Complete all required fields.';
  }

  applyRoutePreset(preset: '4g-std' | '4g-iot' | '5g-std' | '5g-iot' | 'dual' | 'all-4g' | 'all-5g' | 'clear'): void {
    const map: Record<typeof preset, (keyof ReturnType<typeof this.roamingRoutes.getRawValue>)[]> = {
      '4g-std': ['S6a', 'S8', 'SGd'],
      '4g-iot': ['S6a', 'SGd', 'T6a', 'T6b'],
      '5g-std': ['N8', 'N12', 'N13', 'N9', 'N20', 'N21'],
      '5g-iot': ['N8', 'N12', 'N20', 'N29', 'N33'],
      'dual': ['S6a', 'S8', 'SGd', 'N8', 'N12', 'N13', 'N9', 'N20', 'N21'],
      'all-4g': ['S6a', 'S8', 'SGd', 'S6c', 'T6a', 'T6b'],
      'all-5g': ['N8', 'N12', 'N13', 'N9', 'N20', 'N21', 'N29', 'N33'],
      'clear': []
    };
    if (preset === 'clear') {
      this.roamingRoutes.reset();
    } else {
      const current = { ...this.roamingRoutes.getRawValue() };
      const allSelected = map[preset].every(route => current[route]);
      for (const route of map[preset]) current[route] = !allSelected;
      this.roamingRoutes.setValue(current);
    }
    this.roamingError.set('');
  }

  submitNtn(): void {
    this.ntnForm.markAllAsTouched();
    this.orderForm.controls.partnerId.markAsTouched();
    this.orderForm.controls.clientOrderId.markAsTouched();
    if (this.ntnForm.invalid || this.orderForm.controls.partnerId.invalid ||
        this.orderForm.controls.clientOrderId.invalid || this.submitting()) return;
    const { subscriberState, ...form } = this.ntnForm.getRawValue();
    const selectedRoutes = this.roamingRoutes.getRawValue();
    const routes = (Object.keys(selectedRoutes) as (keyof typeof selectedRoutes)[])
      .filter(route => selectedRoutes[route]);
    if (form.imsiType === 'MNO_ROAMING' && !routes.length) {
      this.roamingError.set('Select at least one required roaming route.');
      return;
    }
    this.submitting.set(true);
    this.submitError.set('');
    this.ntnStatus.set('');
    this.orderService.createServiceOrder({
      ...form,
      batchId: this.orderForm.controls.batchId.value,
      partnerId: this.orderForm.controls.partnerId.value,
      externalId: this.orderForm.controls.clientOrderId.value,
      allowedRegions: form.allowedRegions.split(',').map(region => region.trim()),
      subscriberState,
      ...(form.imsiType === 'MNO_ROAMING' ? { roamingRoutes: routes } : {})
    }).pipe(takeUntil(this.destroy$)).subscribe({
      next: order => {
        this.submitting.set(false);
        this.watchOrder(order.order_id, order);
        this.resetNtnForm();
        const batchSuffix = order.batch_id ? ` · Batch ${order.batch_id}` : '';
        this.ntnStatus.set(`Order ${order.order_id}${batchSuffix}: ${order.status} (simulated workflow).`);
      },
      error: error => {
        this.submitting.set(false);
        const msg = this.errorText(error, 'NTN order submission failed. Check the backend and retry.');
        this.submitError.set(msg);
        this.recordConsoleError('API', msg, 'serviceOrder.submit');
      }
    });
  }

  resetNtnForm(): void {
    this.ntnForm.reset();
    this.roamingRoutes.reset();
    this.roamingError.set('');
    this.defaultsAtSelection = this.currentDefaults();
    if (!this.metadataLoading()) this.applySpecificationDefaults(true);
    this.orderForm.controls.batchId.reset(this.newBatchId());
    this.orderForm.controls.clientOrderId.reset(this.newReference());
    this.orderForm.controls.partnerId.markAsUntouched();
    this.submitError.set('');
    this.ntnStatus.set('');
  }

  downloadBulkTemplate(): void {
    this.bulkError.set('');
    this.orderService.downloadActivationTemplate().pipe(takeUntil(this.destroy$)).subscribe({
      next: blob => this.triggerDownload(blob, 'activation-orders-template.xlsx'),
      error: () => this.bulkError.set('Unable to download the template. Check your connection and try again.')
    });
  }

  updateSampleCount(value: string): void {
    const parsed = Number.parseInt(value, 10);
    if (Number.isFinite(parsed)) {
      this.sampleCount.set(Math.min(500, Math.max(1, parsed)));
    }
  }

  generateSampleOrders(): void {
    const count = this.sampleCount();
    if (!Number.isInteger(count) || count < 1 || count > 500) {
      this.bulkError.set('Enter a number of devices between 1 and 500.');
      return;
    }
    if (this.sampleGenerating()) return;
    this.sampleGenerating.set(true);
    this.bulkError.set('');
    const partnerId = this.orderForm.controls.partnerId.value || undefined;
    this.orderService.downloadSampleOrders(count, partnerId).pipe(takeUntil(this.destroy$)).subscribe({
      next: response => {
        this.sampleGenerating.set(false);
        const blob = response.body;
        if (!blob) return;
        const disposition = response.headers.get('Content-Disposition') ?? '';
        const match = /filename="?([^";]+)"?/i.exec(disposition);
        const filename = match?.[1] ?? `activation-orders-sample-${count}.xlsx`;
        this.triggerDownload(blob, filename);
      },
      error: error => {
        this.sampleGenerating.set(false);
        this.bulkError.set(this.errorText(error, 'Unable to generate sample Excel data. Check that an active partner exists and retry.'));
      }
    });
  }

  private triggerDownload(blob: Blob, filename: string): void {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.click();
    URL.revokeObjectURL(url);
  }

  selectBulkFile(event: Event): void {
    const input = event.target as HTMLInputElement;
    this.bulkFile.set(input.files?.[0] ?? null);
    this.bulkError.set('');
    this.bulkResult.set(null);
  }

  importBulkOrders(): void {
    const file = this.bulkFile();
    if (!file) {
      this.bulkError.set('Choose a filled .xlsx template before importing.');
      return;
    }
    if (!file.name.toLowerCase().endsWith('.xlsx') || file.size > 2 * 1024 * 1024) {
      this.bulkError.set('Choose an .xlsx file no larger than 2 MB.');
      return;
    }
    if (this.bulkImporting()) return;
    this.bulkImporting.set(true);
    this.bulkError.set('');
    this.bulkResult.set(null);
    this.orderService.importActivationOrders(file).pipe(takeUntil(this.destroy$)).subscribe({
      next: result => {
        this.bulkImporting.set(false);
        this.batchLookupMode.set(false);
        this.bulkResult.set(result);
        this.inspectedBatchOrder.set(null);
      },
      error: error => {
        this.bulkImporting.set(false);
        const detail = this.errorText(error, 'The import could not be completed.');
        const msg = `${detail} Some rows may already have been accepted; retry with the same references.`;
        this.bulkError.set(msg);
        this.recordConsoleError('API', msg, 'bulk.import');
      }
    });
  }

  inspectOrder(): void {
    this.lookup.markAsTouched();
    if (this.lookup.invalid) return;
    this.watchOrder(this.lookup.value.trim());
  }

  watchOrder(orderId: string, initialOrder: ServiceOrder | null = null): void {
    this.tracking?.unsubscribe();
    this.trackingOrderId.set(orderId);
    this.order.set(initialOrder);
    this.events.set([]);
    this.trackingError.set('');
    this.selectedStep.set(null);
    this.logFilter.set('ALL');
    this.tracking = timer(0, 2000).pipe(
      exhaustMap(() => forkJoin({
        order: this.orderService.getOrder(orderId),
        events: this.orderService.getEvents(orderId)
      }).pipe(catchError(error => {
        const msg = this.errorText(error, 'Unable to refresh this order. Retrying.');
        this.trackingError.set(msg);
        this.recordConsoleError('API', msg, 'order.poll');
        return EMPTY;
      }))),
      takeUntil(this.destroy$)
    ).subscribe(({ order, events }) => {
      this.order.set(order);
      this.events.set(events);
      this.trackingError.set('');
    });
  }

  stepState(index: number): string {
    if (this.steps[index].tier === 'PREPARE') return 'Form step';
    if (this.steps[index].tier === 'activation_stub' && ['manual_review', 'failed'].includes(this.order()?.status || '') && !this.stepEvents()[index]) return 'Needs review';
    return this.stepEvents()[index] ? 'Observed' : 'Waiting';
  }

  loadBatchById(): void {
    const batchId = this.batchLookupId().trim();
    if (!batchId) {
      this.bulkError.set('Enter a Batch ID (e.g. MB202612200751_0201 or SB...) to load its orders.');
      return;
    }
    if (this.batchLookupLoading()) return;
    this.batchLookupLoading.set(true);
    this.bulkError.set('');
    this.inspectedBatchOrder.set(null);
    this.orderService.listOrdersByBatch(batchId).pipe(takeUntil(this.destroy$)).subscribe({
      next: page => {
        this.batchLookupLoading.set(false);
        if (!page.orders.length) {
          this.bulkResult.set(null);
          this.batchLookupMode.set(false);
          this.bulkError.set(`No orders found for Batch ID ${batchId}.`);
          return;
        }
        this.batchLookupMode.set(true);
        const rows = page.orders.map((order, idx) => ({
          row: idx + 1,
          reference: order.partner_order_ref,
          status: (order.status === 'failed' || order.status === 'manual_review' ? 'rejected' : 'accepted') as 'accepted' | 'rejected',
          created: true,
          batchId: order.batch_id || batchId,
          orderId: order.order_id,
          message: `Status: ${order.status}${order.configuration_state ? ' · Config: ' + order.configuration_state : ''}${order.device_ref ? ' · Device: ' + order.device_ref : ''}`
        }));
        const completed = page.orders.filter(o => o.status === 'completed').length;
        const failed = page.orders.filter(o => o.status === 'failed' || o.status === 'manual_review').length;
        this.bulkResult.set({
          batchId,
          accepted: completed,
          created: page.orders.length,
          replayed: 0,
          rejected: failed,
          results: rows
        });
      },
      error: error => {
        this.batchLookupLoading.set(false);
        this.bulkError.set(this.errorText(error, `Unable to load orders for Batch ID ${batchId}.`));
      }
    });
  }

  clearBatchLookup(): void {
    this.batchLookupId.set('');
    this.batchLookupMode.set(false);
    this.bulkResult.set(null);
    this.bulkError.set('');
    this.inspectedBatchOrder.set(null);
  }

  inspectBatchOrder(row: { orderId?: string; reference: string; batchId?: string | null }, fallbackBatchId?: string | null): void {
    if (!row.orderId) return;
    this.inspectedBatchOrder.set({
      orderId: row.orderId,
      reference: row.reference || 'Not provided',
      batchId: row.batchId || fallbackBatchId || '—'
    });
    this.watchOrder(row.orderId);
  }

  closeBatchDrawer(): void {
    this.inspectedBatchOrder.set(null);
  }

  selectTab(tab: 'batch' | 'single'): void {
    this.activeTab.set(tab);
  }

  navigateTabs(event: KeyboardEvent): void {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    event.preventDefault();
    const next = this.activeTab() === 'batch' ? 'single' : 'batch';
    this.activeTab.set(next);
    document.getElementById(`tab-${next}`)?.focus();
  }

  selectStep(index: number): void {
    this.selectedStep.set(index);
  }

  private recordConsoleError(tier: string, message: string, source: string): void {
    this.errorSeq += 1;
    const entry: OrderEvent = {
      event_id: -this.errorSeq,
      tier,
      level: 'ERROR',
      code: 'CLIENT_ERROR',
      message,
      occurred_at: new Date().toISOString(),
      trace_id: null,
      source_service: 'ui-console',
      source_instance: source
    };
    this.consoleErrors.update(list => [...list.slice(-49), entry]);
  }

  generateBatchId(): void {
    this.orderForm.controls.batchId.setValue(this.newBatchId());
    this.orderForm.controls.batchId.markAsDirty();
  }

  private newBatchId(): string {
    const now = new Date();
    const pad = (n: number, len = 2) => String(n).padStart(len, '0');
    const stamp = `${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}${pad(now.getUTCHours())}${pad(now.getUTCMinutes())}`;
    const rand = pad(Math.floor(Math.random() * 10000), 4);
    return `SB${stamp}_${rand}`;
  }

  private newReference(): string {
    return `ORD-${uuidv4().slice(0, 8)}`;
  }

  private errorText(error: unknown, fallback: string): string {
    if (error instanceof HttpErrorResponse && typeof error.error?.detail === 'string') return error.error.detail;
    if (error instanceof HttpErrorResponse && typeof error.error?.detail?.message === 'string') return error.error.detail.message;
    if (error instanceof HttpErrorResponse && Array.isArray(error.error?.errors) &&
        typeof error.error.errors[0]?.msg === 'string') return `Invalid request: ${error.error.errors[0].msg}`;
    return fallback;
  }

  ngOnDestroy(): void {
    this.tracking?.unsubscribe();
    this.destroy$.next();
    this.destroy$.complete();
  }
}
