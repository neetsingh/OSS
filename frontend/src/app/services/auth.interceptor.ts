import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject, Injector } from '@angular/core';
import { catchError, throwError } from 'rxjs';
import { LocalAuthService, SESSION_STORAGE_KEY } from './local-auth.service';

const apiOrigin = 'http://localhost:8000';

export const authInterceptor: HttpInterceptorFn = (request, next) => {
  const url = new URL(request.url, document.baseURI);
  const token = sessionStorage.getItem(SESSION_STORAGE_KEY);
  if (url.origin !== apiOrigin || !token || url.pathname === '/auth/login') {
    return next(request);
  }
  const injector = inject(Injector);
  const authenticated = request.clone({ setHeaders: { Authorization: `Bearer ${token}` } });
  return next(authenticated).pipe(catchError((error: unknown) => {
    if (error instanceof HttpErrorResponse && error.status === 401 &&
        !url.pathname.startsWith('/auth/') && sessionStorage.getItem(SESSION_STORAGE_KEY) === token) {
      injector.get(LocalAuthService).sessionExpired();
    }
    return throwError(() => error);
  }));
};
