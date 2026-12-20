import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { Subject, of, throwError } from 'rxjs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ReconciliationReport } from '../../models';
import { OrderService } from '../../services/order.service';
import { ReconciliationConsoleComponent } from './reconciliation-console.component';

describe('reconciliation console', () => {
  afterEach(() => { TestBed.resetTestingModule(); vi.useRealTimers(); });

  it('shows scheduled history and the current manual report without auto-fixing', () => {
    vi.useFakeTimers();
    const pending = new Subject<ReconciliationReport>();
    const service = {
      reconciliationConfig: vi.fn().mockReturnValue(of({ mode: 'REPORT_ONLY', intervalSeconds: 60 })),
      reconciliationHistory: vi.fn().mockReturnValue(of({ runs: [{
        run_id: 'scheduled-1', source: 'scheduled', mode: 'REPORT_ONLY', status: 'completed',
        requested_at: '2026-01-01T00:00:00Z', started_at: '2026-01-01T00:00:00Z',
        finished_at: '2026-01-01T00:00:01Z', counts: { MISSING_IN_STUB: 1 }, remaining_counts: null,
        fix_count: 0, error: null
      }], next_cursor: null })),
      runReconciliation: vi.fn().mockReturnValue(pending)
    };
    TestBed.configureTestingModule({ imports: [ReconciliationConsoleComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(ReconciliationConsoleComponent);
    fixture.detectChanges();
    vi.advanceTimersByTime(1);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('scheduled');
    expect(fixture.nativeElement.textContent).toContain('missing stub 1');
    fixture.componentInstance.run();
    expect(fixture.componentInstance.manualRunning()).toBe(true);
    fixture.componentInstance.run();
    expect(service.runReconciliation).toHaveBeenCalledTimes(1);
    pending.next({ runId: 'manual-1', mode: 'REPORT_ONLY', counts: { MISSING_IN_STUB: 1 },
      findings: [{ driftType: 'MISSING_IN_STUB', deviceId: 'demo-device' }] });
    pending.complete();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('demo-device');
    expect(fixture.componentInstance.manualRunning()).toBe(false);
    fixture.destroy();
  });

  it('shows service errors and warns when scheduled auto-fix is configured', () => {
    const service = {
      reconciliationConfig: vi.fn().mockReturnValue(of({ mode: 'AUTO_FIX', intervalSeconds: 60 })),
      reconciliationHistory: vi.fn().mockReturnValue(throwError(() => new HttpErrorResponse({ status: 503 }))),
      runReconciliation: vi.fn().mockReturnValue(throwError(() => new HttpErrorResponse({
        status: 504, error: { detail: 'Check history before retrying.' }
      })))
    };
    TestBed.configureTestingModule({ imports: [ReconciliationConsoleComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(ReconciliationConsoleComponent);
    fixture.detectChanges();
    fixture.componentInstance.loadHistory();
    fixture.componentInstance.run();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).not.toContain('Scheduled scans');
    expect(fixture.nativeElement.textContent).toContain('Unable to refresh history');
    expect(fixture.nativeElement.textContent).toContain('Check history before retrying');
    fixture.destroy();
  });

  it('navigates older history using a stable cursor', () => {
    const cursor = { requested_at: '2026-01-01T00:00:00Z', run_id: 'run-1' };
    const service = {
      reconciliationConfig: vi.fn().mockReturnValue(of({ mode: 'REPORT_ONLY', intervalSeconds: 60 })),
      reconciliationHistory: vi.fn().mockReturnValueOnce(of({ runs: [], next_cursor: cursor }))
        .mockReturnValueOnce(of({ runs: [], next_cursor: null }))
        .mockReturnValue(of({ runs: [], next_cursor: cursor }))
    };
    TestBed.configureTestingModule({ imports: [ReconciliationConsoleComponent], providers: [{ provide: OrderService, useValue: service }] });
    const fixture = TestBed.createComponent(ReconciliationConsoleComponent);
    fixture.detectChanges();
    fixture.componentInstance.loadHistory();
    fixture.componentInstance.older();
    expect(service.reconciliationHistory).toHaveBeenLastCalledWith(cursor);
    expect(fixture.componentInstance.previousCursors().length).toBe(1);
    fixture.componentInstance.newer();
    expect(service.reconciliationHistory).toHaveBeenLastCalledWith(null);
    fixture.destroy();
  });
});
