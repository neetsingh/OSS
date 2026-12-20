import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { of, throwError } from 'rxjs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { OrderService } from '../../services/order.service';
import { TraceControlComponent } from './trace-control.component';

describe('trace collection control', () => {
  afterEach(() => TestBed.resetTestingModule());

  it('loads status and changes the global collector setting', () => {
    const service = {
      traceConfig: vi.fn().mockReturnValue(of({ enabled: true, updated_at: '2026-01-01' })),
      setTraceCollection: vi.fn().mockReturnValue(of({ enabled: false, updated_at: '2026-01-01' }))
    };
    TestBed.configureTestingModule({ imports: [TraceControlComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceControlComponent);
    fixture.detectChanges();
    const toggle: HTMLButtonElement = fixture.nativeElement.querySelector('[role=switch]');
    expect(service.traceConfig).toHaveBeenCalledTimes(1);
    expect(toggle.getAttribute('aria-checked')).toBe('true');
    toggle.click();
    fixture.detectChanges();
    expect(service.setTraceCollection).toHaveBeenCalledWith(false);
    expect(toggle.getAttribute('aria-checked')).toBe('false');
    expect(toggle.textContent?.trim()).toBe('Off');
    expect(fixture.nativeElement.querySelectorAll('button')).toHaveLength(1);
    fixture.destroy();
  });

  it('reports unavailable trace settings', () => {
    const service = { traceConfig: vi.fn()
      .mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 503 })))
      .mockReturnValueOnce(of({ enabled: false, updated_at: '2026-01-01' })) };
    TestBed.configureTestingModule({ imports: [TraceControlComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(TraceControlComponent);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role=alert]').textContent).toContain('Unable to access trace settings');
    expect(fixture.nativeElement.querySelector('[role=switch]')).toBeNull();
    fixture.nativeElement.querySelector('button').click();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[role=switch]').getAttribute('aria-checked')).toBe('false');
    expect(fixture.nativeElement.querySelector('[role=alert]')).toBeNull();
    fixture.destroy();
  });
});
