import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { Subject, finalize, takeUntil, timer } from 'rxjs';
import { ReconciliationConfig, ReconciliationCursor, ReconciliationReport, ReconciliationRun } from '../../models';
import { OrderService } from '../../services/order.service';

@Component({
  selector: 'app-reconciliation-console',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './reconciliation-console.component.html',
  styleUrl: './reconciliation-console.component.css'
})
export class ReconciliationConsoleComponent implements OnInit, OnDestroy {
  private readonly service = inject(OrderService);
  private readonly destroy$ = new Subject<void>();
  readonly history = signal<ReconciliationRun[]>([]);
  readonly nextCursor = signal<ReconciliationCursor | null>(null);
  readonly cursor = signal<ReconciliationCursor | null>(null);
  readonly previousCursors = signal<(ReconciliationCursor | null)[]>([]);
  readonly config = signal<ReconciliationConfig | null>(null);
  readonly report = signal<ReconciliationReport | null>(null);
  readonly historyLoading = signal(false);
  readonly manualRunning = signal(false);
  readonly historyError = signal('');
  readonly configError = signal('');
  readonly manualError = signal('');
  readonly exportError = signal('');
  readonly exporting = signal<string | null>(null);
  readonly exportStart = signal(this.toLocalInputValue(new Date(Date.now() - 7 * 24 * 60 * 60 * 1000)));
  readonly exportEnd = signal(this.toLocalInputValue(new Date()));
  readonly exportingRange = signal(false);
  readonly runMode = signal<'REPORT_ONLY' | 'AUTO_FIX'>('AUTO_FIX');

  ngOnInit(): void {
    timer(0, 5000).pipe(takeUntil(this.destroy$)).subscribe(() => this.loadHistory());
    this.loadConfig();
  }

  loadHistory(): void {
    if (this.historyLoading()) return;
    this.historyLoading.set(true);
    this.service.reconciliationHistory(this.cursor()).pipe(
      takeUntil(this.destroy$), finalize(() => this.historyLoading.set(false))
    ).subscribe({
      next: page => { this.history.set(page.runs); this.nextCursor.set(page.next_cursor); this.historyError.set(''); },
      error: () => this.historyError.set('Unable to refresh history. Displayed entries may be stale.')
    });
  }

  older(): void {
    const next = this.nextCursor();
    if (!next || this.historyLoading()) return;
    this.previousCursors.update(items => [...items, this.cursor()]);
    this.cursor.set(next);
    this.history.set([]);
    this.nextCursor.set(null);
    this.loadHistory();
  }

  newer(): void {
    const previous = this.previousCursors();
    if (!previous.length || this.historyLoading()) return;
    this.cursor.set(previous[previous.length - 1]);
    this.previousCursors.set(previous.slice(0, -1));
    this.history.set([]);
    this.nextCursor.set(null);
    this.loadHistory();
  }

  loadConfig(): void {
    this.service.reconciliationConfig().pipe(takeUntil(this.destroy$)).subscribe({
      next: config => { this.config.set(config); this.configError.set(''); },
      error: () => { this.config.set(null); this.configError.set('Schedule status unavailable.'); }
    });
  }

  run(): void {
    if (this.manualRunning()) return;
    this.manualRunning.set(true);
    this.manualError.set('');
    this.report.set(null);
    this.service.runReconciliation(this.runMode()).pipe(
      takeUntil(this.destroy$), finalize(() => this.manualRunning.set(false))
    ).subscribe({
      next: report => { this.report.set(report); this.loadHistory(); },
      error: (error: unknown) => {
        this.manualError.set(error instanceof HttpErrorResponse && typeof error.error?.detail === 'string'
          ? error.error.detail : 'Unable to start reconciliation. Check history before retrying.');
        this.loadHistory();
      }
    });
  }

  exportRange(): void {
    if (this.exportingRange()) return;
    const startRaw = this.exportStart().trim();
    const endRaw = this.exportEnd().trim();
    if (!startRaw || !endRaw) {
      this.exportError.set('Select both start and end date/time before exporting.');
      return;
    }
    const startDate = new Date(startRaw);
    const endDate = new Date(endRaw);
    if (Number.isNaN(startDate.getTime()) || Number.isNaN(endDate.getTime())) {
      this.exportError.set('Enter valid start and end date/time values.');
      return;
    }
    if (startDate > endDate) {
      this.exportError.set('Start date/time must be before or equal to end date/time.');
      return;
    }
    this.exportingRange.set(true);
    this.exportError.set('');
    const startIso = startDate.toISOString();
    const endIso = endDate.toISOString();
    const filename = `reconciliation-report-${startIso.slice(0, 10)}-to-${endIso.slice(0, 10)}.xlsx`;
    this.service.exportReconciliationRange(startIso, endIso).pipe(
      takeUntil(this.destroy$), finalize(() => this.exportingRange.set(false))
    ).subscribe({
      next: blob => {
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename;
        link.click();
        URL.revokeObjectURL(url);
      },
      error: (error: unknown) => this.exportError.set(
        error instanceof HttpErrorResponse && typeof error.error?.detail === 'string'
          ? error.error.detail
          : 'Unable to export reconciliation report. Check the service, then retry.'
      )
    });
  }

  private toLocalInputValue(date: Date): string {
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  exportRun(runId: string): void {
    if (this.exporting()) return;
    this.exporting.set(runId);
    this.exportError.set('');
    this.service.exportReconciliation(runId).pipe(
      takeUntil(this.destroy$), finalize(() => this.exporting.set(null))
    ).subscribe({
      next: blob => {
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `reconciliation-${runId}.xlsx`;
        link.click();
        URL.revokeObjectURL(url);
      },
      error: (error: unknown) => this.exportError.set(
        error instanceof HttpErrorResponse && error.status === 410
          ? 'Device evidence was not recorded for this run or has expired; only its summary remains.'
          : error instanceof HttpErrorResponse && error.status === 413
            ? 'The run exceeds an Excel row or cell limit; the export cannot be generated without losing data.'
            : 'Unable to export reconciliation evidence. Check the service, then retry.'
      )
    });
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }
}
