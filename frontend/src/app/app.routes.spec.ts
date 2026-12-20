import { signal, Type } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { Router, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { EMPTY, Subject, of, tap } from 'rxjs';
import { ActivationMetadataValue } from './models';
import { routes } from './app.routes';
import { OrdersPageComponent } from './pages/orders/orders.component';
import { OrderHistoryPageComponent } from './pages/order-history/order-history.component';
import { OssDriftComponent } from './pages/drift-lab/oss-drift.component';
import { OrderService } from './services/order.service';
import { LocalAuthService } from './services/local-auth.service';
import { LoginComponent } from './pages/login/login.component';

const traceConfig = () => of({ enabled: false, updated_at: '2026-01-01' });
const authState = signal<'signedIn' | 'signedOut' | 'checking' | 'unavailable'>('signedIn');

async function navigatePage<T>(harness: RouterTestingHarness, url: string, type: Type<T>): Promise<T> {
  await harness.navigateByUrl(url);
  return harness.routeDebugElement!.query(By.directive(type)).componentInstance as T;
}

describe('application routes', () => {
  beforeEach(() => {
    authState.set('signedIn');
    TestBed.configureTestingModule({
      providers: [
        provideRouter(routes),
        { provide: LocalAuthService, useValue: { state: authState } },
        { provide: OrderService, useValue: { getPartners: () => of([]), getActivationMetadata: () => of([]),
          getOrder: () => EMPTY, getEvents: () => EMPTY, traceConfig } }
      ]
    });
  });

  it('redirects the root URL to the orders page', async () => {
    const harness = await RouterTestingHarness.create();
    await navigatePage(harness, '/', OrdersPageComponent);
    expect(TestBed.inject(Router).url).toBe('/orders');
  });

  it('keeps the catalog available by its direct URL', async () => {
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/catalog');
    expect(TestBed.inject(Router).url).toBe('/catalog');
    expect(harness.routeNativeElement?.textContent).toContain('Service specifications');
  });

  it('prefills the NTN specification when opening the order lab from the catalog', async () => {
    const harness = await RouterTestingHarness.create();
    const component = await navigatePage(harness, '/orders?product=OSS_PRO', OrdersPageComponent);
    expect(component.ntnForm.controls.specificationId.value).toBe('OSS_PRO');
    expect(component.ntnForm.controls.specificationName.value).toBe('');
  });

  it('opens a metadata-backed catalog item in the order lab and fills its label', async () => {
    const values: ActivationMetadataValue[] = [
      { type_key: 'serviceSpecification', code: 'NTN_D2D_Connectivity_CFS', label: 'NTN D2D Connectivity', is_illustrative: true,
        defaults: { qosTier: 'PRIORITY', apnName: 'oss.d2d.ip', dataMode: 'IP', priority: '2' } }
    ];
    TestBed.overrideProvider(OrderService, {
      useValue: { getPartners: () => of([]), getActivationMetadata: () => of(values), traceConfig }
    });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/catalog');
    const template = harness.routeNativeElement?.querySelector('.spec-table tbody tr')?.textContent ?? '';
    expect(template).toContain('PRIORITY');
    expect(template).toContain('oss.d2d.ip');
    expect(template).toContain('IP');
    expect(template).toContain('2');
    const href = harness.routeNativeElement?.querySelector('.spec-table tbody a')?.getAttribute('href');
    expect(href).toBeTruthy();
    const component = await navigatePage(harness, href!, OrdersPageComponent);
    expect(component.ntnForm.controls.specificationId.value).toBe('NTN_D2D_Connectivity_CFS');
    expect((harness.routeNativeElement?.querySelector('#ntn-spec-selection') as HTMLSelectElement).value)
      .toBe('NTN_D2D_Connectivity_CFS');
    expect(component.ntnForm.controls.specificationName.value).toBe('NTN D2D Connectivity');
    expect(component.ntnForm.getRawValue()).toEqual(expect.objectContaining({
      qosTier: 'PRIORITY', apnName: 'oss.d2d.ip', dataMode: 'IP', priority: '2'
    }));
  });

  it('does not overwrite an edited specification name when metadata arrives late', async () => {
    const metadata = new Subject<ActivationMetadataValue[]>();
    TestBed.overrideProvider(OrderService, {
      useValue: { getPartners: () => of([]), getActivationMetadata: () => metadata, traceConfig }
    });
    const harness = await RouterTestingHarness.create();
    const component = await navigatePage(harness, '/orders?product=CUSTOM_SPEC', OrdersPageComponent);
    component.ntnForm.controls.specificationName.setValue('My name');
    component.ntnForm.controls.specificationName.markAsDirty();
    metadata.next([{ type_key: 'serviceSpecification', code: 'CUSTOM_SPEC', label: 'Suggested name', is_illustrative: false }]);
    expect(component.ntnForm.controls.specificationId.value).toBe('CUSTOM_SPEC');
    expect(component.ntnForm.controls.specificationName.value).toBe('My name');
  });

  it('fills a catalog specification name when metadata arrives late', async () => {
    const metadata = new Subject<ActivationMetadataValue[]>();
    TestBed.overrideProvider(OrderService, {
      useValue: { getPartners: () => of([]), getActivationMetadata: () => metadata, traceConfig }
    });
    const harness = await RouterTestingHarness.create();
    const component = await navigatePage(harness, '/orders?product=CUSTOM_SPEC', OrdersPageComponent);
    expect(component.ntnForm.controls.specificationName.value).toBe('');
    metadata.next([{ type_key: 'serviceSpecification', code: 'CUSTOM_SPEC', label: 'Suggested name', is_illustrative: false }]);
    expect(component.ntnForm.controls.specificationName.value).toBe('Suggested name');
  });

  it('opens order history at its own URL', async () => {
    TestBed.overrideProvider(OrderService, { useValue: { listOrders: () => of({ orders: [], next_cursor: null }) } });
    const harness = await RouterTestingHarness.create();
    await navigatePage(harness, '/order-history', OrderHistoryPageComponent);
    expect(harness.routeNativeElement?.textContent).toContain('Order history');
  });

  it('keeps the debug layout for legacy user-view links', async () => {
    const harness = await RouterTestingHarness.create();
    await navigatePage(harness, '/orders?view=user&product=OSS_PRO', OrdersPageComponent);
    expect(harness.routeNativeElement?.querySelector('.sequence')).toBeTruthy();
    expect(harness.routeNativeElement?.querySelector('.log-console')).toBeTruthy();
    expect(harness.routeNativeElement?.querySelector('.view-switch')).toBeNull();
    expect((harness.routeNativeElement?.querySelector('#ntn-spec') as HTMLInputElement).value).toBe('OSS_PRO');
  });

  it('opens drift lab separately from order lab', async () => {
    const harness = await RouterTestingHarness.create();
    await navigatePage(harness, '/drift-lab', OssDriftComponent);
    expect(harness.routeNativeElement?.textContent).toContain('Timeline');
    await navigatePage(harness, '/orders', OrdersPageComponent);
    expect(harness.routeNativeElement?.textContent).not.toContain('Run a drift case');
  });

  it('validates order IDs before opening an order from a link', async () => {
    const harness = await RouterTestingHarness.create();
    const id = '12345678-1234-1234-1234-123456789abc';
    const component = await navigatePage(harness, `/orders?orderId=${id}`, OrdersPageComponent);
    expect(component.trackingOrderId()).toBe(id);
    await harness.navigateByUrl('/catalog');
    const invalid = await navigatePage(harness, '/orders?orderId=not-a-uuid', OrdersPageComponent);
    expect(invalid.trackingOrderId()).toBe('');
    expect(invalid.lookup.invalid).toBe(true);
    expect(invalid.lookup.touched).toBe(true);
  });

  it('redirects signed-out deep links to login with their destination intact', async () => {
    authState.set('signedOut');
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/orders?product=OSS_PRO#main-content', LoginComponent);
    const router = TestBed.inject(Router);
    expect(router.parseUrl(router.url).queryParams['returnUrl']).toBe('/orders?product=OSS_PRO#main-content');
  });

  it('returns to the requested deep link after signing in', async () => {
    authState.set('signedOut');
    TestBed.overrideProvider(LocalAuthService, {
      useValue: { state: authState, login: () => of({}).pipe(tap(() => authState.set('signedIn'))) }
    });
    const harness = await RouterTestingHarness.create();
    const login = await harness.navigateByUrl('/orders?product=OSS_PRO#main-content', LoginComponent);
    login.username = 'operator';
    login.password = 'password';
    login.submit();
    await harness.fixture.whenStable();
    expect(TestBed.inject(Router).url).toBe('/orders?product=OSS_PRO#main-content');
    expect(harness.routeNativeElement?.querySelector('#ntn-spec')).toBeTruthy();
  });

  it('does not navigate to an external return URL after sign-in', async () => {
    authState.set('signedOut');
    TestBed.overrideProvider(LocalAuthService, {
      useValue: { state: authState, login: () => of({}).pipe(tap(() => authState.set('signedIn'))) }
    });
    const harness = await RouterTestingHarness.create();
    const login = await harness.navigateByUrl('/login?returnUrl=%2F%2Fexample.invalid', LoginComponent);
    login.username = 'operator';
    login.password = 'password';
    login.submit();
    await harness.fixture.whenStable();
    expect(TestBed.inject(Router).url).toBe('/orders');
  });

  it('renders a not-found page for unknown signed-in routes', async () => {
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl('/not-a-page');
    expect(harness.routeNativeElement?.textContent).toContain('Page not found');
  });
});
