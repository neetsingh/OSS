import { TestBed } from '@angular/core/testing';
import { App } from './app';
import { provideRouter } from '@angular/router';
import { signal } from '@angular/core';
import { LocalAuthService } from './services/local-auth.service';
import { LayoutComponent } from './shared/layout/layout.component';

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [provideRouter([]), { provide: LocalAuthService, useValue: { state: signal('signedIn') } }],
    }).compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(App);
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it('should render the routing outlet', async () => {
    const fixture = TestBed.createComponent(App);
    await fixture.whenStable();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('router-outlet')).toBeTruthy();
  });

  it('exposes all primary destinations in one navigation landmark', async () => {
    const fixture = TestBed.createComponent(LayoutComponent);
    await fixture.whenStable();
    const links = [...(fixture.nativeElement as HTMLElement).querySelectorAll('header nav a')];
    expect(links.map(link => link.getAttribute('href'))).toEqual([
      '/partners', '/catalog', '/orders', '/order-history', '/inventory', '/drift-lab', '/assurance-demo'
    ]);
    expect((fixture.nativeElement as HTMLElement).querySelector('header app-trace-control')).not.toBeNull();
  });
});
