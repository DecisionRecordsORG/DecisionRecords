import { ComponentFixture, TestBed } from '@angular/core/testing';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { HttpClient, provideHttpClient } from '@angular/common/http';
import { inject } from '@angular/core';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { Space, Subscription } from '../../models/decision.model';
import { AuthService } from '../../services/auth.service';
import { NotificationSpacesComponent } from './notification-spaces.component';

/** The "Spaces" part of Notification preferences: which spaces decision emails are about. */
describe('NotificationSpacesComponent', () => {
  let fixture: ComponentFixture<NotificationSpacesComponent>;
  let component: NotificationSpacesComponent;
  let http: HttpTestingController;
  let saved: Subscription[];

  function space(id: number, name: string, isDefault = false): Space {
    return {
      id, tenant_id: 1, name, description: null, is_default: isDefault,
      visibility_policy: 'tenant_visible' as Space['visibility_policy'], created_by_id: null, created_at: ''
    };
  }

  const GENERAL = space(1, 'General', true);
  const FINANCE = space(2, 'Finance');
  const PEOPLE = space(3, 'People');

  function preferences(extra: Partial<Subscription> = {}): Subscription {
    return {
      notify_on_create: true, notify_on_update: false, notify_on_status_change: true,
      space_scope: 'all', space_ids: [], spaces_no_longer_exist: false, ...extra
    };
  }

  async function open(subscription: Subscription, spaces: Space[]): Promise<void> {
    await TestBed.configureTestingModule({
      imports: [NotificationSpacesComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        // The real AuthService reads the session when it starts; only its save is used here
        {
          provide: AuthService,
          useFactory: () => {
            const client = inject(HttpClient);
            return { updateSubscription: (body: Partial<Subscription>) => client.put('/api/user/subscription', body) };
          }
        }
      ]
    }).compileComponents();
    fixture = TestBed.createComponent(NotificationSpacesComponent);
    component = fixture.componentInstance;
    http = TestBed.inject(HttpTestingController);
    saved = [];
    component.saved.subscribe(value => saved.push(value));
    fixture.componentRef.setInput('subscription', subscription);
    fixture.detectChanges();
    http.expectOne({ method: 'GET', url: '/api/spaces' }).flush(spaces);
    fixture.detectChanges();
  }

  function element(testId: string): HTMLElement | null {
    return fixture.nativeElement.querySelector(`[data-testid="${testId}"]`);
  }

  function radioChecked(testId: string): boolean {
    return (element(testId)!.querySelector('input') as HTMLInputElement).checked;
  }

  function choose(testId: string): void {
    (element(testId)!.querySelector('input') as HTMLInputElement).click();
    fixture.detectChanges();
  }

  function boxChecked(spaceId: number): boolean {
    return (element(`notify-space-${spaceId}`)!.querySelector('input') as HTMLInputElement).checked;
  }

  function tick(spaceId: number): void {
    (element(`notify-space-${spaceId}`)!.querySelector('input') as HTMLInputElement).click();
    fixture.detectChanges();
  }

  function expectSave(body: unknown, answer: Subscription): void {
    const request = http.expectOne({ method: 'PUT', url: '/api/user/subscription' });
    expect(request.request.body).toEqual(body);
    request.flush(answer);
    fixture.detectChanges();
  }

  afterEach(() => http.verify());

  it('is hidden when the organisation has only its default space', async () => {
    await open(preferences(), [GENERAL]);
    expect(element('notify-spaces')).toBeNull();
  });

  it('shows All spaces chosen by default, in a fieldset with a legend, and no space list', async () => {
    await open(preferences(), [GENERAL, FINANCE]);
    const part = element('notify-spaces')!;
    expect(part.tagName).toBe('FIELDSET');
    expect(part.querySelector('legend')!.textContent).toContain('Spaces');
    expect(radioChecked('notify-spaces-all')).toBeTrue();
    expect(radioChecked('notify-spaces-selected')).toBeFalse();
    expect(element('notify-space-2')).toBeNull();
  });

  it('shows the chosen spaces ticked', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2] }), [GENERAL, FINANCE, PEOPLE]);
    expect(radioChecked('notify-spaces-selected')).toBeTrue();
    expect(boxChecked(1)).toBeFalse();
    expect(boxChecked(2)).toBeTrue();
    expect(boxChecked(3)).toBeFalse();
    expect(element('notify-space-2')!.textContent).toContain('Finance');
  });

  it('saves nothing when choosing spaces until one is ticked, then saves the ticked spaces', async () => {
    await open(preferences(), [GENERAL, FINANCE, PEOPLE]);
    choose('notify-spaces-selected');
    http.expectNone({ method: 'PUT', url: '/api/user/subscription' });
    expect(element('notify-spaces-none')!.textContent).toContain(
      'You still get emails about every space until you tick at least one.');

    tick(3);
    expectSave({ space_scope: 'selected', space_ids: [3] }, preferences({ space_scope: 'selected', space_ids: [3] }));
    expect(saved.length).toBe(1);
    expect(element('notify-spaces-none')).toBeNull();

    tick(2);
    expectSave({ space_scope: 'selected', space_ids: [3, 2] },
      preferences({ space_scope: 'selected', space_ids: [2, 3] }));
    expect(boxChecked(2)).toBeTrue();
    expect(boxChecked(3)).toBeTrue();
  });

  it('does not save when the last space is unticked, and says which spaces still count', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2] }), [GENERAL, FINANCE]);
    tick(2);
    http.expectNone({ method: 'PUT', url: '/api/user/subscription' });
    expect(element('notify-spaces-none')!.textContent!.trim()).toBe(
      'You still get emails about Finance until you tick another space or choose all spaces.');
  });

  it('names every space still in force', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2, 3] }), [GENERAL, FINANCE, PEOPLE]);
    tick(2);
    expectSave({ space_scope: 'selected', space_ids: [3] }, preferences({ space_scope: 'selected', space_ids: [3] }));
    tick(3);
    expect(element('notify-spaces-none')!.textContent).toContain('You still get emails about People until');
    component.subscription = preferences({ space_scope: 'selected', space_ids: [2, 3] });
    // (a reassignment from the parent with a different saved choice: the unticked screen is kept)
    fixture.detectChanges();
    expect(element('notify-spaces-none')!.textContent).toContain('Finance and People');
  });

  it("keeps an unsaved choice when the parent's switch save passes the preferences again", async () => {
    await open(preferences(), [GENERAL, FINANCE]);
    choose('notify-spaces-selected');
    // The switches above saved: the parent hands over the server's answer, still "all"
    fixture.componentRef.setInput('subscription', preferences({ notify_on_update: true }));
    fixture.detectChanges();
    expect(radioChecked('notify-spaces-selected')).toBeTrue();
    expect(element('notify-space-2')).not.toBeNull();
    tick(2);
    expectSave({ space_scope: 'selected', space_ids: [2] }, preferences({ space_scope: 'selected', space_ids: [2] }));
  });

  it('keeps the keyboard focus on a ticked checkbox while and after it is saved', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2] }), [GENERAL, FINANCE, PEOPLE]);
    const box = element('notify-space-3')!.querySelector('input') as HTMLInputElement;
    box.focus();
    box.click();
    fixture.detectChanges();
    expect(box.disabled).toBeFalse();
    expect(document.activeElement).toBe(box);
    expectSave({ space_scope: 'selected', space_ids: [2, 3] },
      preferences({ space_scope: 'selected', space_ids: [2, 3] }));
    expect(document.activeElement).toBe(element('notify-space-3')!.querySelector('input'));
    expect(boxChecked(3)).toBeTrue();
  });

  it('sends a change made during a save once that save is answered', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2] }), [GENERAL, FINANCE, PEOPLE]);
    tick(3);
    const first = http.expectOne({ method: 'PUT', url: '/api/user/subscription' });
    tick(1);  // while the first save is on its way
    http.expectNone({ method: 'PUT', url: '/api/user/subscription' });
    first.flush(preferences({ space_scope: 'selected', space_ids: [2, 3] }));
    fixture.detectChanges();
    expect(boxChecked(1)).toBeTrue();  // the screen keeps the newer change
    expectSave({ space_scope: 'selected', space_ids: [2, 3, 1] },
      preferences({ space_scope: 'selected', space_ids: [1, 2, 3] }));
    expect([boxChecked(1), boxChecked(2), boxChecked(3)]).toEqual([true, true, true]);
  });

  it('ties the All spaces explanation to its radio button', async () => {
    await open(preferences(), [GENERAL, FINANCE]);
    const input = element('notify-spaces-all')!.querySelector('input')!;
    const hint = fixture.nativeElement.querySelector('#notify-spaces-all-hint');
    expect(input.getAttribute('aria-describedby')).toContain('notify-spaces-all-hint');
    expect(hint.textContent).toContain('Every decision in your organisation');
  });

  it('saves All spaces at once', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2] }), [GENERAL, FINANCE]);
    choose('notify-spaces-all');
    expectSave({ space_scope: 'all' }, preferences());
    expect(radioChecked('notify-spaces-all')).toBeTrue();
    expect(element('notify-space-2')).toBeNull();
    expect(saved[0].space_scope).toBe('all');
  });

  it('puts the saved choice back when the server refuses a change', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2] }), [GENERAL, FINANCE, PEOPLE]);
    tick(3);
    http.expectOne({ method: 'PUT', url: '/api/user/subscription' }).flush(
      { error: 'One or more of the chosen spaces do not exist in your organisation' },
      { status: 400, statusText: 'Bad Request' });
    fixture.detectChanges();
    expect(boxChecked(2)).toBeTrue();
    expect(boxChecked(3)).toBeFalse();
    expect(saved.length).toBe(0);
  });

  it('says plainly when every chosen space has been deleted, with nothing ticked', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [], spaces_no_longer_exist: true }),
      [GENERAL, FINANCE]);
    expect(radioChecked('notify-spaces-selected')).toBeTrue();
    const notice = element('notify-spaces-gone')!;
    expect(notice.getAttribute('role')).toBe('status');
    expect(notice.textContent).toContain('The spaces you chose have been deleted');
    expect(notice.textContent).toContain('not getting any emails about decisions');
    expect(boxChecked(1)).toBeFalse();
    expect(boxChecked(2)).toBeFalse();
    expect(element('notify-spaces-none')).toBeNull();
  });

  it('stays visible after its spaces were deleted, even with only the default space left', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [], spaces_no_longer_exist: true }), [GENERAL]);
    expect(element('notify-spaces')).not.toBeNull();
    expect(element('notify-spaces-gone')).not.toBeNull();
    expect(element('notify-space-1')).not.toBeNull();
  });

  it('labels every control so it can be reached by keyboard and read by a screen reader', async () => {
    await open(preferences({ space_scope: 'selected', space_ids: [2] }), [GENERAL, FINANCE]);
    const inputs = Array.from(fixture.nativeElement.querySelectorAll('input')) as HTMLInputElement[];
    expect(inputs.length).toBe(4);  // two choices, two spaces
    for (const input of inputs) {
      const label = fixture.nativeElement.querySelector(`label[for="${input.id}"]`);
      expect(label?.textContent?.trim()).toBeTruthy();
    }
    // Tab reaches the radio group once (the chosen option; arrow keys move between them) and every checkbox
    const radios = inputs.filter(input => input.type === 'radio');
    expect(radios.filter(input => input.tabIndex !== -1).length).toBe(1);
    expect(inputs.filter(input => input.type === 'checkbox').every(input => input.tabIndex !== -1)).toBeTrue();
    const group = fixture.nativeElement.querySelector('[role="group"]');
    expect(group.getAttribute('aria-labelledby')).toBe('notify-spaces-list-label');
  });
});
