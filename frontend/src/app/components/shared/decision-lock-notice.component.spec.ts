import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';

import { DecisionLockNoticeComponent } from './decision-lock-notice.component';
import { StatusRules } from '../../models/decision.model';

describe('DecisionLockNoticeComponent', () => {
  let fixture: ComponentFixture<DecisionLockNoticeComponent>;

  const LOCKED = 'DR-42 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.';
  const NO_AUTHORITY = "You cannot change the status of DR-42: in this organisation only the decision's owner, admins and stewards may. Ask one of them.";

  function rules(overrides: Partial<StatusRules> = {}): StatusRules {
    return {
      status: 'accepted',
      can_change_status: true,
      allowed_statuses: ['archived', 'proposed'],
      cannot_change_status_reason: null,
      note_required: false,
      note_max_length: 500,
      text_locked: true,
      text_locked_reason: LOCKED,
      superseded_by: [],
      superseded_without_link: false,
      can_undo_supersede: false,
      can_supersede: true,
      can_change_owner: true,
      cannot_change_owner_reason: null,
      settings: { status_change_authority: 'owner_and_stewards', status_change_note_required: false, accepted_text_policy: 'locked' },
      ...overrides
    };
  }

  function render(statusRules: StatusRules): HTMLElement {
    fixture = TestBed.createComponent(DecisionLockNoticeComponent);
    fixture.componentInstance.rules = statusRules;
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function byTestId(root: HTMLElement, id: string): HTMLElement | null {
    return root.querySelector(`[data-testid="${id}"]`);
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [DecisionLockNoticeComponent, NoopAnimationsModule]
    }).compileComponents();
  });

  it('offers Reopen and Supersede to a person who may do both', () => {
    const root = render(rules());
    const reopen = byTestId(root, 'lock-reopen-button') as HTMLButtonElement;
    expect(reopen.disabled).toBeFalse();
    expect(reopen.getAttribute('aria-describedby')).toBeNull();
    expect(byTestId(root, 'lock-supersede-button')).not.toBeNull();
    expect(byTestId(root, 'lock-reopen-reason')).toBeNull();
  });

  it('shows why Reopen is disabled as visible text the button is described by', () => {
    const root = render(rules({ can_change_status: false, allowed_statuses: [], cannot_change_status_reason: NO_AUTHORITY,
                                can_supersede: false }));
    const reopen = byTestId(root, 'lock-reopen-button') as HTMLButtonElement;
    const reason = byTestId(root, 'lock-reopen-reason') as HTMLElement;
    expect(reopen.disabled).toBeTrue();
    expect(reason.textContent?.trim()).toBe(NO_AUTHORITY);
    expect(reopen.getAttribute('aria-describedby')).toBe(reason.id);
  });

  it('hides Supersede from a person who would be refused', () => {
    const root = render(rules({ can_supersede: false }));
    expect(byTestId(root, 'lock-supersede-button')).toBeNull();
  });

  it('says the owner can still be changed only when this person may change it', () => {
    let root = render(rules());
    expect(byTestId(root, 'text-lock-detail')?.textContent?.trim())
      .toBe('The owner, spaces, type and relationships can still be changed.');

    fixture.destroy();
    root = render(rules({ can_change_owner: false, cannot_change_owner_reason: 'No.' }));
    expect(byTestId(root, 'text-lock-detail')?.textContent?.trim())
      .toBe('The spaces, type and relationships can still be changed.');
    expect(root.textContent).not.toContain('The owner');
  });

  it('shows no actions to a read-only viewer', () => {
    fixture = TestBed.createComponent(DecisionLockNoticeComponent);
    fixture.componentInstance.rules = rules();
    fixture.componentInstance.readOnly = true;
    fixture.detectChanges();
    const root = fixture.nativeElement as HTMLElement;
    expect(byTestId(root, 'lock-reopen-button')).toBeNull();
    expect(byTestId(root, 'lock-supersede-button')).toBeNull();
  });
});
