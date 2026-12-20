import { Routes } from '@angular/router';
import { CatalogPageComponent } from './pages/catalog/catalog.component';
import { PartnersPageComponent } from './pages/partners/partners.component';
import { AssuranceDemoComponent } from './pages/assurance-demo/assurance-demo.component';
import { LoginComponent } from './pages/login/login.component';
import { NotFoundComponent } from './pages/not-found.component';
import { LayoutComponent } from './shared/layout/layout.component';
import { redirectSignedIn, requireSession } from './auth.guard';

export const routes: Routes = [
  { path: 'login', component: LoginComponent, canActivate: [redirectSignedIn] },
  {
    path: '', component: LayoutComponent, canActivateChild: [requireSession], children: [
      { path: '', redirectTo: 'orders', pathMatch: 'full' },
      { path: 'assurance-demo', component: AssuranceDemoComponent },
      { path: 'assurance', redirectTo: 'assurance-demo', pathMatch: 'full' },
      { path: 'drift-lab', loadComponent: () => import('./pages/drift-lab/oss-drift.component').then(m => m.OssDriftComponent) },
      { path: 'orders', loadComponent: () => import('./pages/orders/orders.component').then(m => m.OrdersPageComponent) },
      { path: 'inventory', loadComponent: () => import('./pages/inventory/inventory.component').then(m => m.InventoryPageComponent) },
      { path: 'traces/:traceId', loadComponent: () => import('./pages/inventory/trace-page.component').then(m => m.TracePageComponent) },
      { path: 'order-history', loadComponent: () => import('./pages/order-history/order-history.component').then(m => m.OrderHistoryPageComponent) },
      { path: 'catalog', component: CatalogPageComponent },
      { path: 'partners', component: PartnersPageComponent },
      { path: '**', component: NotFoundComponent }
    ]
  }
];

