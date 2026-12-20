import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Subject, of } from 'rxjs';
import { describe, expect, it, vi } from 'vitest';
import { ActivationMetadataValue } from '../../models';
import { OrderService } from '../../services/order.service';
import { CatalogPageComponent } from './catalog.component';

describe('catalog reference values', () => {
  it('shows service specifications and QoS tiers from metadata', () => {
    const metadata: ActivationMetadataValue[] = [
      { type_key: 'serviceSpecification', code: 'CUSTOM_SPEC', label: 'Custom service', is_illustrative: false,
        description: 'Connectivity for custom devices.',
        defaults: { qosTier: 'PRIORITY', apnName: 'example.apn', dataMode: 'IP', priority: '2' } },
      { type_key: 'serviceSpecification', code: 'NO_DESCRIPTION', label: 'Undefined service', is_illustrative: false,
        defaults: { qosTier: 'STANDARD' } },
      { type_key: 'qosTier', code: 'PRIORITY', label: 'Priority', is_illustrative: true },
      { type_key: 'region', code: 'US', label: 'United States', is_illustrative: true }
    ];
    TestBed.configureTestingModule({
      imports: [CatalogPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: { getActivationMetadata: () => of(metadata) } }]
    });
    const fixture = TestBed.createComponent(CatalogPageComponent);
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('Custom service');
    expect(fixture.nativeElement.textContent).toContain('Connectivity for custom devices.');
    expect(fixture.nativeElement.textContent).toContain('No service definition available.');
    expect(fixture.nativeElement.textContent).toContain('PRIORITY');
    expect(fixture.nativeElement.textContent).not.toContain('United States');
    const rows: NodeListOf<HTMLTableRowElement> = fixture.nativeElement.querySelectorAll('.spec-table tbody tr');
    expect(rows).toHaveLength(2);
    expect(Array.from(rows[0].cells).slice(1, 5).map(cell => cell.textContent?.trim()))
      .toEqual(['PRIORITY', 'IP', 'example.apn', '2']);
    expect(rows[0].textContent).not.toContain('will not be applied');
    expect(rows[1].textContent).toContain('Not configured');
    expect(rows[1].textContent).toContain('defaults will not be applied');
    const link: HTMLAnchorElement = fixture.nativeElement.querySelector('a');
    expect(link.getAttribute('href')).toContain('product=CUSTOM_SPEC');
    expect(link.getAttribute('aria-label')).toBe('Create order for Custom service');
    expect(rows[0].querySelector('.description')?.textContent).toContain('Connectivity for custom devices.');
    expect(rows[1].querySelector('.description')?.textContent).toContain('No service definition available.');
    expect(fixture.nativeElement.querySelector('.qos-table tbody tr').textContent).toContain('Illustrative');
    fixture.destroy();
  });

  it('shows loading, failure and retry states, including empty results', () => {
    const pending = new Subject<ActivationMetadataValue[]>();
    const getActivationMetadata = vi.fn()
      .mockReturnValueOnce(pending)
      .mockReturnValueOnce(of([]));
    TestBed.configureTestingModule({
      imports: [CatalogPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: { getActivationMetadata } }]
    });
    const fixture = TestBed.createComponent(CatalogPageComponent);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Loading catalog');
    pending.error(new Error('unavailable'));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role=alert]').textContent).toContain('Unable to load');
    fixture.nativeElement.querySelector('button').click();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('No active service specifications');
    expect(fixture.nativeElement.textContent).toContain('No active QoS tiers');
    fixture.destroy();
  });
});
