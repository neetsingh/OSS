import { Component } from '@angular/core';
import { RouterLink } from '@angular/router';

@Component({
  standalone: true,
  imports: [RouterLink],
  template: `
    <main id="main-content" tabindex="-1">
      <h1>Page not found</h1>
      <p>This page does not exist.</p>
      <a routerLink="/orders">Go to order lab</a>
    </main>
  `,
  styles: [`main { padding: 32px 2.5%; } p { margin: 12px 0; }`]
})
export class NotFoundComponent {}
