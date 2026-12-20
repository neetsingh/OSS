import { Component, inject } from '@angular/core';
import { ActivatedRoute } from '@angular/router';
import { TraceViewerComponent } from './trace-viewer.component';

@Component({
  standalone: true,
  imports: [TraceViewerComponent],
  template: `
    <main id="main-content" tabindex="-1" style="max-width:1280px;margin:2rem auto;padding:0 1rem">
      <h1>Distributed trace</h1>
      <a href="/inventory">Back to inventory</a>
      <app-trace-viewer [traceId]="traceId"></app-trace-viewer>
    </main>
  `
})
export class TracePageComponent {
  readonly traceId = inject(ActivatedRoute).snapshot.paramMap.get('traceId') || '';
}
