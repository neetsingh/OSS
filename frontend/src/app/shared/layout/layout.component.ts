import { DOCUMENT } from '@angular/common';
import { Component, DestroyRef, ElementRef, OnDestroy, OnInit, afterNextRender, inject, signal, viewChild } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Subject, catchError, exhaustMap, of, takeUntil, timer } from 'rxjs';
import { LocalAuthService } from '../../services/local-auth.service';
import { OrderService } from '../../services/order.service';
import { TraceControlComponent } from '../../pages/orders/trace-control.component';

type StackStatus = 'healthy' | 'degraded' | 'checking';

@Component({
  selector: 'app-layout',
  standalone: true,
  imports: [RouterLink, RouterLinkActive, RouterOutlet, TraceControlComponent],
  template: `
    <a class="skip-link" [attr.href]="skipTarget">Skip to main content</a>
    <header #header class="topbar">
      <div class="topbar-inner">
        <a class="brand" routerLink="/orders">
          <span class="brand-mark" aria-hidden="true">N</span>
          <span class="brand-text">
            <strong>NTN OSS</strong>
            <small>Operations</small>
          </span>
        </a>

        <nav class="topnav" aria-label="Main navigation">
          <a routerLink="/partners" routerLinkActive="active" ariaCurrentWhenActive="page">Partners</a>
          <a routerLink="/catalog" routerLinkActive="active" ariaCurrentWhenActive="page">Catalog</a>
          <a routerLink="/orders" routerLinkActive="active" ariaCurrentWhenActive="page">Device Activation Orders <span class="nav-tag">641</span></a>
          <a routerLink="/order-history" routerLinkActive="active" ariaCurrentWhenActive="page">Order History</a>
          <a routerLink="/inventory" routerLinkActive="active" ariaCurrentWhenActive="page">Inventory <span class="nav-tag">638</span></a>
          <a routerLink="/drift-lab" routerLinkActive="active" ariaCurrentWhenActive="page">Drift Lab</a>
          <a routerLink="/assurance-demo" routerLinkActive="active" ariaCurrentWhenActive="page">Assurance / SLOs</a>
        </nav>

        <div class="topbar-right">
          <div class="stack-status" role="status" aria-live="polite" title="Prototype stack health">
            <span class="stack-chip" [attr.data-state]="apiStatus()"><span class="dot" aria-hidden="true"></span>API</span>
            <span class="stack-chip" [attr.data-state]="apiStatus() === 'degraded' ? 'degraded' : 'healthy'"><span class="dot" aria-hidden="true"></span>Orch</span>
            <span class="stack-chip" [attr.data-state]="apiStatus() === 'degraded' ? 'degraded' : 'healthy'"><span class="dot" aria-hidden="true"></span>Stub</span>
            <span class="stack-chip" [attr.data-state]="apiStatus() === 'degraded' ? 'degraded' : 'healthy'"><span class="dot" aria-hidden="true"></span>Recon</span>
          </div>
          <app-trace-control></app-trace-control>
          <button class="sign-out" type="button" (click)="signOut()">Sign out</button>
        </div>
      </div>
    </header>

    @if (logoutError) { <p class="logout-error" role="alert">{{ logoutError }}</p> }

    <div class="content-area">
      <router-outlet></router-outlet>
    </div>
  `,
  styles: [`
    :host { display: block; min-height: 100dvh; background: var(--bg-canvas); color: var(--text-primary); }

    .topbar {
      position: sticky;
      top: 0;
      z-index: 30;
      background: rgba(255, 255, 255, 0.94);
      backdrop-filter: blur(8px);
      border-bottom: 1px solid var(--border-subtle);
    }
    .topbar-inner {
      display: flex;
      align-items: center;
      gap: 16px;
      min-height: 52px;
      padding: 4px 20px;
      max-width: 1520px;
      margin: 0 auto;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 9px;
      color: var(--text-primary);
      white-space: nowrap;
      flex-shrink: 0;
    }
    .brand-mark {
      width: 26px;
      height: 26px;
      display: grid;
      place-items: center;
      border-radius: var(--radius-md);
      background: var(--accent);
      color: #ffffff;
      font-size: 13px;
      font-weight: 700;
    }
    .brand-text { display: flex; align-items: baseline; gap: 6px; }
    .brand-text strong { font-size: 14px; font-weight: 700; letter-spacing: -0.02em; color: var(--text-primary); }
    .brand-text small { font-size: 10px; font-weight: 600; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.06em; }

    .topnav {
      display: flex;
      align-items: center;
      flex-wrap: nowrap;
      gap: 2px;
      overflow-x: auto;
      padding: 2px 0;
      min-width: 0;
    }
    .topnav a {
      position: relative;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      min-height: 36px;
      padding: 0 10px;
      border-radius: var(--radius-md);
      color: var(--text-secondary);
      font-size: 12px;
      font-weight: 500;
      white-space: nowrap;
      transition: background 0.12s ease, color 0.12s ease;
    }
    .topnav a:hover { background: var(--bg-subtle); color: var(--text-primary); }
    .topnav a.active {
      background: var(--accent-soft);
      color: var(--accent-text);
      font-weight: 600;
    }
    .nav-tag {
      padding: 0 4px;
      border-radius: var(--radius-sm);
      border: 1px solid var(--border-subtle);
      background: var(--bg-canvas);
      color: var(--text-muted);
      font-family: var(--font-mono);
      font-size: 10px;
      font-weight: 600;
      font-variant-numeric: tabular-nums;
    }
    .topnav a.active .nav-tag {
      border-color: var(--accent-border);
      background: #ffffff;
      color: var(--accent-text);
    }

    .topbar-right {
      margin-left: auto;
      display: flex;
      align-items: center;
      gap: 10px;
      flex-shrink: 0;
    }
    .stack-status {
      display: flex;
      align-items: center;
      gap: 5px;
      font-size: 11px;
    }
    .stack-chip {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 2px 7px;
      border: 1px solid var(--border-subtle);
      border-radius: var(--radius-full);
      background: var(--bg-surface);
      color: var(--text-secondary);
      font-family: var(--font-mono);
      font-size: 10px;
      font-weight: 600;
      white-space: nowrap;
    }
    .stack-chip .dot { width: 5px; height: 5px; border-radius: 50%; background: var(--slate-dot); }
    .stack-chip[data-state='healthy'] .dot { background: var(--emerald-dot); }
    .stack-chip[data-state='degraded'] {
      border-color: var(--rose-border);
      background: var(--rose-bg);
      color: var(--rose-text);
    }
    .stack-chip[data-state='degraded'] .dot { background: var(--rose-dot); }

    .sign-out {
      min-height: 32px;
      padding: 0 11px;
      border: 1px solid var(--border-default);
      border-radius: var(--radius-md);
      background: var(--bg-surface);
      color: var(--text-secondary);
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
    }
    .sign-out:hover { background: var(--bg-subtle); border-color: var(--border-strong); color: var(--text-primary); }

    .content-area { min-width: 0; }
    .logout-error {
      padding: 8px 20px;
      background: var(--rose-bg);
      border-bottom: 1px solid var(--rose-border);
      color: var(--rose-text);
      font-size: 12px;
      font-weight: 500;
    }
    .skip-link {
      position: fixed;
      left: 8px;
      top: -100px;
      z-index: 60;
      padding: 8px 12px;
      border-radius: var(--radius-md);
      background: var(--bg-surface);
      border: 1px solid var(--accent);
      color: var(--accent-text);
      font-weight: 600;
    }
    .skip-link:focus { top: 8px; }

    @media (max-width: 1120px) {
      .stack-status { display: none; }
    }
    @media (max-width: 820px) {
      .topbar-inner { flex-wrap: wrap; gap: 6px 12px; padding: 8px 14px; }
      .brand-text small { display: none; }
      .topnav { order: 3; width: 100%; }
    }
  `]
})
export class LayoutComponent implements OnInit, OnDestroy {
  private readonly auth = inject(LocalAuthService);
  private readonly orderService = inject(OrderService, { optional: true });
  private readonly router = inject(Router);
  private readonly header = viewChild.required<ElementRef<HTMLElement>>('header');
  private readonly document = inject(DOCUMENT);
  private readonly destroyRef = inject(DestroyRef);
  private readonly destroy$ = new Subject<void>();

  logoutError = '';
  readonly apiStatus = signal<StackStatus>('checking');

  constructor() {
    afterNextRender(() => {
      const header = this.header().nativeElement;
      const observer = new ResizeObserver(() => {
        this.document.documentElement.style.setProperty('--app-header-height', `${header.getBoundingClientRect().height}px`);
      });
      observer.observe(header);
      this.destroyRef.onDestroy(() => {
        observer.disconnect();
        this.document.documentElement.style.removeProperty('--app-header-height');
      });
    });
  }

  ngOnInit(): void {
    if (!this.orderService?.healthCheck) {
      this.apiStatus.set('healthy');
      return;
    }
    timer(0, 30000).pipe(
      exhaustMap(() => this.orderService!.healthCheck().pipe(
        catchError(() => {
          this.apiStatus.set('degraded');
          return of(null);
        })
      )),
      takeUntil(this.destroy$)
    ).subscribe(res => {
      if (res !== null) this.apiStatus.set('healthy');
    });
  }

  get skipTarget(): string { return this.router.url.split('#')[0] + '#main-content'; }

  signOut(): void {
    this.logoutError = '';
    this.auth.logout().subscribe({
      error: () => { this.logoutError = 'Could not sign out. Check the service and try again.'; }
    });
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }
}
