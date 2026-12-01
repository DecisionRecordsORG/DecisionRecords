import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { BehaviorSubject } from 'rxjs';
import { AnalyticsConsentService } from '../../services/analytics-consent.service';
import { CookieConsentComponent, CookieConsentStatus, PRIVACY_POLICY_URL } from './cookie-consent.component';

/** The usage statistics notice: what it says is what the browser does. */
describe('CookieConsentComponent', () => {
  let fixture: ComponentFixture<CookieConsentComponent>;
  let choice$: BehaviorSubject<CookieConsentStatus>;
  let consent: jasmine.SpyObj<AnalyticsConsentService> & { choice$: BehaviorSubject<CookieConsentStatus>; choice: CookieConsentStatus };

  async function open(stored: CookieConsentStatus): Promise<void> {
    choice$ = new BehaviorSubject<CookieConsentStatus>(stored);
    consent = Object.assign(jasmine.createSpyObj<AnalyticsConsentService>('AnalyticsConsentService', ['answerNotice']), {
      choice$,
      get choice() { return choice$.value; }
    }) as any;
    consent.answerNotice.and.callFake((answer: 'accepted' | 'rejected') => choice$.next(answer));
    await TestBed.configureTestingModule({
      imports: [CookieConsentComponent, NoopAnimationsModule],
      providers: [{ provide: AnalyticsConsentService, useValue: consent }]
    }).compileComponents();
    fixture = TestBed.createComponent(CookieConsentComponent);
    fixture.detectChanges();
  }

  function element(testId: string): HTMLElement | null {
    return fixture.nativeElement.querySelector(`[data-testid="${testId}"]`);
  }

  function text(testId: string): string {
    return (element(testId)?.textContent || '').replace(/\s+/g, ' ').trim();
  }

  it('says exactly what is counted and that nothing is sent without an answer', async () => {
    await open(null);

    expect(text('analytics-notice-title')).toBe('Usage statistics');
    expect(text('analytics-notice-text')).toBe(
      'May we count how you use the app? If you accept, this browser tells our statistics service which pages ' +
      'you open and that you clicked something, never the text you clicked or typed, and keeps a random ' +
      'identifier in its storage for this. Nothing is sent unless you accept. You can change your answer at ' +
      'any time under Profile, Privacy & Data. Privacy policy'
    );
  });

  it('no longer makes the claims that were not true', async () => {
    await open(null);

    const all = fixture.nativeElement.textContent as string;
    expect(all).not.toContain('Cookie Notice');
    expect(all).not.toContain('analytics cookies');
    expect(all).not.toContain('No personal data is shared with third parties');
  });

  it('links to the privacy policy in a new tab', async () => {
    await open(null);

    const link = element('analytics-notice-privacy') as HTMLAnchorElement;
    expect(link.textContent!.trim()).toBe('Privacy policy');
    expect(link.getAttribute('href')).toBe('https://decisionrecords.org/privacy');
    expect(PRIVACY_POLICY_URL).toBe('https://decisionrecords.org/privacy');
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toContain('noopener');
  });

  it('accepting answers the notice and hides it', async () => {
    await open(null);
    const emitted: CookieConsentStatus[] = [];
    fixture.componentInstance.consentChanged.subscribe(value => emitted.push(value));

    (element('analytics-notice-accept') as HTMLButtonElement).click();
    fixture.detectChanges();

    expect(consent.answerNotice).toHaveBeenCalledOnceWith('accepted');
    expect(emitted).toEqual(['accepted']);
    expect(element('analytics-notice-title')).toBeNull();
  });

  it('rejecting answers the notice and hides it', async () => {
    await open(null);

    (element('analytics-notice-reject') as HTMLButtonElement).click();
    fixture.detectChanges();

    expect(consent.answerNotice).toHaveBeenCalledOnceWith('rejected');
    expect(element('analytics-notice-title')).toBeNull();
  });

  it('is not shown once answered', async () => {
    await open('rejected');

    expect(element('analytics-notice-title')).toBeNull();
  });
  describe('room below the page', () => {
    function spacer(): HTMLElement | null {
      return fixture.nativeElement.querySelector('.cookie-consent-spacer');
    }

    it('keeps a spacer as high as the banner at the end of the page while the notice is shown', async () => {
      await open(null);
      await new Promise((resolve) => setTimeout(resolve));
      const banner = fixture.nativeElement.querySelector('.cookie-consent-banner') as HTMLElement;
      expect(banner.offsetHeight).toBeGreaterThan(0);
      expect(spacer()?.style.height).toBe(`${banner.offsetHeight}px`);
      expect(spacer()?.getAttribute('aria-hidden')).toBe('true');
    });

    it('removes the spacer once the notice is answered', async () => {
      await open(null);
      await new Promise((resolve) => setTimeout(resolve));
      (element('analytics-notice-reject') as HTMLButtonElement).click();
      fixture.detectChanges();
      expect(spacer()).toBeNull();
    });

    it('has no spacer when the notice was answered before', async () => {
      await open('rejected');
      expect(spacer()).toBeNull();
    });

    describe('measuring after the view has drawn', () => {
      const original = (window as any).ResizeObserver;
      let observersCreated = 0;

      beforeEach(() => {
        observersCreated = 0;
        (window as any).ResizeObserver = class {
          constructor() { observersCreated++; }
          observe(): void {}
          unobserve(): void {}
          disconnect(): void {}
        };
      });

      afterEach(() => {
        (window as any).ResizeObserver = original;
      });

      it('starts no ResizeObserver once it is destroyed before the waiting measurement runs', async () => {
        await open(null);
        // The measurement waits for the view; the component goes away first
        fixture.destroy();
        await new Promise((resolve) => setTimeout(resolve));
        expect(observersCreated).toBe(0);
      });

      it('still measures the banner when it is not destroyed', async () => {
        await open(null);
        await new Promise((resolve) => setTimeout(resolve));
        expect(observersCreated).toBe(1);
      });
    });
  });
});
