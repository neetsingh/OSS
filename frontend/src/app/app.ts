import { Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { LocalAuthService } from './services/local-auth.service';

@Component({
  selector: 'app-root',
  standalone: true,
  imports: [RouterOutlet],
  template: `
    @if (auth.state() === 'checking') {
      <p role="status">Checking session…</p>
    } @else if (auth.state() === 'unavailable') {
      <main><p role="alert">Unable to check your session. Check the service and try again.</p>
      <button type="button" (click)="auth.restore()">Retry</button></main>
    } @else {
      <router-outlet></router-outlet>
    }
  `,
  styles: []
})
export class App {
  readonly auth = inject(LocalAuthService);
}
