import { HttpErrorResponse } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import { finalize } from 'rxjs';
import { LocalAuthService } from '../../services/local-auth.service';

@Component({
  selector: 'app-login',
  standalone: true,
  imports: [FormsModule],
  template: `
    <main class="login-page">
      <section class="login-card" aria-labelledby="login-title">
        <div class="brand"><span class="brand-mark" aria-hidden="true">S</span> oss <small>OSS</small></div>
        @if (!changingPassword()) {
          <p class="eyebrow">OPERATIONS WORKSPACE</p>
          <h1 id="login-title">Sign in</h1>
          <p class="intro">Use your local account to continue.</p>
          <form (ngSubmit)="submit()" #loginForm="ngForm" [attr.aria-busy]="busy()">
            <label for="username">Username</label>
            <input id="username" name="username" [(ngModel)]="username" autocomplete="username"
                   required maxlength="200" [attr.aria-invalid]="invalidCredentials() ? 'true' : null"
                   [attr.aria-describedby]="error() ? 'login-error' : null">
            <label for="password">Password</label>
            <input id="password" name="password" type="password" [(ngModel)]="password"
                   autocomplete="current-password" required maxlength="1024"
                   [attr.aria-invalid]="invalidCredentials() ? 'true' : null"
                   [attr.aria-describedby]="error() ? 'login-error' : null">
            @if (error()) { <p id="login-error" class="error" role="alert">{{ error() }}</p> }
            <button type="submit" [disabled]="busy()">{{ busy() ? 'Signing in…' : 'Sign in' }}</button>
            @if (busy()) { <p class="status" role="status">Signing in, please wait.</p> }
          </form>
        } @else {
          <p class="eyebrow">FIRST-TIME LOGIN</p>
          <h1 id="login-title">Change password</h1>
          <p class="intro">Update the default password for <strong>{{ username }}</strong>, or skip for now.</p>
          <form (ngSubmit)="submitPasswordChange()" [attr.aria-busy]="busy()">
            <label for="new-password">New password</label>
            <input id="new-password" name="newPassword" type="password" [(ngModel)]="newPassword"
                   autocomplete="new-password" required maxlength="1024">
            <label for="confirm-password">Confirm new password</label>
            <input id="confirm-password" name="confirmPassword" type="password" [(ngModel)]="confirmPassword"
                   autocomplete="new-password" required maxlength="1024">
            @if (error()) { <p id="login-error" class="error" role="alert">{{ error() }}</p> }
            <button type="submit" [disabled]="busy()">{{ busy() ? 'Updating…' : 'Change password & continue' }}</button>
            <button type="button" class="link-btn" (click)="continueToApp()" [disabled]="busy()">Skip for now</button>
          </form>
        }
      </section>
    </main>
  `,
  styles: [`
    :host { display: block; min-height: 100dvh; background: var(--bg-canvas); }
    .login-page { min-height: 100dvh; display: grid; place-items: center; padding: 24px; }
    .login-card { width: min(100%, 420px); background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: var(--radius-lg); padding: 32px; box-shadow: var(--shadow-xs); }
    .brand { display: flex; align-items: center; gap: 8px; color: var(--text-primary); font-size: 16px; font-weight: 700; letter-spacing: -0.02em; }
    .brand small { color: var(--text-muted); font-size: 10px; font-weight: 600; letter-spacing: 0.06em; }
    .brand-mark { width: 28px; height: 28px; display: grid; place-items: center; background: var(--accent); color: #fff; border-radius: var(--radius-md); font-size: 15px; }
    .eyebrow { margin-top: 32px; color: var(--accent-text); font-size: 11px; font-weight: 700; letter-spacing: 0.06em; }
    h1 { margin-top: 6px; color: var(--text-primary); font-size: 26px; letter-spacing: -0.025em; }
    .intro { margin-top: 6px; color: var(--text-muted); font-size: 13px; }
    form { display: grid; gap: 6px; margin-top: 22px; }
    label { color: var(--text-secondary); font-weight: 600; font-size: 12px; }
    input { width: 100%; min-height: 40px; margin-bottom: 10px; padding: 0 12px; border: 1px solid var(--border-default); border-radius: var(--radius-md); font: inherit; font-size: 13px; background: var(--bg-surface); color: var(--text-primary); }
    input:focus-visible { outline: 0; border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
    button { min-height: 40px; border: 0; border-radius: var(--radius-md); background: var(--accent); color: #fff; font: inherit; font-size: 13px; font-weight: 600; cursor: pointer; transition: background 0.12s ease; }
    button:hover:not(:disabled) { background: var(--accent-hover); }
    button:disabled { opacity: 0.65; cursor: wait; }
    .link-btn { background: transparent; color: var(--text-secondary); min-height: 32px; font-weight: 500; }
    .link-btn:hover:not(:disabled) { background: var(--bg-subtle); color: var(--text-primary); }
    .error { margin-bottom: 6px; padding: 8px 10px; border: 1px solid var(--rose-border); border-radius: var(--radius-md); background: var(--rose-bg); color: var(--rose-text); font-size: 12px; }
    .status { color: var(--text-muted); font-size: 12px; }
    @media (max-width: 480px) { .login-card { padding: 24px; } }
  `]
})
export class LoginComponent {
  private readonly auth = inject(LocalAuthService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  readonly busy = signal(false);
  readonly error = signal('');
  readonly invalidCredentials = signal(false);
  readonly changingPassword = signal(false);
  username = '';
  password = '';
  newPassword = '';
  confirmPassword = '';
  private currentPassword = '';

  submit(): void {
    if (this.busy() || !this.username || !this.password) return;
    this.busy.set(true);
    this.error.set('');
    this.invalidCredentials.set(false);
    this.auth.login(this.username, this.password).pipe(finalize(() => this.busy.set(false))).subscribe({
      next: user => {
        if (user.mustChangePassword) {
          this.currentPassword = this.password;
          this.password = '';
          this.changingPassword.set(true);
          return;
        }
        this.password = '';
        this.continueToApp();
      },
      error: (error: HttpErrorResponse) => {
        this.invalidCredentials.set(error.status === 401);
        this.error.set(error.status === 401
          ? 'Unable to sign in. Check your credentials or try again later.'
          : 'Sign-in service unavailable. Please try again.');
      }
    });
  }

  submitPasswordChange(): void {
    if (this.busy()) return;
    if (!this.newPassword || !this.confirmPassword) {
      this.error.set('Enter and confirm your new password.');
      return;
    }
    if (this.newPassword !== this.confirmPassword) {
      this.error.set('New passwords do not match.');
      return;
    }
    if (this.newPassword === this.currentPassword) {
      this.error.set('New password must be different from your current password.');
      return;
    }
    this.busy.set(true);
    this.error.set('');
    this.auth.changePassword(this.currentPassword, this.newPassword)
      .pipe(finalize(() => this.busy.set(false)))
      .subscribe({
        next: () => {
          this.currentPassword = '';
          this.newPassword = '';
          this.confirmPassword = '';
          this.continueToApp();
        },
        error: (error: HttpErrorResponse) => {
          this.error.set(typeof error.error?.detail === 'string'
            ? error.error.detail
            : 'Unable to update password. Please try again.');
        }
      });
  }

  continueToApp(): void {
    this.currentPassword = '';
    this.newPassword = '';
    this.confirmPassword = '';
    const returnUrl = this.route.snapshot.queryParamMap.get('returnUrl');
    const destination = returnUrl && /^\/(?![/\\])/.test(returnUrl)
      && !/^\/login(?:[/?#]|$)/.test(returnUrl) ? returnUrl : '/orders';
    void this.router.navigateByUrl(destination, { replaceUrl: true });
  }
}
