import { Inject, Injectable, PLATFORM_ID, signal, computed } from '@angular/core';
import { isPlatformBrowser } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { Observable, tap, catchError, of, BehaviorSubject, switchMap, map } from 'rxjs';
import { User, MasterAccount, SSOConfig, Subscription } from '../models/decision.model';

export interface CurrentUser {
  user: User | MasterAccount | null;
  isMaster: boolean;
}

@Injectable({
  providedIn: 'root'
})
export class AuthService {
  private apiUrl = '/api';

  private currentUserSubject = new BehaviorSubject<CurrentUser | null>(null);
  currentUser$ = this.currentUserSubject.asObservable();

  private isLoadingSubject = new BehaviorSubject<boolean>(true);
  isLoading$ = this.isLoadingSubject.asObservable();

  constructor(
    private http: HttpClient,
    @Inject(PLATFORM_ID) private platformId: object
  ) {
    if (isPlatformBrowser(this.platformId)) {
      this.loadCurrentUser().subscribe();
    } else {
      this.isLoadingSubject.next(false);
    }
  }

  get currentUser(): CurrentUser | null {
    return this.currentUserSubject.value;
  }

  get isAuthenticated(): boolean {
    return this.currentUser !== null && this.currentUser.user !== null;
  }

  get isMasterAccount(): boolean {
    return this.currentUser?.isMaster ?? false;
  }

  get isAdmin(): boolean {
    if (this.isMasterAccount) return true;
    const user = this.currentUser?.user as User;
    return user?.is_admin ?? false;
  }

  /**
   * Check if user can delete decisions (ADMIN or STEWARD role).
   * Master accounts cannot delete decisions.
   */
  get canDeleteDecisions(): boolean {
    if (this.isMasterAccount) return false;
    const user = this.currentUser?.user as User;
    if (!user) return false;
    return user.global_role === 'admin' || user.global_role === 'steward';
  }

  /**
   * Whether the person may create a space: their membership role is admin,
   * steward or provisional admin, the same check as POST /api/spaces
   * (steward_or_admin_required). The master account has no organisation and
   * no spaces, so it cannot.
   */
  get canCreateSpaces(): boolean {
    if (this.isMasterAccount) return false;
    const user = this.currentUser?.user as User;
    if (!user) return false;
    const role = user.membership?.global_role ?? user.global_role;
    return role === 'admin' || role === 'steward' || role === 'provisional_admin';
  }

  /**
   * Check if user needs to complete credential setup (no passkey and no password).
   * Users in this state should not be able to access the app.
   */
  get needsCredentialSetup(): boolean {
    if (this.isMasterAccount) return false;
    const user = this.currentUser?.user as User;
    if (!user) return false;
    // OAuth users (sso, oidc) don't need passkey/password - OAuth is their auth method
    if (user.auth_type === 'sso' || user.auth_type === 'oidc') {
      return false;
    }
    return !user.has_passkey && !user.has_password;
  }

  /**
   * Check if user is in setup mode (completing first credential setup after signup).
   * Setup mode users have limited access - only profile page for credential setup.
   */
  get isInSetupMode(): boolean {
    if (this.isMasterAccount) return false;
    const user = this.currentUser?.user as any;
    return user?.setup_mode === true;
  }

  loadCurrentUser(): Observable<CurrentUser | null> {
    if (!isPlatformBrowser(this.platformId)) {
      this.currentUserSubject.next(null);
      this.isLoadingSubject.next(false);
      return of(null);
    }

    this.isLoadingSubject.next(true);
    return this.http.get<User | MasterAccount>(`${this.apiUrl}/user/me`).pipe(
      map(user => {
        // Check if it's a master account (has username instead of email)
        const isMaster = 'username' in user && !('email' in user);
        const currentUser: CurrentUser = { user, isMaster };
        this.currentUserSubject.next(currentUser);
        this.isLoadingSubject.next(false);
        return currentUser;
      }),
      catchError(() => {
        this.currentUserSubject.next(null);
        this.isLoadingSubject.next(false);
        return of(null);
      })
    );
  }

  // Legacy method that fires and forgets - use loadCurrentUser() directly when you need the result
  refreshCurrentUser(): void {
    this.loadCurrentUser().subscribe();
  }

  getSSOConfigs(): Observable<SSOConfig[]> {
    return this.http.get<SSOConfig[]>(`${this.apiUrl}/auth/sso-configs`);
  }

  loginLocal(username: string, password: string): Observable<CurrentUser | null> {
    return this.http.post(`/auth/local`, { username, password }).pipe(
      switchMap(() => this.loadCurrentUser())
    );
  }

  logout(): Observable<any> {
    return this.http.post('/api/auth/logout', {}).pipe(
      tap(() => {
        this.currentUserSubject.next(null);
      })
    );
  }

  getSubscription(): Observable<Subscription> {
    return this.http.get<Subscription>(`${this.apiUrl}/user/subscription`);
  }

  /** Save some or all of the preferences: fields left out are kept as they are. */
  updateSubscription(subscription: Partial<Subscription>): Observable<Subscription> {
    return this.http.put<Subscription>(`${this.apiUrl}/user/subscription`, subscription);
  }

  changeMasterPassword(currentPassword: string, newPassword: string): Observable<any> {
    return this.http.put(`${this.apiUrl}/master/password`, {
      current_password: currentPassword,
      new_password: newPassword
    });
  }
}
