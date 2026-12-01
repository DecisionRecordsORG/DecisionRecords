import { Component, ElementRef, Inject, OnInit, OnDestroy, Output, EventEmitter, PLATFORM_ID } from '@angular/core';
import { Subscription } from 'rxjs';
import { CommonModule, isPlatformBrowser } from '@angular/common';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { AnalyticsConsentService, ANALYTICS_CHOICE_KEY } from '../../services/analytics-consent.service';

const COOKIE_CONSENT_KEY = ANALYTICS_CHOICE_KEY;

/**
 * The hosted service's privacy policy. The notice is shown only where the
 * installation has usage statistics (Enterprise, app.component.ts), so a
 * Community build never shows this link.
 */
export const PRIVACY_POLICY_URL = 'https://decisionrecords.org/privacy';

export type CookieConsentStatus = 'accepted' | 'rejected' | null;

@Component({
  selector: 'app-cookie-consent',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule],
  template: `
    @if (showBanner) {
      <div class="cookie-consent-banner">
        <div class="cookie-content">
          <mat-icon>bar_chart</mat-icon>
          <div class="cookie-text">
            <strong data-testid="analytics-notice-title">Usage statistics</strong>
            <p data-testid="analytics-notice-text">May we count how you use the app? If you accept, this browser tells our
               statistics service which pages you open and that you clicked something, never the text you clicked
               or typed, and keeps a random identifier in its storage for this. Nothing is sent unless you accept.
               You can change your answer at any time under Profile, Privacy &amp; Data.
               <a [href]="privacyPolicyUrl" target="_blank" rel="noopener" data-testid="analytics-notice-privacy">Privacy policy</a></p>
          </div>
        </div>
        <div class="cookie-actions">
          <button mat-stroked-button (click)="reject()" data-testid="analytics-notice-reject">Reject</button>
          <button mat-raised-button color="primary" (click)="accept()" data-testid="analytics-notice-accept">Accept</button>
        </div>
      </div>
      <!-- In the page flow, as high as the banner: the end of the page can be scrolled above it -->
      <div class="cookie-consent-spacer" aria-hidden="true"></div>
    }
  `,
  styles: [`
    .cookie-consent-banner {
      position: fixed;
      bottom: 0;
      left: 0;
      right: 0;
      background: #fff;
      border-top: 1px solid #e0e0e0;
      box-shadow: 0 -2px 8px rgba(0, 0, 0, 0.1);
      padding: 16px 24px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 24px;
      z-index: 1000;
    }

    .cookie-consent-spacer {
      flex-shrink: 0;
    }

    .cookie-content {
      display: flex;
      align-items: flex-start;
      gap: 12px;
    }

    .cookie-content mat-icon {
      color: #ff9800;
      margin-top: 2px;
    }

    .cookie-text {
      max-width: 600px;
    }

    .cookie-text strong {
      display: block;
      margin-bottom: 4px;
    }

    .cookie-text p {
      margin: 0;
      font-size: 13px;
      color: #666;
    }

    .cookie-text a {
      color: inherit;
      text-decoration: underline;
    }

    .cookie-actions {
      display: flex;
      gap: 8px;
      flex-shrink: 0;
    }

    @media (max-width: 600px) {
      .cookie-consent-banner {
        flex-direction: column;
        align-items: stretch;
      }
      .cookie-actions {
        justify-content: flex-end;
      }
    }
  `]
})
export class CookieConsentComponent implements OnInit, OnDestroy {
  @Output() consentChanged = new EventEmitter<CookieConsentStatus>();

  showBanner = false;
  readonly privacyPolicyUrl = PRIVACY_POLICY_URL;
  private choiceSubscription?: Subscription;
  private resizeObserver?: ResizeObserver;
  private reserveTimer?: ReturnType<typeof setTimeout>;
  private destroyed = false;

  constructor(
    private analyticsConsent: AnalyticsConsentService,
    private host: ElementRef<HTMLElement>,
    @Inject(PLATFORM_ID) private platformId: object
  ) {}

  ngOnInit(): void {
    // Follows the stored answer, so the notice also goes away when the
    // person answers through the "Analytics" switch on their profile
    this.choiceSubscription = this.analyticsConsent.choice$.subscribe(choice => {
      this.showBanner = choice === null;
      // After the view has drawn (or removed) the banner; a newer answer replaces a waiting one
      clearTimeout(this.reserveTimer);
      this.reserveTimer = setTimeout(() => this.reserveSpace());
    });
    const stored = this.analyticsConsent.choice;
    if (stored !== null) {
      this.consentChanged.emit(stored);
    }
  }

  ngOnDestroy(): void {
    this.destroyed = true;
    clearTimeout(this.reserveTimer);
    this.reserveTimer = undefined;
    this.choiceSubscription?.unsubscribe();
    this.resizeObserver?.disconnect();
    this.resizeObserver = undefined;
  }

  /**
   * The banner is fixed to the bottom of the window. While it is shown, a
   * spacer at the end of the page is as high as the banner, so the last
   * buttons of a page (Create Decision, Delete) can be scrolled above it and
   * clicked without answering first.
   */
  private reserveSpace(): void {
    this.reserveTimer = undefined;
    // Never observe anything once the component is gone
    if (this.destroyed || !isPlatformBrowser(this.platformId)) {
      return;
    }
    this.resizeObserver?.disconnect();
    this.resizeObserver = undefined;
    const banner = this.host.nativeElement.querySelector<HTMLElement>('.cookie-consent-banner');
    const spacer = this.host.nativeElement.querySelector<HTMLElement>('.cookie-consent-spacer');
    if (!this.showBanner || !banner || !spacer) {
      return;
    }
    const fit = () => { spacer.style.height = `${banner.offsetHeight}px`; };
    fit();
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(fit);
      this.resizeObserver.observe(banner);
    }
  }

  accept(): void {
    this.analyticsConsent.answerNotice('accepted');
    this.consentChanged.emit('accepted');
  }

  reject(): void {
    this.analyticsConsent.answerNotice('rejected');
    this.consentChanged.emit('rejected');
  }

  static getConsent(): CookieConsentStatus {
    try {
      if (typeof localStorage === 'undefined') return null;
      const value = localStorage.getItem(COOKIE_CONSENT_KEY);
      if (value === 'accepted' || value === 'rejected') return value;
    } catch {
      // Storage is blocked: treated as not answered
    }
    return null;
  }
}
