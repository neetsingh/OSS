import { inject } from '@angular/core';
import { toObservable } from '@angular/core/rxjs-interop';
import { CanActivateChildFn, CanActivateFn, Router } from '@angular/router';
import { filter, map, take } from 'rxjs';
import { LocalAuthService } from './services/local-auth.service';

export const requireSession: CanActivateChildFn = (_route, state) => {
  const auth = inject(LocalAuthService);
  const router = inject(Router);
  return toObservable(auth.state).pipe(
    filter(status => status === 'signedIn' || status === 'signedOut'),
    take(1),
    map(status => status === 'signedIn' || router.createUrlTree(['/login'], {
      queryParams: { returnUrl: state.url }
    }))
  );
};

export const redirectSignedIn: CanActivateFn = () => {
  const auth = inject(LocalAuthService);
  const router = inject(Router);
  return toObservable(auth.state).pipe(
    filter(status => status === 'signedIn' || status === 'signedOut'),
    take(1),
    map(status => status === 'signedOut' || router.createUrlTree(['/orders']))
  );
};
