import { HttpClient } from '@angular/common/http';
import { Injectable, signal } from '@angular/core';
import { EMPTY, Subject, catchError, concatMap, tap } from 'rxjs';
import { Scenario } from './scenarios';

interface DemoEvent {
  scenario: string;
  step: number;
  phase: string;
  title: string;
  success: number;
  latency: number;
  affected: number;
  severity: string;
  action_taken: string;
  next_action: string;
  evidence: string[];
}

@Injectable({ providedIn: 'root' })
export class AssuranceTelemetryService {
  readonly status = signal<'waiting' | 'sending' | 'accepted' | 'error'>('waiting');
  readonly traceId = signal<string | null>(null);
  private readonly queue = new Subject<{ event: DemoEvent; sequence: number }>();
  private sequence = 0;

  constructor(private readonly http: HttpClient) {
    this.queue.pipe(concatMap(({ event, sequence }) =>
      this.http.post<{ trace_id: string }>('http://localhost:8000/assurance-demo/events', event).pipe(
        tap(result => {
          if (sequence === this.sequence) {
            this.traceId.set(result.trace_id);
            this.status.set('accepted');
          }
        }),
        catchError(error => {
          console.error('Assurance simulation telemetry failed', error);
          if (sequence === this.sequence) this.status.set('error');
          return EMPTY;
        })
      )
    )).subscribe();
  }

  publish(scenario: Scenario, index: number): void {
    const snapshot = scenario.snapshots[index];
    this.sequence += 1;
    this.status.set('sending');
    this.traceId.set(null);
    this.queue.next({
      sequence: this.sequence,
      event: {
        scenario: scenario.id,
        step: index + 1,
        phase: snapshot.phase,
        title: snapshot.title,
        success: snapshot.success,
        latency: snapshot.latency,
        affected: snapshot.affected,
        severity: snapshot.severity,
        action_taken: scenario.actionsTaken[index],
        next_action: snapshot.action,
        evidence: snapshot.evidence
      }
    });
  }
}
