import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { vi } from 'vitest';
import { authInterceptor } from './auth.interceptor';
import { LocalAuthService, SESSION_STORAGE_KEY } from './local-auth.service';

describe('authInterceptor', () => {
  const expire = vi.fn();
  let http: HttpClient;
  let requests: HttpTestingController;

  beforeEach(() => {
    sessionStorage.setItem(SESSION_STORAGE_KEY, 'jwt-token');
    expire.mockReset();
    TestBed.configureTestingModule({ providers: [
      provideHttpClient(withInterceptors([authInterceptor])),
      provideHttpClientTesting(),
      { provide: LocalAuthService, useValue: { sessionExpired: expire } }
    ] });
    http = TestBed.inject(HttpClient);
    requests = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    requests.verify();
    sessionStorage.clear();
  });

  it('sends the token only to the API, never to another origin or login', () => {
    http.get('http://localhost:8000/partners').subscribe();
    const api = requests.expectOne('http://localhost:8000/partners');
    expect(api.request.headers.get('Authorization')).toBe('Bearer jwt-token');
    api.flush([]);
    http.get('https://example.com/data').subscribe();
    const other = requests.expectOne('https://example.com/data');
    expect(other.request.headers.has('Authorization')).toBe(false);
    other.flush({});
    http.post('http://localhost:8000/auth/login', {}).subscribe();
    const login = requests.expectOne('http://localhost:8000/auth/login');
    expect(login.request.headers.has('Authorization')).toBe(false);
    login.flush({});
  });

  it('clears an invalid current session but not a replacement session', () => {
    http.get('http://localhost:8000/partners').subscribe({ error: () => {} });
    requests.expectOne('http://localhost:8000/partners').flush({}, { status: 401, statusText: 'Unauthorized' });
    expect(expire).toHaveBeenCalledTimes(1);
    http.get('http://localhost:8000/services').subscribe({ error: () => {} });
    sessionStorage.setItem(SESSION_STORAGE_KEY, 'new-token');
    requests.expectOne('http://localhost:8000/services').flush({}, { status: 401, statusText: 'Unauthorized' });
    expect(expire).toHaveBeenCalledTimes(1);
  });
});
