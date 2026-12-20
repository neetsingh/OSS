import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AssuranceTelemetryService } from './assurance-telemetry.service';
import { scenarios } from './scenarios';

describe('simulation telemetry', () => {
  afterEach(() => TestBed.resetTestingModule());

  it('sends events in order and reports only the latest trace', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const service = TestBed.inject(AssuranceTelemetryService);
    const http = TestBed.inject(HttpTestingController);
    service.publish(scenarios[1], 0);
    service.publish(scenarios[1], 2);
    const first = http.expectOne('http://localhost:8000/assurance-demo/events');
    expect(first.request.body.step).toBe(1);
    first.flush({ trace_id: 'old' });
    expect(service.status()).toBe('sending');
    const second = http.expectOne('http://localhost:8000/assurance-demo/events');
    expect(second.request.body.action_taken).toBe(scenarios[1].actionsTaken[2]);
    expect(second.request.body.evidence).toEqual(scenarios[1].snapshots[2].evidence);
    second.flush({ trace_id: 'latest' });
    expect(service.traceId()).toBe('latest');
    expect(service.status()).toBe('accepted');
    http.verify();
  });

  it('surfaces an export failure and permits a later retry', () => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    const service = TestBed.inject(AssuranceTelemetryService);
    const http = TestBed.inject(HttpTestingController);
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    service.publish(scenarios[0], 0);
    http.expectOne('http://localhost:8000/assurance-demo/events').flush('down', { status: 503, statusText: 'Unavailable' });
    expect(service.status()).toBe('error');
    service.publish(scenarios[0], 1);
    http.expectOne('http://localhost:8000/assurance-demo/events').flush({ trace_id: 'retry' });
    expect(service.status()).toBe('accepted');
    expect(service.traceId()).toBe('retry');
    log.mockRestore();
    http.verify();
  });
});
