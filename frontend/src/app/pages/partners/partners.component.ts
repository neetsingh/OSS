import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Subject, takeUntil } from 'rxjs';
import { Partner } from '../../models';
import { OrderService } from '../../services/order.service';

@Component({
  selector: 'app-partners',
  standalone: true,
  imports: [RouterLink],
  template: `
    <main id="main-content" tabindex="-1" class="workspace directory">
      <div class="workspace-heading"><div><div class="eyebrow">OSS / PARTNERS</div><h1>Active partners<span>.</span></h1></div></div>
      <p class="intro">Partners available for new service orders. Partner management is not available in this prototype.</p>
      <section class="panel" aria-labelledby="partners-title" [attr.aria-busy]="loading()">
        <div class="section-header"><div><div class="eyebrow">ORDERING / DIRECTORY</div><h2 id="partners-title">Partner directory</h2></div></div>
        @if (loading()) { <p class="directory-message" role="status">Loading partners…</p> }
        @else if (error()) { <p class="directory-error" role="alert">{{ error() }}</p><button class="directory-action" type="button" (click)="load()">Retry</button> }
        @else if (!partners().length) { <p class="directory-message">No active partners found. Add one through the backend before creating an order.</p> }
        @else {
          @for (partner of partners(); track partner.partner_id) {
            <article class="partner-row">
              <div><h3>{{ partner.external_partner_id }}</h3><p>{{ partner.partner_id }}</p><span class="partner-state">{{ partner.status }}</span></div>
              <a class="directory-action" routerLink="/orders" [queryParams]="{ partner: partner.partner_id }">Create order <span aria-hidden="true">→</span></a>
            </article>
          }
        }
      </section>
    </main>
  `,
  styleUrls: ['../assurance-demo/assurance-demo.component.css', '../directory.css']
})
export class PartnersPageComponent implements OnInit, OnDestroy {
  private readonly orderService = inject(OrderService);
  private readonly destroy$ = new Subject<void>();
  readonly partners = signal<Partner[]>([]);
  readonly loading = signal(false);
  readonly error = signal('');

  ngOnInit(): void { this.load(); }

  load(): void {
    if (this.loading()) return;
    this.loading.set(true);
    this.error.set('');
    this.orderService.getPartners().pipe(takeUntil(this.destroy$)).subscribe({
      next: partners => { this.partners.set(partners); this.loading.set(false); },
      error: () => { this.error.set('Unable to load partners. Check the backend connection.'); this.loading.set(false); }
    });
  }

  ngOnDestroy(): void {
    this.destroy$.next();
    this.destroy$.complete();
  }
}
