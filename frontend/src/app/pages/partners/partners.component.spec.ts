import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of, throwError } from 'rxjs';
import { vi } from 'vitest';
import { OrderService } from '../../services/order.service';
import { PartnersPageComponent } from './partners.component';

describe('PartnersPageComponent', () => {
  let service: { getPartners: ReturnType<typeof vi.fn> };

  beforeEach(async () => {
    service = {
      getPartners: vi.fn().mockReturnValue(
        of([{ partner_id: 'p-1', external_partner_id: 'partner-alpha', status: 'ACTIVE' }])
      )
    };
    await TestBed.configureTestingModule({
      imports: [PartnersPageComponent],
      providers: [provideRouter([]), { provide: OrderService, useValue: service }]
    }).compileComponents();
  });

  it('loads and stores active partners on init', () => {
    const fixture = TestBed.createComponent(PartnersPageComponent);
    fixture.detectChanges();
    expect(service.getPartners).toHaveBeenCalledTimes(1);
    expect(fixture.componentInstance.partners().length).toBe(1);
    expect(fixture.componentInstance.partners()[0].external_partner_id).toBe('partner-alpha');
  });

  it('shows error alert when loading partners fails', () => {
    service.getPartners.mockReturnValue(throwError(() => new Error('network')));
    const fixture = TestBed.createComponent(PartnersPageComponent);
    fixture.detectChanges();
    expect(fixture.componentInstance.error()).toContain('Unable to load partners');
  });
});
