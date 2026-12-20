import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { LocalAuthService } from './local-auth.service';
import { vi } from 'vitest';
import { Router } from '@angular/router';

describe('LocalAuthService', () => {
  let service: LocalAuthService;
  let http: HttpTestingController;

  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({ providers: [
      { provide: Router, useValue: { url: '/orders', navigate: vi.fn(), navigateByUrl: vi.fn() } },
      provideHttpClient(), provideHttpClientTesting()
    ] });
    http = TestBed.inject(HttpTestingController);
    service = TestBed.inject(LocalAuthService);
  });

  afterEach(() => {
    http.verify();
    sessionStorage.clear();
  });

  it('signs in and revokes the session on sign out', () => {
    expect(service.state()).toBe('signedOut');
    service.login('operator', 'password').subscribe();
    const login = http.expectOne('http://localhost:8000/auth/login');
    expect(login.request.body).toEqual({ username: 'operator', password: 'password' });
    login.flush({ token: 'session-token', username: 'operator', isAdmin: false, expiresAt: new Date(Date.now() + 60_000).toISOString() });
    expect(service.state()).toBe('signedIn');
    service.logout().subscribe();
    const logout = http.expectOne('http://localhost:8000/auth/logout');
    expect(logout.request.headers.get('Authorization')).toBe('Bearer session-token');
    logout.flush(null);
    expect(service.state()).toBe('signedOut');
    expect(sessionStorage.getItem('oss.local-session')).toBeNull();
    expect(TestBed.inject(Router).navigateByUrl).toHaveBeenCalledWith('/login', { replaceUrl: true });
  });

  it('reports an unavailable session check rather than signing in', () => {
    sessionStorage.setItem('oss.local-session', 'session-token');
    service.restore();
    http.expectOne('http://localhost:8000/auth/session').error(new ProgressEvent('error'));
    expect(service.state()).toBe('unavailable');
  });

  it('returns to sign-in when the session expires', () => {
    vi.useFakeTimers();
    try {
      service.login('operator', 'password').subscribe();
      http.expectOne('http://localhost:8000/auth/login').flush({
        token: 'session-token', username: 'operator', isAdmin: false,
        expiresAt: new Date(Date.now() + 1000).toISOString()
      });
      vi.advanceTimersByTime(1000);
      expect(service.state()).toBe('signedOut');
      expect(sessionStorage.getItem('oss.local-session')).toBeNull();
      expect(TestBed.inject(Router).navigate).toHaveBeenCalledWith(['/login'], {
        queryParams: { returnUrl: '/orders' }, replaceUrl: true
      });
    } finally {
      vi.useRealTimers();
    }
  });
});
