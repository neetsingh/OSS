import { HttpClient, HttpErrorResponse, HttpHeaders } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Observable, tap } from 'rxjs';

interface SessionUser {
  username: string;
  role?: string;
  permissions?: string[];
  isAdmin: boolean;
  mustChangePassword?: boolean;
  expiresAt: string;
}

interface LoginResponse extends SessionUser {
  token: string;
}

type AuthState = 'checking' | 'signedOut' | 'signedIn' | 'unavailable';
export const SESSION_STORAGE_KEY = 'oss.local-session';

@Injectable({ providedIn: 'root' })
export class LocalAuthService {
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);
  private readonly api = 'http://localhost:8000/auth';
  private readonly storageKey = SESSION_STORAGE_KEY;
  private expiryTimer?: ReturnType<typeof setTimeout>;
  readonly state = signal<AuthState>('checking');
  readonly username = signal('');
  readonly role = signal('');
  readonly permissions = signal<ReadonlySet<string>>(new Set());
  readonly isAdmin = signal(false);
  readonly mustChangePassword = signal(false);

  hasPermission(permission: string): boolean {
    if (this.permissions().has(permission)) return true;
    return this.permissions().size === 0 && this.isAdmin();
  }

  constructor() {
    this.restore();
  }

  restore(): void {
    const token = sessionStorage.getItem(this.storageKey);
    if (!token) {
      this.state.set('signedOut');
      return;
    }
    this.state.set('checking');
    this.http.get<SessionUser>(`${this.api}/session`, { headers: this.headers(token) }).subscribe({
      next: user => {
        this.username.set(user.username);
        this.role.set(user.role ?? (user.isAdmin ? 'admin' : 'readonly'));
        this.permissions.set(new Set(user.permissions ?? []));
        this.isAdmin.set(Boolean(user.isAdmin));
        this.mustChangePassword.set(Boolean(user.mustChangePassword));
        this.state.set('signedIn');
        this.scheduleExpiry(user.expiresAt);
      },
      error: (error: HttpErrorResponse) => {
        if (error.status === 401) {
          this.clearSession();
        } else {
          this.state.set('unavailable');
        }
      }
    });
  }

  login(username: string, password: string): Observable<LoginResponse> {
    return this.http.post<LoginResponse>(`${this.api}/login`, { username, password }).pipe(
      tap(user => {
        sessionStorage.setItem(this.storageKey, user.token);
        this.username.set(user.username);
        this.role.set(user.role ?? (user.isAdmin ? 'admin' : 'readonly'));
        this.permissions.set(new Set(user.permissions ?? []));
        this.isAdmin.set(Boolean(user.isAdmin));
        this.mustChangePassword.set(Boolean(user.mustChangePassword));
        this.state.set('signedIn');
        this.scheduleExpiry(user.expiresAt);
      })
    );
  }

  changePassword(currentPassword: string, newPassword: string): Observable<{ username: string; mustChangePassword: boolean }> {
    const token = sessionStorage.getItem(this.storageKey) ?? '';
    return this.http.post<{ username: string; mustChangePassword: boolean }>(
      `${this.api}/change-password`,
      { currentPassword, newPassword },
      { headers: this.headers(token) }
    ).pipe(tap(() => this.mustChangePassword.set(false)));
  }

  logout(): Observable<void> {
    const token = sessionStorage.getItem(this.storageKey) ?? '';
    return this.http.post<void>(`${this.api}/logout`, null, { headers: this.headers(token) }).pipe(
      tap(() => {
        this.clearSession();
        void this.router.navigateByUrl('/login', { replaceUrl: true });
      })
    );
  }

  private headers(token: string): HttpHeaders {
    return new HttpHeaders({ Authorization: `Bearer ${token}` });
  }

  private scheduleExpiry(expiresAt: string): void {
    clearTimeout(this.expiryTimer);
    this.expiryTimer = setTimeout(() => this.sessionExpired(), Math.max(0, Date.parse(expiresAt) - Date.now()));
  }

  sessionExpired(): void {
    const returnUrl = this.router.url;
    this.clearSession();
    void this.router.navigate(['/login'], { queryParams: { returnUrl }, replaceUrl: true });
  }

  private clearSession(): void {
    clearTimeout(this.expiryTimer);
    sessionStorage.removeItem(this.storageKey);
    this.username.set('');
    this.role.set('');
    this.permissions.set(new Set());
    this.isAdmin.set(false);
    this.mustChangePassword.set(false);
    this.state.set('signedOut');
  }
}
