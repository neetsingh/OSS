import { CommonModule } from '@angular/common';
import { Component, Input, OnChanges, OnDestroy, SimpleChanges, computed, inject, signal } from '@angular/core';
import { Subject, Subscription, finalize, map, takeUntil, timer } from 'rxjs';
import { TraceAttribute, TraceRecord, TraceSpan } from '../../models';
import { OrderService } from '../../services/order.service';
import { displayServiceName } from '../orders/order-workflow';

type SpanKindIcon = 'http' | 'db' | 'mq' | 'error' | 'internal';

interface DisplaySpan {
  span: TraceSpan;
  service: string;
  recordedService: string | null;
  tier: string;
  spanType: string;
  icon: SpanKindIcon;
  statusLabel: string;
  statusTone: 'ok' | 'warn' | 'error' | 'neutral';
  offset: string;
  duration: string;
  left: number | null;
  width: number | null;
  lane: number;
  depth: number;
  parentDescription: string;
  issue: { label: string; reasons: string[] } | null;
  orderState: string | null;
  ossAttributes: { key: string; value: string }[];
  attributes: { key: string; value: string }[];
  events: { name: string; detail: string }[];
}

interface TraceContextSummary {
  finalState: string | null;
  batchId: string | null;
  imsi: string | null;
  msisdn: string | null;
  subscriberState: string | null;
  roamingRoutes: string | null;
  driftRecovery: string | null;
}

interface TimelineTick {
  label: string;
  leftPct: number;
}

interface DisplayTrace {
  traceId: string;
  spans: DisplaySpan[];
  orderedSpans: DisplaySpan[];
  ticks: TimelineTick[];
  laneCount: number;
  serviceCount: number;
  issueCount: number;
  window: string | null;
  availableFilters: string[];
  summary: TraceContextSummary;
}

const SERVICE_TIERS = new Map<string, string>([
  ['oss-api', 'API'],
  ['oss-order-relay', 'RELAY'],
  ['oss-order-orchestrator', 'ORCHESTRATOR'],
  ['activation_stub', 'activation_stub'],
  ['oss-activation-simulator', 'activation_stub'],
  ['oss-inventory', 'INVENTORY'],
  ['oss-inventory-reconcillation', 'RECONCILIATION'],
  ['oss-inventory-reconciliation', 'RECONCILIATION'],
  ['oss-reconciliation', 'RECONCILIATION']
]);

@Component({
  selector: 'app-trace-viewer',
  standalone: true,
  imports: [CommonModule],
  template: `
    <section class="dt-trace" aria-label="Distributed trace">
      <!-- Top Chrome DevTools-style filter pill bar -->
      <div class="dt-toolbar" role="toolbar" aria-label="Trace controls and filters">
        <div class="dt-pills" role="group" aria-label="Filter spans">
          <button
            type="button"
            class="dt-pill"
            [class.active]="activeFilter() === 'ALL'"
            [attr.aria-pressed]="activeFilter() === 'ALL'"
            (click)="activeFilter.set('ALL')"
          >All</button>
          <span class="dt-pill-sep" aria-hidden="true"></span>
          @for (filter of allFilters(); track filter) {
            <button
              type="button"
              class="dt-pill"
              [class.active]="activeFilter() === filter"
              [class.dt-pill-issue]="filter === 'Issues'"
              [attr.aria-pressed]="activeFilter() === filter"
              (click)="activeFilter.set(filter)"
            >{{ filter }}</button>
          }
          <span class="dt-pill-sep" aria-hidden="true"></span>
          <button
            type="button"
            class="dt-pill"
            [class.active]="showInternalHttp()"
            [attr.aria-pressed]="showInternalHttp()"
            (click)="showInternalHttp.set(!showInternalHttp())"
            title="Show internal ASGI http send/receive sub-spans"
          >ASGI</button>
        </div>
        <div class="dt-actions">
          <input
            type="search"
            class="dt-search"
            [value]="searchQuery()"
            (input)="searchQuery.set($any($event.target).value)"
            placeholder="Filter span, state, IMSI…"
            aria-label="Filter trace spans"
          />
          @if (orderId || traceId) {
            <button type="button" class="dt-btn" (click)="load()" [disabled]="loading()">
              {{ loading() ? 'Loading…' : loaded() ? 'Reload' : 'Load trace data' }}
            </button>
          }
          <button type="button" class="dt-btn" (click)="download()" [disabled]="(!loaded() && !hasSynthetic()) || loading()">
            Export JSON
          </button>
        </div>
      </div>

      @if (loading()) {
        <div class="dt-state" role="status">Loading spans…</div>
      }
      @if (error()) {
        <div class="dt-state dt-state-error" role="alert">{{ error() }}</div>
      }

      @if (!loaded() && !hasSynthetic() && !loading() && !error()) {
        <div class="dt-state dt-state-muted">
          Click <strong>Load trace data</strong> to inspect recorded distributed spans. Traces expire after seven days.
        </div>
      }

      @if (loaded() || hasSynthetic()) {
        @if (!displayTraces().length) {
          <div class="dt-state dt-state-muted">No trace IDs were recorded for this order.</div>
        }

        @for (trace of displayTraces(); track trace.traceId) {
          <div class="dt-trace-block">
            <div class="dt-trace-meta">
              <span class="dt-trace-id">Trace {{ trace.traceId }}</span>
              <span class="dt-trace-stats">
                {{ trace.spans.length }} spans · {{ trace.serviceCount }} services · {{ trace.issueCount }} issues · {{ trace.window === null ? 'no timestamps' : trace.window }}
              </span>
            </div>
            @if (trace.summary.finalState || trace.summary.batchId || trace.summary.imsi || trace.summary.msisdn) {
              <div class="dt-summary-bar" aria-label="Order and subscriber summary">
                @if (trace.summary.finalState; as fs) {
                  <span class="dt-summary-chip">
                    <span class="dt-summary-key">Final State</span>
                    <span class="dt-state-badge" [attr.data-state]="fs">{{ fs }}</span>
                  </span>
                }
                @if (trace.summary.batchId) {
                  <span class="dt-summary-chip"><span class="dt-summary-key">Batch</span><code>{{ trace.summary.batchId }}</code></span>
                }
                @if (trace.summary.imsi) {
                  <span class="dt-summary-chip"><span class="dt-summary-key">IMSI/SUPI</span><code>{{ trace.summary.imsi }}</code></span>
                }
                @if (trace.summary.msisdn) {
                  <span class="dt-summary-chip"><span class="dt-summary-key">MSISDN</span><code>{{ trace.summary.msisdn }}</code></span>
                }
                @if (trace.summary.subscriberState) {
                  <span class="dt-summary-chip"><span class="dt-summary-key">Intent</span><code>{{ trace.summary.subscriberState }}</code></span>
                }
                @if (trace.summary.roamingRoutes) {
                  <span class="dt-summary-chip"><span class="dt-summary-key">Routes</span><code>{{ trace.summary.roamingRoutes }}</code></span>
                }
                @if (trace.summary.driftRecovery) {
                  <span class="dt-summary-chip dt-summary-drift">
                    <span class="dt-summary-key">Drift</span>
                    <span class="dt-state-badge" data-state="repaired">{{ trace.summary.driftRecovery }}</span>
                  </span>
                }
              </div>
            }

            @if (!trace.spans.length) {
              <div class="dt-state dt-state-muted">No stored spans for this recorded trace ID.</div>
            } @else {
              <!-- Overview waterfall timeline strip -->
              <div class="dt-overview" aria-label="Trace waterfall timeline">
                <div class="dt-overview-grid" aria-hidden="true">
                  <span class="dt-range-edge dt-range-start"></span>
                  <span class="dt-range-edge dt-range-end"></span>
                  @for (tick of trace.ticks; track tick.leftPct) {
                    <div class="dt-tick" [style.left.%]="tick.leftPct">
                      <span class="dt-tick-label">{{ tick.label }}</span>
                    </div>
                  }
                </div>
                <div class="dt-overview-bars" [style.--lane-count]="trace.laneCount">
                  @for (item of filteredSpans(trace); track item.span.span_id) {
                    @if (item.left !== null && item.width !== null) {
                      <button
                        type="button"
                        class="dt-bar"
                        [class.dt-bar-issue]="item.issue !== null"
                        [class.dt-bar-ok]="item.statusTone === 'ok'"
                        [class.dt-bar-warn]="item.statusTone === 'warn'"
                        [class.dt-bar-selected]="selectedSpanId() === item.span.span_id"
                        [style.left.%]="item.left"
                        [style.width.%]="item.width"
                        [style.top.px]="26 + item.lane * 7"
                        [attr.title]="(item.span.display_name || item.span.name) + ' · ' + item.offset + ' · ' + item.duration"
                        [attr.aria-label]="'Select span ' + (item.span.display_name || item.span.name)"
                        (click)="selectSpan(item.span.span_id)"
                      ></button>
                    }
                  }
                </div>
              </div>

              <!-- Dense DevTools-style span table -->
              <div class="dt-table-wrap">
                <table class="dt-table" [class.dt-resizing]="resizingCol() !== null">
                  <colgroup>
                    @for (w of columnWidths(); track $index) {
                      <col [style.width.%]="w" />
                    }
                  </colgroup>
                  <thead>
                    <tr>
                      <th scope="col" class="col-name">Name<span class="dt-col-resizer" [class.active]="resizingCol() === 0" role="separator" aria-orientation="vertical" aria-label="Resize Name column" (pointerdown)="startResize($event, 0)" (dblclick)="resetColumnWidths()"></span></th>
                      <th scope="col" class="col-status">Status<span class="dt-col-resizer" [class.active]="resizingCol() === 1" role="separator" aria-orientation="vertical" aria-label="Resize Status column" (pointerdown)="startResize($event, 1)" (dblclick)="resetColumnWidths()"></span></th>
                      <th scope="col" class="col-state">Order State</th>
                      <th scope="col" class="col-type">Type<span class="dt-col-resizer" [class.active]="resizingCol() === 2" role="separator" aria-orientation="vertical" aria-label="Resize Type column" (pointerdown)="startResize($event, 2)" (dblclick)="resetColumnWidths()"></span></th>
                      <th scope="col" class="col-initiator">Initiator<span class="dt-col-resizer" [class.active]="resizingCol() === 3" role="separator" aria-orientation="vertical" aria-label="Resize Initiator column" (pointerdown)="startResize($event, 3)" (dblclick)="resetColumnWidths()"></span></th>
                      <th scope="col" class="col-num">Start<span class="dt-col-resizer" [class.active]="resizingCol() === 4" role="separator" aria-orientation="vertical" aria-label="Resize Start column" (pointerdown)="startResize($event, 4)" (dblclick)="resetColumnWidths()"></span></th>
                      <th scope="col" class="col-num">Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (item of filteredSpans(trace); track item.span.span_id) {
                      <tr
                        class="dt-row"
                        [class.dt-row-selected]="selectedSpanId() === item.span.span_id"
                        [class.dt-row-issue]="item.issue !== null"
                        (click)="selectSpan(item.span.span_id)"
                        tabindex="0"
                        (keydown.enter)="selectSpan(item.span.span_id)"
                        (keydown.space)="$event.preventDefault(); selectSpan(item.span.span_id)"
                      >
                        <td class="col-name" [style.padding-left.px]="10 + Math.min(item.depth, 5) * 14">
                          <span class="dt-name-cell">
                            <span class="dt-icon" [attr.data-kind]="item.icon" aria-hidden="true">
                              @if (item.icon === 'http') { &#123;&#125; }
                              @else if (item.icon === 'error') { ! }
                              @else if (item.icon === 'db') { &#9635; }
                              @else if (item.icon === 'mq') { &#9670; }
                              @else { &#9633; }
                            </span>
                            <span class="dt-op-name">{{ item.span.display_name || item.span.name }}</span>
                          </span>
                        </td>
                        <td class="col-status" [attr.data-tone]="item.statusTone">{{ item.statusLabel }}</td>
                        <td class="col-state">
                          @if (item.orderState) {
                            <span class="dt-state-badge" [attr.data-state]="item.orderState">{{ item.orderState }}</span>
                          } @else {
                            <span class="dt-muted-dash">—</span>
                          }
                        </td>
                        <td class="col-type">{{ item.spanType }}</td>
                        <td class="col-initiator">
                          <span class="dt-initiator-link" [attr.title]="item.parentDescription">{{ item.service }}</span>
                        </td>
                        <td class="col-num">{{ item.offset }}</td>
                        <td class="col-num">{{ item.duration }}</td>
                      </tr>
                    } @empty {
                      <tr class="dt-empty-row">
                        <td colspan="7">No spans match filter "{{ activeFilter() }}".</td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>

              <!-- DevTools split inspector pane for selected span -->
              @if (selectedSpanFor(trace); as selected) {
                <div class="dt-inspector" role="region" aria-label="Selected span details">
                  <div class="dt-inspector-tabs">
                    <button
                      type="button"
                      class="dt-tab"
                      [class.active]="inspectorTab() === 'details'"
                      (click)="inspectorTab.set('details')"
                    >Headers</button>
                    <button
                      type="button"
                      class="dt-tab"
                      [class.active]="inspectorTab() === 'json'"
                      (click)="inspectorTab.set('json')"
                    >Response JSON</button>
                    <span class="dt-inspector-title">{{ selected.span.display_name || selected.span.name }}</span>
                    <button type="button" class="dt-close" (click)="selectedSpanId.set(null)" aria-label="Close span inspector">&times;</button>
                  </div>

                  @if (inspectorTab() === 'details') {
                    <div class="dt-inspector-body">
                      @if (selected.issue; as issue) {
                        <div class="dt-issue-box">
                          <strong>{{ issue.label }}</strong>
                          @for (reason of issue.reasons; track $index) {
                            <span>{{ reason }}</span>
                          }
                        </div>
                      }
                      <dl class="dt-dl">
                        <div><dt>Operation</dt><dd>{{ selected.span.display_name || selected.span.name }}</dd></div>
                        <div><dt>Component tier</dt><dd>{{ selected.tier }}</dd></div>
                        <div><dt>Recorded service</dt><dd>{{ selected.service }}</dd></div>
                        <div><dt>Status</dt><dd [attr.data-tone]="selected.statusTone">{{ selected.statusLabel }}</dd></div>
                        <div><dt>Span ID</dt><dd class="dt-mono">{{ selected.span.span_id }}</dd></div>
                        <div><dt>Parent span</dt><dd class="dt-mono">{{ selected.parentDescription }}</dd></div>
                        <div><dt>Start offset</dt><dd class="dt-mono">{{ selected.offset }}</dd></div>
                        <div><dt>Duration</dt><dd class="dt-mono">{{ selected.duration }}</dd></div>
                      </dl>
                      @if (selected.ossAttributes.length) {
                        <h5 class="dt-section-label dt-section-oss">Order &amp; Subscriber Context</h5>
                        <dl class="dt-dl">
                          @for (attr of selected.ossAttributes; track attr.key) {
                            <div><dt class="dt-mono">{{ attr.key }}</dt><dd class="dt-mono">
                              @if (attr.key === 'oss.order.state') {
                                <span class="dt-state-badge" [attr.data-state]="attr.value">{{ attr.value }}</span>
                              } @else {
                                {{ attr.value }}
                              }
                            </dd></div>
                          }
                        </dl>
                      }
                      @if (selected.attributes.length) {
                        <h5 class="dt-section-label">Technical Span Attributes</h5>
                        <dl class="dt-dl">
                          @for (attr of selected.attributes; track attr.key) {
                            <div><dt class="dt-mono">{{ attr.key }}</dt><dd class="dt-mono">{{ attr.value }}</dd></div>
                          }
                        </dl>
                      }
                      @if (selected.events.length) {
                        <h5 class="dt-section-label">Events</h5>
                        <dl class="dt-dl">
                          @for (ev of selected.events; track $index) {
                            <div><dt class="dt-mono">{{ ev.name }}</dt><dd>{{ ev.detail }}</dd></div>
                          }
                        </dl>
                      }
                    </div>
                  } @else {
                    <div class="dt-inspector-body dt-json-body">
                      <pre class="dt-json">{{ selected.span | json }}</pre>
                    </div>
                  }
                </div>
              }
            }
          </div>
        }

        <div class="dt-footer-bar">
          <span>{{ totalSpanCount() }} spans recorded</span>
          <span>Producer tier mapped from <code>service.name</code> · Click any row to inspect span details</span>
        </div>
      }
    </section>
  `,
  styles: [`
    :host { display: block; }
    .dt-trace {
      background: #202124;
      color: #e8eaed;
      border: 1px solid #3c4043;
      border-radius: 6px;
      overflow: hidden;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
      font-size: 12px;
      line-height: 1.4;
    }

    /* Filter toolbar */
    .dt-toolbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
      padding: 6px 10px;
      background: #292a2d;
      border-bottom: 1px solid #3c4043;
    }
    .dt-pills {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 5px;
    }
    .dt-pill-sep {
      width: 1px;
      height: 14px;
      margin: 0 2px;
      background: #4b4f54;
    }
    .dt-pill {
      height: 22px;
      padding: 0 10px;
      border: 1px solid #5f6368;
      border-radius: 999px;
      background: transparent;
      color: #bdc1c6;
      font-size: 11px;
      font-weight: 500;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.12s ease, border-color 0.12s ease, color 0.12s ease;
    }
    .dt-pill:hover {
      background: #35363a;
      color: #e8eaed;
    }
    .dt-pill.active {
      background: #004a77;
      border-color: #7cacf8;
      color: #c2e7ff;
    }
    .dt-pill-issue:not(.active) {
      border-color: #8c4440;
      color: #f28b82;
    }
    .dt-pill-issue.active {
      background: #5c1916;
      border-color: #f28b82;
      color: #fad2cf;
    }
    .dt-actions {
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .dt-btn {
      height: 24px;
      padding: 0 10px;
      border: 1px solid #5f6368;
      border-radius: 4px;
      background: #202124;
      color: #e8eaed;
      font-size: 11px;
      font-weight: 500;
      cursor: pointer;
      white-space: nowrap;
    }
    .dt-btn:hover:not(:disabled) {
      background: #35363a;
      border-color: #8ab4f8;
    }
    .dt-btn:disabled {
      opacity: 0.45;
      cursor: not-allowed;
    }
    .dt-pill:focus-visible, .dt-btn:focus-visible, .dt-tab:focus-visible, .dt-close:focus-visible, .dt-row:focus-visible {
      outline: 2px solid #8ab4f8;
      outline-offset: -1px;
    }

    /* Status states */
    .dt-state {
      padding: 18px 14px;
      font-size: 12px;
      color: #e8eaed;
    }
    .dt-state-muted { color: #9aa0a6; }
    .dt-state-error { color: #f28b82; background: #2d1b1b; }

    /* Trace metadata bar */
    .dt-trace-block + .dt-trace-block {
      border-top: 2px solid #3c4043;
    }
    .dt-trace-meta {
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
      padding: 5px 10px;
      background: #242629;
      border-bottom: 1px solid #3c4043;
      font-size: 11px;
    }
    .dt-trace-id {
      font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
      color: #8ab4f8;
      font-weight: 600;
    }
    .dt-trace-stats {
      color: #9aa0a6;
      font-variant-numeric: tabular-nums;
    }

    /* Overview waterfall timeline strip */
    .dt-overview {
      position: relative;
      height: 82px;
      background: #202124;
      border-bottom: 1px solid #3c4043;
      overflow: hidden;
      user-select: none;
    }
    .dt-overview-grid {
      position: absolute;
      inset: 0;
      pointer-events: none;
    }
    .dt-range-edge {
      position: absolute;
      top: 0;
      bottom: 0;
      width: 2px;
      background: #4f9cf9;
      opacity: 0.7;
    }
    .dt-range-start { left: 0; }
    .dt-range-end { right: 0; }
    .dt-tick {
      position: absolute;
      top: 0;
      bottom: 0;
      border-left: 1px solid #35363a;
    }
    .dt-tick-label {
      position: absolute;
      top: 4px;
      right: 6px;
      transform: translateX(-100%);
      padding-right: 4px;
      font-size: 10px;
      color: #9aa0a6;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
    .dt-overview-bars {
      position: relative;
      height: 100%;
    }
    .dt-bar {
      position: absolute;
      height: 4px;
      min-width: 5px;
      max-width: 100%;
      padding: 0;
      border: 0;
      border-radius: 1px;
      background: #669df6;
      cursor: pointer;
      transition: transform 0.1s ease, filter 0.1s ease;
    }
    .dt-bar::before {
      content: '';
      position: absolute;
      left: 0;
      top: 0;
      bottom: 0;
      width: 2px;
      background: #34a853;
    }
    .dt-bar-ok { background: #669df6; }
    .dt-bar-warn { background: #fdd663; }
    .dt-bar-warn::before { background: #fbbc04; }
    .dt-bar-issue { background: #f28b82; }
    .dt-bar-issue::before { background: #ea4335; }
    .dt-bar:hover, .dt-bar-selected {
      filter: brightness(1.25);
      transform: scaleY(1.6);
      z-index: 2;
      box-shadow: 0 0 0 1px #e8eaed;
    }

    /* Dense DevTools table */
    .dt-table-wrap {
      width: 100%;
      max-height: 300px;
      overflow: auto;
      background: #202124;
    }
    .dt-table {
      width: 100%;
      border-collapse: collapse;
      table-layout: fixed;
      text-align: left;
      font-variant-numeric: tabular-nums;
    }
    .dt-table.dt-resizing { cursor: col-resize; user-select: none; }
    .dt-table thead th {
      position: sticky;
      top: 0;
      z-index: 1;
      height: 24px;
      padding: 0 8px;
      background: #292a2d;
      color: #bdc1c6;
      font-size: 11px;
      font-weight: 500;
      border-bottom: 1px solid #3c4043;
      border-right: 1px solid #3c4043;
      white-space: nowrap;
      overflow: visible;
      text-overflow: ellipsis;
    }
    .dt-col-resizer {
      position: absolute;
      top: 0;
      right: -4px;
      bottom: 0;
      width: 7px;
      cursor: col-resize;
      z-index: 2;
      touch-action: none;
    }
    .dt-col-resizer:hover, .dt-col-resizer.active {
      background: rgba(79, 156, 249, 0.55);
    }
    .dt-table thead th:last-child { border-right: 0; }
    .dt-table tbody td {
      height: 24px;
      padding: 2px 8px;
      color: #e8eaed;
      font-size: 11.5px;
      border-right: 1px solid #2e3034;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      vertical-align: middle;
    }
    .dt-table tbody td:last-child { border-right: 0; }
    .dt-row {
      background: #202124;
      cursor: pointer;
    }
    .dt-row:nth-child(even) { background: #26272a; }
    .dt-row:hover { background: #2f3338; }
    .dt-row-selected, .dt-row-selected:nth-child(even), .dt-row-selected:hover {
      background: #1a3b5c;
    }
    .dt-row-issue .dt-op-name { color: #f28b82; }
    .dt-empty-row td {
      padding: 16px 10px;
      text-align: center;
      color: #9aa0a6;
    }

    .col-type { color: #bdc1c6; }
    .col-num { text-align: right; font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace); font-size: 11px; color: #bdc1c6; }

    .dt-name-cell {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      max-width: 100%;
      overflow: hidden;
    }
    .dt-op-name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dt-icon {
      flex: none;
      width: 14px;
      text-align: center;
      font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
      font-size: 10px;
      font-weight: 700;
      line-height: 1;
      color: #e8a547;
    }
    .dt-icon[data-kind="http"] { color: #f2994a; }
    .dt-icon[data-kind="db"] { color: #a87ffb; }
    .dt-icon[data-kind="mq"] { color: #34a853; }
    .dt-icon[data-kind="error"] { color: #f28b82; }
    .dt-icon[data-kind="internal"] { color: #8ab4f8; }

    [data-tone="ok"] { color: #81c995; }
    [data-tone="warn"] { color: #fdd663; }
    [data-tone="error"] { color: #f28b82; font-weight: 600; }
    [data-tone="neutral"] { color: #9aa0a6; }

    .dt-initiator-link {
      color: #bdc1c6;
      text-decoration: underline;
      text-decoration-color: #5f6368;
      text-underline-offset: 2px;
    }

    /* Selected span inspector pane */
    .dt-inspector {
      border-top: 2px solid #3c4043;
      background: #1b1c1f;
    }
    .dt-inspector-tabs {
      display: flex;
      align-items: center;
      gap: 2px;
      padding: 0 8px;
      background: #292a2d;
      border-bottom: 1px solid #3c4043;
    }
    .dt-tab {
      height: 28px;
      padding: 0 10px;
      border: 0;
      border-bottom: 2px solid transparent;
      background: transparent;
      color: #9aa0a6;
      font-size: 11px;
      font-weight: 500;
      cursor: pointer;
    }
    .dt-tab:hover { color: #e8eaed; }
    .dt-tab.active {
      color: #8ab4f8;
      border-bottom-color: #8ab4f8;
    }
    .dt-inspector-title {
      flex: 1;
      min-width: 0;
      margin-left: 10px;
      color: #9aa0a6;
      font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
      font-size: 11px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dt-close {
      width: 24px;
      height: 24px;
      border: 0;
      border-radius: 4px;
      background: transparent;
      color: #9aa0a6;
      font-size: 16px;
      line-height: 1;
      cursor: pointer;
    }
    .dt-close:hover { background: #3c4043; color: #e8eaed; }
    .dt-inspector-body {
      max-height: 260px;
      overflow: auto;
      padding: 10px 12px;
    }
    .dt-json-body { padding: 8px 10px; }
    .dt-issue-box {
      display: grid;
      gap: 2px;
      margin-bottom: 10px;
      padding: 6px 10px;
      border-left: 3px solid #f28b82;
      background: #331f1e;
      color: #fad2cf;
      font-size: 11.5px;
    }
    .dt-section-label {
      margin: 10px 0 4px;
      color: #8ab4f8;
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.02em;
    }
    .dt-dl {
      display: grid;
      margin: 0;
    }
    .dt-dl > div {
      display: grid;
      grid-template-columns: 150px minmax(0, 1fr);
      gap: 10px;
      padding: 3px 0;
      border-bottom: 1px solid #2b2d30;
      font-size: 11.5px;
    }
    .dt-dl dt {
      color: #9aa0a6;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .dt-dl dd {
      margin: 0;
      color: #e8eaed;
      overflow-wrap: anywhere;
    }
    .dt-mono {
      font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
      font-size: 11px;
    }
    .dt-json {
      margin: 0;
      padding: 10px 12px;
      background: #141517;
      color: #e8eaed;
      border: 1px solid #3c4043;
      border-radius: 4px;
      font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
      font-size: 11.5px;
      line-height: 1.5;
      white-space: pre;
      overflow: auto;
    }

    /* Footer summary bar */
    .dt-footer-bar {
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px;
      padding: 5px 10px;
      background: #292a2d;
      border-top: 1px solid #3c4043;
      color: #9aa0a6;
      font-size: 11px;
      font-variant-numeric: tabular-nums;
    }
    .dt-footer-bar code {
      background: #202124;
      color: #bdc1c6;
      padding: 1px 5px;
      border-radius: 3px;
      border: 1px solid #3c4043;
      font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    }

    @media (max-width: 680px) {
      .col-type, .col-initiator, .col-state { display: none; }
      .col-name { width: 52%; }
      .col-status { width: 16%; }
      .col-num { width: 16%; }
    }

    /* Enhanced summary bar, state badges, and search */
    .dt-search {
      height: 24px;
      width: 170px;
      padding: 0 8px;
      border-radius: 4px;
      border: 1px solid #3c4043;
      background: #17181b;
      color: #e8eaed;
      font-size: 11px;
    }
    .dt-search::placeholder { color: #80868b; }
    .dt-search:focus { outline: none; border-color: #8ab4f8; }
    .dt-summary-bar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px 14px;
      padding: 5px 10px;
      background: #1b1d21;
      border-bottom: 1px solid #3c4043;
      font-size: 11px;
    }
    .dt-summary-chip { display: inline-flex; align-items: center; gap: 5px; }
    .dt-summary-key { color: #9aa0a6; font-size: 10px; text-transform: uppercase; letter-spacing: 0.03em; }
    .dt-summary-chip code {
      background: #292a2d;
      color: #e8eaed;
      padding: 1px 6px;
      border-radius: 3px;
      border: 1px solid #3c4043;
      font-family: var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    }
    .col-state { width: 11%; white-space: nowrap; }
    .dt-muted-dash { color: #5f6368; }
    .dt-state-badge {
      display: inline-block;
      padding: 1px 6px;
      border-radius: 999px;
      font-size: 10px;
      font-weight: 600;
      letter-spacing: 0.02em;
      background: #3c4043;
      color: #e8eaed;
    }
    .dt-state-badge[data-state="accepted"] { background: #174ea6; color: #d2e3fc; }
    .dt-state-badge[data-state="processing"] { background: #5f370e; color: #fde293; }
    .dt-state-badge[data-state="pending_retry"] { background: #3c1f6e; color: #e9d5ff; }
    .dt-state-badge[data-state="completed"] { background: #0d652d; color: #ceead6; }
    .dt-state-badge[data-state="failed"],
    .dt-state-badge[data-state="manual_review"] { background: #8c1d18; color: #fad2cf; }
    .dt-state-badge[data-state="repaired"] { background: #7a4b00; color: #fde293; }
    .dt-section-oss { color: #8ab4f8; }
  `]
})
export class TraceViewerComponent implements OnChanges, OnDestroy {
  @Input() orderId = '';
  @Input() traceId = '';
  @Input() autoLoad = false;
  private readonly syntheticSpansSignal = signal<TraceSpan[]>([]);
  readonly hasSynthetic = computed(() => this.syntheticSpansSignal().length > 0);
  @Input() set syntheticSpans(value: TraceSpan[]) {
    this.syntheticSpansSignal.set(value ?? []);
  }
  protected readonly Math = Math;
  private readonly serviceApi = inject(OrderService);
  private readonly destroy$ = new Subject<void>();
  private pollSub?: Subscription;
  private autoRetryCount = 0;
  private readonly maxAutoRetries = 8;

  readonly traces = signal<TraceRecord[]>([]);
  readonly loaded = signal(false);
  readonly loading = signal(false);
  readonly error = signal('');
  readonly activeFilter = signal<string>('ALL');
  readonly searchQuery = signal<string>('');
  readonly showInternalHttp = signal(false);
  readonly selectedSpanId = signal<string | null>(null);
  readonly inspectorTab = signal<'details' | 'json'>('details');
  private readonly defaultColumnWidths = [32, 8, 11, 12, 19, 9, 9];
  readonly columnWidths = signal<number[]>([...this.defaultColumnWidths]);
  readonly resizingCol = signal<number | null>(null);
  private resizeState: {
    index: number;
    startX: number;
    tableWidth: number;
    startWidths: number[];
  } | null = null;
  private readonly onPointerMove = (event: PointerEvent): void => {
    const state = this.resizeState;
    if (!state || state.tableWidth <= 0) return;
    const minPct = 6;
    const deltaPct = ((event.clientX - state.startX) / state.tableWidth) * 100;
    const leftStart = state.startWidths[state.index];
    const rightStart = state.startWidths[state.index + 1];
    const clamped = Math.max(minPct - leftStart, Math.min(rightStart - minPct, deltaPct));
    const next = [...state.startWidths];
    next[state.index] = Number((leftStart + clamped).toFixed(2));
    next[state.index + 1] = Number((rightStart - clamped).toFixed(2));
    this.columnWidths.set(next);
  };
  private readonly onPointerUp = (): void => {
    this.stopResize();
  };

  startResize(event: PointerEvent, index: number): void {
    event.preventDefault();
    event.stopPropagation();
    const target = event.currentTarget as HTMLElement | null;
    const table = target?.closest('table');
    const tableWidth = table ? table.getBoundingClientRect().width : 0;
    if (tableWidth <= 0) return;
    this.stopResize();
    this.resizingCol.set(index);
    this.resizeState = {
      index,
      startX: event.clientX,
      tableWidth,
      startWidths: [...this.columnWidths()],
    };
    window.addEventListener('pointermove', this.onPointerMove);
    window.addEventListener('pointerup', this.onPointerUp);
    window.addEventListener('pointercancel', this.onPointerUp);
  }

  resetColumnWidths(): void {
    this.columnWidths.set([...this.defaultColumnWidths]);
  }

  private stopResize(): void {
    this.resizeState = null;
    this.resizingCol.set(null);
    window.removeEventListener('pointermove', this.onPointerMove);
    window.removeEventListener('pointerup', this.onPointerUp);
    window.removeEventListener('pointercancel', this.onPointerUp);
  }

  readonly displayTraces = computed<DisplayTrace[]>(() => {
    const base = this.traces();
    const extra = this.syntheticSpansSignal();
    if (!extra.length) {
      return base.map(trace => this.displayTrace(trace));
    }
    if (!base.length) {
      return [this.displayTrace({ trace_id: extra[0].trace_id || 'drift-simulation', spans: extra })];
    }
    return base.map((trace, index) =>
      index === 0 ? this.displayTrace({ ...trace, spans: [...trace.spans, ...extra] }) : this.displayTrace(trace)
    );
  });

  readonly allFilters = computed<string[]>(() => {
    const filters = new Set<string>();
    let hasIssues = false;
    for (const trace of this.displayTraces()) {
      for (const f of trace.availableFilters) filters.add(f);
      if (trace.issueCount > 0) hasIssues = true;
    }
    const list = Array.from(filters);
    if (hasIssues) list.push('Issues');
    return list;
  });

  readonly totalSpanCount = computed(() =>
    this.displayTraces().reduce((sum, trace) => sum + trace.spans.length, 0)
  );

  ngOnChanges(changes: SimpleChanges): void {
    if (this.autoLoad && (changes['orderId'] || changes['traceId'] || changes['autoLoad'])) {
      this.stopPolling();
      this.autoRetryCount = 0;
      if (this.orderId || this.traceId) {
        this.load(true);
      }
    }
  }

  private stopPolling(): void {
    this.pollSub?.unsubscribe();
    this.pollSub = undefined;
  }

  load(fromAuto = false): void {
    if (this.loading() || (!this.orderId && !this.traceId)) return;
    if (!fromAuto) {
      this.stopPolling();
      this.autoRetryCount = 0;
    }
    this.loading.set(true);
    if (!fromAuto) {
      this.loaded.set(false);
    }
    this.error.set('');
    this.selectedSpanId.set(null);
    this.activeFilter.set('ALL');
    const request = this.orderId
      ? this.serviceApi.tracesForOrder(this.orderId).pipe(map(result => result.traces))
      : this.serviceApi.traceById(this.traceId).pipe(map(result => [result]));
    request.pipe(takeUntil(this.destroy$), finalize(() => this.loading.set(false))).subscribe({
      next: traces => {
        this.traces.set(traces);
        this.loaded.set(true);
        const spanCount = traces.reduce((sum, t) => sum + (t.spans?.length ?? 0), 0);
        if (this.autoLoad && spanCount === 0 && this.autoRetryCount < this.maxAutoRetries) {
          this.autoRetryCount += 1;
          this.stopPolling();
          this.pollSub = timer(1500).pipe(takeUntil(this.destroy$)).subscribe(() => this.load(true));
        }
      },
      error: () => {
        if (this.autoLoad && this.autoRetryCount < this.maxAutoRetries) {
          this.autoRetryCount += 1;
          this.stopPolling();
          this.pollSub = timer(1500).pipe(takeUntil(this.destroy$)).subscribe(() => this.load(true));
        } else {
          this.error.set('Unable to load traces. They may be unavailable or expired.');
        }
      }
    });
  }

  selectSpan(spanId: string): void {
    if (this.selectedSpanId() === spanId) {
      this.selectedSpanId.set(null);
    } else {
      this.selectedSpanId.set(spanId);
    }
  }

  filteredSpans(trace: DisplayTrace): DisplaySpan[] {
    const filter = this.activeFilter();
    const query = this.searchQuery().trim().toLowerCase();
    const includeAsgi = this.showInternalHttp();
    return trace.orderedSpans.filter(item => {
      if (!includeAsgi && this.isInternalAsgiSpan(item.span)) return false;
      if (filter === 'Issues' && item.issue === null) return false;
      if (filter !== 'ALL' && filter !== 'Issues' && item.tier !== filter && item.spanType !== filter) return false;
      if (!query) return true;
      const haystack = [
        item.span.display_name || item.span.name || '',
        item.service,
        item.orderState ?? '',
        ...item.ossAttributes.map(a => a.value),
      ].join(' ').toLowerCase();
      return haystack.includes(query);
    });
  }

  private isInternalAsgiSpan(span: TraceSpan): boolean {
    const name = span.name ?? '';
    return /\shttp (?:send|receive)$/i.test(name);
  }

  selectedSpanFor(trace: DisplayTrace): DisplaySpan | null {
    const id = this.selectedSpanId();
    if (!id) return null;
    return trace.orderedSpans.find(item => item.span.span_id === id) ?? null;
  }

  private displayTrace(trace: TraceRecord): DisplayTrace {
    const raw = trace.spans.map(span => {
      const start = this.timestamp(span.start_time_unix_nano);
      const rawEnd = this.timestamp(span.end_time_unix_nano);
      const end = start !== null && rawEnd !== null && rawEnd >= start ? rawEnd : null;
      const recordedService = this.attribute(span.resource?.attributes, 'service.name') ?? null;
      const service = recordedService ? displayServiceName(recordedService) : 'Service not recorded';
      const tier = recordedService ? SERVICE_TIERS.get(recordedService) ?? 'Unmapped' : 'Unrecorded';
      return { span, start, end, recordedService, service, tier };
    }).sort((a, b) => a.start === null ? (b.start === null ? 0 : 1)
      : b.start === null ? -1 : a.start < b.start ? -1 : a.start > b.start ? 1 : 0);

    const first = raw[0]?.start ?? null;
    let last = first;
    for (const item of raw) {
      const candidate = item.end ?? item.start;
      if (candidate !== null && (last === null || candidate > last)) last = candidate;
    }
    const range = first !== null && last !== null ? last - first : 0n;

    const baseSpans: DisplaySpan[] = raw.map(item => {
      const offset = first !== null && item.start !== null ? item.start - first : null;
      const duration = item.start !== null && item.end !== null ? item.end - item.start : null;
      const issue = this.issueFor(item.span);
      const status = this.statusFor(item.span, issue);
      const spanType = this.typeFor(item.span, item.tier);
      const icon = this.iconFor(spanType, issue !== null);
      const allAttrs = (item.span.attributes ?? []).map(attr => ({
        key: attr.key,
        value: this.formatAttrValue(attr)
      }));
      const ossAttributes = allAttrs.filter(attr => attr.key.startsWith('oss.'));
      const attributes = allAttrs.filter(attr => !attr.key.startsWith('oss.'));
      const orderState = ossAttributes.find(attr => attr.key === 'oss.order.state')?.value ?? null;
      const events = (item.span.events ?? []).map(ev => ({
        name: ev.name || 'event',
        detail: (ev.attributes ?? []).map(a => `${a.key}=${this.formatAttrValue(a)}`).join(', ') || '—'
      }));
      return {
        span: item.span,
        service: item.service,
        recordedService: item.recordedService,
        tier: item.tier,
        spanType,
        icon,
        statusLabel: status.label,
        statusTone: status.tone,
        offset: offset === null ? '—' : this.formatNanos(offset),
        duration: duration === null ? '—' : this.formatNanos(duration),
        left: offset !== null && duration !== null ? (range === 0n ? 0 : Number(offset) / Number(range) * 100) : null,
        width: duration !== null ? (range === 0n ? 0.5 : Math.max(Number(duration) / Number(range) * 100, 0.35)) : null,
        lane: 0,
        depth: 0,
        parentDescription: 'Root span',
        issue,
        orderState,
        ossAttributes,
        attributes,
        events
      };
    });

    const orderedSpans = this.connectSpans(baseSpans);
    // Assign compact swimlanes (0..6) for the overview waterfall bars
    const laneCount = 7;
    orderedSpans.forEach((span, idx) => {
      span.lane = idx % laneCount;
    });

    const ticks = this.buildTicks(range);
    const availableFilters = Array.from(new Set(baseSpans.map(s => s.tier).filter(t => t !== 'Unrecorded')));

    const findAttr = (key: string): string | null => {
      for (const s of orderedSpans) {
        const hit = s.ossAttributes.find(a => a.key === key);
        if (hit && hit.value) return hit.value;
      }
      return null;
    };
    const stateValues = orderedSpans.map(s => s.orderState).filter((v): v is string => !!v);
    const rank = new Map<string, number>([
      ['accepted', 1], ['pending_retry', 2], ['processing', 3],
      ['manual_review', 4], ['failed', 5], ['completed', 6],
    ]);
    const finalState = stateValues.length
      ? stateValues.reduce((best, cur) => ((rank.get(cur) ?? 0) >= (rank.get(best) ?? 0) ? cur : best))
      : null;

    return {
      traceId: trace.trace_id,
      spans: baseSpans,
      orderedSpans,
      ticks,
      laneCount,
      serviceCount: new Set(raw.filter(item => item.service !== 'Service not recorded').map(item => item.service)).size,
      issueCount: baseSpans.filter(item => item.issue !== null).length,
      window: first === null ? null : this.formatNanos(range),
      availableFilters,
      summary: {
        finalState,
        batchId: findAttr('oss.batch.id'),
        imsi: findAttr('oss.subscriber.imsi'),
        msisdn: findAttr('oss.subscriber.msisdn'),
        subscriberState: findAttr('oss.subscriber.state'),
        roamingRoutes: findAttr('oss.service.roaming_routes'),
        driftRecovery: (() => {
          const reconSpan = orderedSpans.find(s =>
            s.span.name === 'reconciliation.restore_active' ||
            s.attributes.some(a => a.key === 'reconciliation.drift_type')
          );
          if (reconSpan) {
            const driftType = reconSpan.attributes.find(a => a.key === 'reconciliation.drift_type')?.value
              ?? reconSpan.ossAttributes.find(a => a.key === 'oss.drift.type')?.value
              ?? 'MISSING_IN_INVENTORY';
            const action = reconSpan.attributes.find(a => a.key === 'reconciliation.action')?.value
              ?? reconSpan.ossAttributes.find(a => a.key === 'oss.reconciliation.action')?.value
              ?? 'RESTORE_ACTIVE';
            return `${driftType} → ${action}`;
          }
          const hasDriftEvent = orderedSpans.some(s =>
            s.events.some(e => e.name === 'activation.drift')
          );
          return hasDriftEvent ? 'MISSING_IN_INVENTORY (unresolved)' : null;
        })(),
      },
    };
  }

  private buildTicks(range: bigint): TimelineTick[] {
    const count = 8;
    if (range <= 0n) {
      return [{ label: '0 ms', leftPct: 100 }];
    }
    const ticks: TimelineTick[] = [];
    for (let i = 1; i <= count; i++) {
      const pct = (i / count) * 100;
      const value = (range * BigInt(i)) / BigInt(count);
      ticks.push({ label: this.formatTick(value), leftPct: pct });
    }
    return ticks;
  }

  private formatTick(value: bigint): string {
    if (value < 1_000n) return `${value} ns`;
    if (value < 1_000_000n) return `${Math.round(Number(value) / 1_000)} µs`;
    if (value < 1_000_000_000n) {
      const ms = Number(value) / 1_000_000;
      return `${ms >= 100 ? Math.round(ms).toLocaleString() : ms.toFixed(1)} ms`;
    }
    return `${(Number(value) / 1_000_000_000).toFixed(2)} s`;
  }

  private statusFor(span: TraceSpan, issue: DisplaySpan['issue']): { label: string; tone: DisplaySpan['statusTone'] } {
    if (span.name === 'reconciliation.restore_active' || this.attribute(span.attributes, 'reconciliation.action')) {
      return { label: 'REPAIRED', tone: 'warn' };
    }
    const driftCase = this.attribute(span.attributes, 'simulation.drift.case')?.trim();
    if (driftCase) {
      return { label: 'DRIFT', tone: 'warn' };
    }
    const simCode = this.attribute(span.attributes, 'simulation.failure.code')?.trim();
    const errorType = this.attribute(span.attributes, 'error.type')?.trim() ?? '';
    const statusMsg = span.status?.message?.trim() ?? '';
    if (
      (simCode && simCode.toUpperCase().includes('TIMEOUT')) ||
      /timeout/i.test(errorType) ||
      /readtimeout|timed out/i.test(statusMsg)
    ) {
      return { label: 'TIMEOUT', tone: 'error' };
    }
    const httpValue = this.attribute(span.attributes, 'http.response.status_code') ??
      this.attribute(span.attributes, 'http.status_code');
    if (httpValue && /^\d{3}$/.test(httpValue)) {
      const code = Number(httpValue);
      if (code >= 500) return { label: httpValue, tone: 'error' };
      if (code >= 400) return { label: httpValue, tone: 'warn' };
      if (code >= 200 && code < 400) return { label: httpValue, tone: 'ok' };
    }
    if (issue) return { label: 'ERR', tone: 'error' };
    const code = span.status?.code;
    if (code === 1 || code === '1' || code === 'STATUS_CODE_OK') return { label: 'OK', tone: 'ok' };
    return { label: '200', tone: 'neutral' };
  }

  private typeFor(span: TraceSpan, tier: string): string {
    const httpMethod = this.attribute(span.attributes, 'http.request.method') ??
      this.attribute(span.attributes, 'http.method');
    if (httpMethod || /GET|POST|PUT|DELETE|PATCH/i.test(span.name)) return 'xhr';
    if (this.attribute(span.attributes, 'db.system')) return 'db';
    if (this.attribute(span.attributes, 'messaging.system')) return 'mq';
    if (tier !== 'Unrecorded' && tier !== 'Unmapped') return tier.toLowerCase();
    const kind = String(span['kind'] ?? '').toLowerCase();
    if (kind.includes('client')) return 'client';
    if (kind.includes('server')) return 'server';
    if (kind.includes('producer')) return 'producer';
    if (kind.includes('consumer')) return 'consumer';
    return 'internal';
  }

  private iconFor(spanType: string, hasIssue: boolean): SpanKindIcon {
    if (hasIssue) return 'error';
    if (spanType === 'xhr' || spanType === 'api') return 'http';
    if (spanType === 'db') return 'db';
    if (spanType === 'mq' || spanType === 'relay' || spanType === 'producer' || spanType === 'consumer') return 'mq';
    return 'internal';
  }

  private attribute(attributes: TraceAttribute[] | undefined, key: string): string | undefined {
    const value = attributes?.find(attribute => attribute.key === key)?.value;
    const result = value?.string_value ?? value?.stringValue ?? value?.int_value ?? value?.intValue;
    return result === undefined ? undefined : String(result);
  }

  private formatAttrValue(attr: TraceAttribute): string {
    const v = attr.value as Record<string, unknown> | undefined;
    if (!v) return '';
    const scalar = v['string_value'] ?? v['stringValue'] ?? v['int_value'] ?? v['intValue'] ??
      v['bool_value'] ?? v['boolValue'] ?? v['double_value'] ?? v['doubleValue'];
    if (scalar !== undefined) return String(scalar);
    return JSON.stringify(v);
  }

  private issueFor(span: TraceSpan): DisplaySpan['issue'] {
    const code = span.status?.code;
    const errorStatus = code === 2 || code === '2' || code === 'STATUS_CODE_ERROR';
    const errorType = this.attribute(span.attributes, 'error.type')?.trim();
    const simCode = this.attribute(span.attributes, 'simulation.failure.code')?.trim();
    const simReason = this.attribute(span.attributes, 'simulation.failure.reason')?.trim();
    const httpValue = this.attribute(span.attributes, 'http.response.status_code') ??
      this.attribute(span.attributes, 'http.status_code');
    const httpStatus = httpValue && /^\d{3}$/.test(httpValue) ? Number(httpValue) : null;
    const httpError = httpStatus !== null && httpStatus >= 400 && httpStatus <= 599;
    const exceptions = (span.events ?? []).filter(event => event.name === 'exception');
    if (!errorStatus && !errorType && !simCode && !simReason && !httpError && !exceptions.length) return null;

    const reasons: string[] = [];
    const message = span.status?.message?.trim();
    if (errorStatus && message) reasons.push(`Status: ${message}`);
    if (simCode || simReason) {
      reasons.push(`Simulation: ${[simCode, simReason].filter(Boolean).join(' — ')}`);
    }
    const suggestedAction = this.attribute(span.attributes, 'simulation.suggested_action')?.trim();
    if (suggestedAction) {
      reasons.push(`Suggested action: ${suggestedAction}`);
    }
    for (const event of exceptions) {
      const type = this.attribute(event.attributes, 'exception.type')?.trim();
      const detail = this.attribute(event.attributes, 'exception.message')?.trim();
      reasons.push(type || detail ? `Exception: ${[type, detail].filter(Boolean).join(' — ')}` : 'Exception recorded; reason not recorded');
    }
    if (errorType) reasons.push(`Error type: ${errorType}`);
    if (httpError) reasons.push(`HTTP response: ${httpStatus}`);
    if (!reasons.length) reasons.push('Reason not recorded');
    const isTimeout = Boolean(simCode && simCode.toUpperCase().includes('TIMEOUT'));
    const isDrift = Boolean(this.attribute(span.attributes, 'simulation.drift.case')?.trim());
    return {
      label: isDrift ? 'Drift detected' : isTimeout ? 'Timeout' : errorStatus ? 'Error' : exceptions.length ? 'Exception recorded' : httpError ? 'HTTP error' : simCode ? 'Simulated failure' : 'Error type recorded',
      reasons
    };
  }

  private connectSpans(spans: DisplaySpan[]): DisplaySpan[] {
    const byId = new Map(spans.map(item => [item.span.span_id, item]));
    const visited = new Set<string>();
    const cyclic = new Set<string>();
    for (const item of spans) {
      const path: string[] = [];
      const positions = new Map<string, number>();
      let id = item.span.span_id;
      while (byId.has(id) && !visited.has(id)) {
        const position = positions.get(id);
        if (position !== undefined) {
          for (const cycleId of path.slice(position)) cyclic.add(cycleId);
          break;
        }
        positions.set(id, path.length);
        path.push(id);
        id = byId.get(id)?.span.parent_span_id ?? '';
      }
      path.forEach(pathId => visited.add(pathId));
    }

    const roots: DisplaySpan[] = [];
    const children = new Map<string, DisplaySpan[]>();
    for (const item of spans) {
      const parent = item.span.parent_span_id;
      if (!parent || !byId.has(parent) || cyclic.has(item.span.span_id)) {
        roots.push(item);
      } else {
        const siblings = children.get(parent) ?? [];
        siblings.push(item);
        children.set(parent, siblings);
      }
    }

    const result: DisplaySpan[] = [];
    const stack: { item: DisplaySpan; depth: number; linked: boolean }[] = [];
    for (let i = roots.length - 1; i >= 0; i--) {
      stack.push({ item: roots[i], depth: 0, linked: false });
    }
    while (stack.length) {
      const entry = stack.pop();
      if (!entry) break;
      const parentId = entry.item.span.parent_span_id;
      const parentDescription = cyclic.has(entry.item.span.span_id)
        ? `Cyclic parent relationship: ${parentId}`
        : !parentId ? 'Root span'
        : parentId === '0000000000000001' ? 'Linked asynchronously via trace_id'
        : !entry.linked ? `Parent not recorded: ${parentId}`
        : `Parent: ${parentId}`;
      result.push({ ...entry.item, depth: entry.depth, parentDescription });
      const childItems = children.get(entry.item.span.span_id) ?? [];
      for (let i = childItems.length - 1; i >= 0; i--) {
        stack.push({ item: childItems[i], depth: entry.depth + 1, linked: true });
      }
    }
    return result;
  }

  private timestamp(value: string | undefined): bigint | null {
    if (!value || !/^\d+$/.test(value)) return null;
    const timestamp = BigInt(value);
    return timestamp > 0n ? timestamp : null;
  }

  private formatNanos(value: bigint): string {
    if (value < 1_000n) return `${value} ns`;
    if (value < 1_000_000n) return `${(Number(value) / 1_000).toFixed(2)} µs`;
    if (value < 1_000_000_000n) return `${(Number(value) / 1_000_000).toFixed(2)} ms`;
    return `${(Number(value) / 1_000_000_000).toFixed(2)} s`;
  }

  download(): void {
    if (!this.loaded() && !this.hasSynthetic()) return;
    const payload = this.traces().length
      ? { order_id: this.orderId || null, traces: this.traces() }
      : { order_id: null, traces: this.displayTraces().map(t => ({ trace_id: t.traceId, spans: t.spans.map(s => s.span) })) };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `traces-${this.orderId || this.traceId}.json`;
    link.click();
    URL.revokeObjectURL(url);
  }

  ngOnDestroy(): void {
    this.stopPolling();
    this.stopResize();
    this.destroy$.next();
    this.destroy$.complete();
  }
}
