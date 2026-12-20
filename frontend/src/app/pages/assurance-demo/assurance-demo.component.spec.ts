import { afterEach, describe, expect, it, vi } from 'vitest';
import { AssuranceDemoComponent } from './assurance-demo.component';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { AssuranceTelemetryService } from './assurance-telemetry.service';

describe('assurance simulation', () => {
  function createDemo(): AssuranceDemoComponent {
    TestBed.configureTestingModule({
      providers: [{ provide: AssuranceTelemetryService, useValue: { publish: vi.fn(), status: signal('waiting'), traceId: signal(null) } }]
    });
    return TestBed.runInInjectionContext(() => new AssuranceDemoComponent());
  }

  afterEach(() => {
    TestBed.resetTestingModule();
    vi.useRealTimers();
  });

  it('replays each scenario through its final outcome and resets on selection', () => {
    const demo = createDemo();
    for (const scenario of demo.scenarios) {
      demo.select(scenario.id);
      expect(demo.step()).toBe(0);
      for (let i = 1; i < scenario.snapshots.length; i++) demo.next();
      expect(demo.current().title).toBe(scenario.snapshots.at(-1)?.title);
      demo.next();
      expect(demo.step()).toBe(scenario.snapshots.length - 1);
    }
    expect(demo.current().alarm).toContain('human investigation');
    demo.reset();
    expect(demo.step()).toBe(0);
  });

  it('plays, pauses, stops at the end and clears the timer on destruction', () => {
    vi.useFakeTimers();
    const demo = createDemo();
    demo.select('b');
    demo.togglePlay();
    vi.advanceTimersByTime(6000);
    expect(demo.step()).toBe(2);
    expect(demo.burn()).toBe('3.5');
    demo.togglePlay();
    vi.advanceTimersByTime(6000);
    expect(demo.step()).toBe(2);
    demo.togglePlay();
    vi.advanceTimersByTime(6000);
    expect(demo.playing()).toBe(false);
    expect(demo.step()).toBe(4);
    demo.togglePlay();
    expect(demo.step()).toBe(0);
    demo.ngOnDestroy();
    vi.advanceTimersByTime(6000);
    expect(demo.step()).toBe(0);
  });

  it('jumps to a selected event and pauses playback', () => {
    vi.useFakeTimers();
    const demo = createDemo();
    demo.togglePlay();
    demo.selectStep(7);
    vi.advanceTimersByTime(6000);
    expect(demo.step()).toBe(7);
    expect(demo.current().phase).toBe('REMEDIATE');
    expect(demo.playing()).toBe(false);
    demo.selectStep(20);
    expect(demo.step()).toBe(7);
  });
});
