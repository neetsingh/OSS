import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { LoginComponent } from './login.component';
import { LocalAuthService } from '../../services/local-auth.service';
import { provideRouter } from '@angular/router';

describe('LoginComponent', () => {
  beforeEach(() => {
    sessionStorage.clear();
    TestBed.configureTestingModule({
      imports: [LoginComponent],
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()]
    });
  });

  afterEach(() => {
    TestBed.inject(HttpTestingController).verify();
    sessionStorage.clear();
  });

  it('displays invalid credentials and permits a retry', () => {
    const fixture = TestBed.createComponent(LoginComponent);
    const component = fixture.componentInstance;
    component.username = 'operator';
    component.password = 'incorrect';
    component.submit();
    TestBed.inject(HttpTestingController).expectOne('http://localhost:8000/auth/login')
      .flush({}, { status: 401, statusText: 'Unauthorized' });
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).querySelector('[role=alert]')?.textContent)
      .toContain('Unable to sign in');
    expect(component.busy()).toBe(false);
    expect(TestBed.inject(LocalAuthService).state()).toBe('signedOut');
  });
});
