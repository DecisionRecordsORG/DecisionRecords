import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of } from 'rxjs';

import { DecisionStatusPanelComponent } from './decision-status-panel.component';
import { Decision, GovernanceSettings, StatusRules } from '../../models/decision.model';

describe('DecisionStatusPanelComponent', () => {
  let fixture: ComponentFixture<DecisionStatusPanelComponent>;

  const LINK_REASON = 'FZV-056 is superseded by FZV-057. Remove that link to change its status.';

  function settings(authority: GovernanceSettings['status_change_authority']): GovernanceSettings {
    return { status_change_authority: authority, status_change_note_required: false, accepted_text_policy: 'editable' };
  }

  function rules(overrides: Partial<StatusRules> = {}): StatusRules {
    return {
      status: 'superseded',
      can_change_status: false,
      allowed_statuses: [],
      cannot_change_status_reason: LINK_REASON,
      note_required: false,
      note_max_length: 500,
      text_locked: false,
      text_locked_reason: null,
      superseded_by: [{ id: 57, display_id: 'FZV-057', title: 'Newer', relationship_id: 9 }],
      superseded_without_link: false,
      can_undo_supersede: true,
      settings: settings('members'),
      ...overrides
    };
  }

  function render(statusRules: StatusRules, readOnly = false): HTMLElement {
    fixture = TestBed.createComponent(DecisionStatusPanelComponent);
    const decision: Decision = {
      id: 56, display_id: 'FZV-056', title: 'Older', context: '', decision: '', consequences: '',
      status: statusRules.status, created_at: '', updated_at: '', status_rules: statusRules
    };
    fixture.componentInstance.decision = decision;
    fixture.componentInstance.tenant = 'example.org';
    fixture.componentInstance.readOnly = readOnly;
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function byTestId(root: HTMLElement, id: string): HTMLElement | null {
    return root.querySelector(`[data-testid="${id}"]`);
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [DecisionStatusPanelComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: MatDialog, useValue: jasmine.createSpyObj('MatDialog', ['open']) },
        { provide: MatSnackBar, useValue: jasmine.createSpyObj('MatSnackBar', ['open']) }
      ]
    }).compileComponents();
  });

  it('offers Undo without repeating "Remove that link" in words', () => {
    const root = render(rules());
    expect(byTestId(root, 'superseded-line')?.textContent).toContain('FZV-057');
    expect(byTestId(root, 'undo-supersede-button')).not.toBeNull();
    expect(byTestId(root, 'change-status-reason')).toBeNull();
    expect(byTestId(root, 'undo-supersede-who')).toBeNull();
    expect(root.textContent).not.toContain('Remove that link');
  });

  it('says who can undo when this person cannot (stewards)', () => {
    const root = render(rules({ can_undo_supersede: false, settings: settings('stewards') }));
    expect(byTestId(root, 'undo-supersede-button')).toBeNull();
    expect(byTestId(root, 'undo-supersede-who')?.textContent?.trim())
      .toBe('Only an admin or a steward can undo this by removing the link from FZV-057.');
    expect(root.textContent).not.toContain('Remove that link');
  });

  it('names the owner too under owner and stewards', () => {
    const root = render(rules({ can_undo_supersede: false, settings: settings('owner_and_stewards') }));
    expect(byTestId(root, 'undo-supersede-who')?.textContent)
      .toContain("Only this decision's owner, an admin or a steward can undo this");
  });

  it('shows a superseded record without a link (its superseder deleted) with Change status available', () => {
    const root = render(rules({
      can_change_status: true,
      allowed_statuses: ['proposed', 'accepted', 'archived'],
      cannot_change_status_reason: null,
      superseded_by: [],
      superseded_without_link: true,
      can_undo_supersede: false
    }));
    expect(byTestId(root, 'decision-status')?.textContent).toContain('Superseded');
    expect(byTestId(root, 'superseded-line')).toBeNull();
    expect(byTestId(root, 'superseded-by-link')).toBeNull();
    expect(byTestId(root, 'undo-supersede-button')).toBeNull();
    expect(byTestId(root, 'superseded-without-link')).not.toBeNull();
    const button = byTestId(root, 'change-status-button') as HTMLButtonElement;
    expect(button).not.toBeNull();
    expect(button.disabled).toBeFalse();
  });

  it('shows the authority reason for a decision that is not superseded', () => {
    const refusal = 'You cannot change the status of FZV-056: in this organisation only admins and stewards may. Ask one of them.';
    const root = render(rules({
      status: 'proposed', superseded_by: [], can_undo_supersede: false,
      cannot_change_status_reason: refusal, settings: settings('stewards')
    }));
    expect(byTestId(root, 'change-status-reason')?.textContent?.trim()).toBe(refusal);
    expect((byTestId(root, 'change-status-button') as HTMLButtonElement).disabled).toBeTrue();
  });

  it('shows nothing to act on for a master account', () => {
    const root = render(rules({ can_undo_supersede: false }), true);
    expect(byTestId(root, 'change-status-button')).toBeNull();
    expect(byTestId(root, 'undo-supersede-who')).toBeNull();
  });

  describe('unsaved edits in the host form', () => {
    function changeable(): StatusRules {
      return rules({ status: 'proposed', can_change_status: true, allowed_statuses: ['accepted', 'archived'],
                     cannot_change_status_reason: null, superseded_by: [], can_undo_supersede: false });
    }

    it('asks the host first and opens nothing when the person cancels', () => {
      render(changeable());
      const dialog = TestBed.inject(MatDialog) as jasmine.SpyObj<MatDialog>;
      const asked = jasmine.createSpy('beforeAction').and.returnValue(of(null));
      fixture.componentInstance.beforeAction = asked;

      fixture.componentInstance.changeStatus();

      expect(asked).toHaveBeenCalled();
      expect(dialog.open).not.toHaveBeenCalled();
    });

    it('opens Change status on the decision the host gives back (after saving)', () => {
      render(changeable());
      const dialog = TestBed.inject(MatDialog) as jasmine.SpyObj<MatDialog>;
      dialog.open.and.returnValue({ afterClosed: () => of(undefined) } as any);
      const saved = { ...fixture.componentInstance.decision, title: 'Saved title' };
      fixture.componentInstance.beforeAction = () => of(saved);

      fixture.componentInstance.changeStatus('accepted');

      expect((dialog.open.calls.mostRecent().args[1] as any).data).toEqual(
        { mode: 'change', decision: saved, preset: 'accepted' });
    });

    it('asks the host before Undo too', () => {
      render(rules());
      const dialog = TestBed.inject(MatDialog) as jasmine.SpyObj<MatDialog>;
      const asked = jasmine.createSpy('beforeAction').and.returnValue(of(null));
      fixture.componentInstance.beforeAction = asked;

      fixture.componentInstance.undoSupersede();

      expect(asked).toHaveBeenCalled();
      expect(dialog.open).not.toHaveBeenCalled();
    });
  });
});
