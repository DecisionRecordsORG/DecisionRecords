import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { of, throwError } from 'rxjs';

import { StatusChangeDialogComponent, StatusChangeDialogData } from './status-change-dialog.component';
import { DecisionService } from '../../services/decision.service';
import { Decision, StatusRules } from '../../models/decision.model';

describe('StatusChangeDialogComponent', () => {
  let fixture: ComponentFixture<StatusChangeDialogComponent>;
  let component: StatusChangeDialogComponent;
  let decisionService: jasmine.SpyObj<DecisionService>;
  let dialogRef: jasmine.SpyObj<MatDialogRef<StatusChangeDialogComponent>>;

  function rules(overrides: Partial<StatusRules> = {}): StatusRules {
    return {
      status: 'proposed',
      can_change_status: true,
      allowed_statuses: ['accepted', 'archived'],
      cannot_change_status_reason: null,
      note_required: false,
      note_max_length: 500,
      text_locked: false,
      text_locked_reason: null,
      superseded_by: [],
      superseded_without_link: false,
      can_undo_supersede: false,
      settings: { status_change_authority: 'members', status_change_note_required: false, accepted_text_policy: 'editable' },
      ...overrides
    };
  }

  function decision(statusRules: StatusRules): Decision {
    return {
      id: 19, display_id: 'FZV-019', title: 'Adopt a shared glossary', context: '', decision: '', consequences: '',
      status: statusRules.status, created_at: '', updated_at: '', status_rules: statusRules
    };
  }

  function open(data: StatusChangeDialogData): void {
    TestBed.overrideProvider(MAT_DIALOG_DATA, { useValue: data });
    fixture = TestBed.createComponent(StatusChangeDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  function text(): string {
    return (fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' ');
  }

  beforeEach(async () => {
    decisionService = jasmine.createSpyObj<DecisionService>('DecisionService', ['changeStatus', 'undoSupersede', 'getStatusRules']);
    dialogRef = jasmine.createSpyObj<MatDialogRef<StatusChangeDialogComponent>>('MatDialogRef', ['close']);
    await TestBed.configureTestingModule({
      imports: [StatusChangeDialogComponent, NoopAnimationsModule],
      providers: [
        { provide: DecisionService, useValue: decisionService },
        { provide: MatDialogRef, useValue: dialogRef },
        { provide: MAT_DIALOG_DATA, useValue: {} }
      ]
    }).compileComponents();
  });

  it('lists only the statuses allowed from here', () => {
    open({ mode: 'change', decision: decision(rules()) });
    const options = Array.from(fixture.nativeElement.querySelectorAll('mat-radio-button'))
      .map((option: any) => option.getAttribute('data-testid'));
    expect(options).toEqual(['status-option-accepted', 'status-option-archived']);
    expect(text()).not.toContain('Superseded');
  });

  it('presets Proposed for Reopen', () => {
    open({ mode: 'change', decision: decision(rules({ status: 'accepted', allowed_statuses: ['archived', 'proposed'] })), preset: 'proposed' });
    expect(component.selected).toBe('proposed');
    expect(text()).toContain('Proposed (reopen it)');
  });

  it('sends the status and the note, and closes with the decision', () => {
    open({ mode: 'change', decision: decision(rules()) });
    const updated = decision(rules({ status: 'accepted' }));
    decisionService.changeStatus.and.returnValue(of({ message: 'Status of FZV-019 changed from proposed to accepted', changed: true, previous_status: 'proposed', decision: updated }));
    component.selected = 'accepted';
    component.note = 'Agreed at the review';

    component.submit();

    expect(decisionService.changeStatus).toHaveBeenCalledWith(19, 'accepted', 'Agreed at the review');
    expect(dialogRef.close).toHaveBeenCalledWith({ decision: updated, message: 'Status of FZV-019 changed from proposed to accepted' });
  });

  it('demands the note when the organisation requires one', () => {
    open({ mode: 'change', decision: decision(rules({ note_required: true })) });
    component.selected = 'accepted';
    fixture.detectChanges();

    expect(component.canSubmit).toBeFalse();
    expect(text()).toContain('Note (required)');
    component.note = 'Because';
    expect(component.canSubmit).toBeTrue();
  });

  it('shows the server\'s refusal in the dialog and refreshes what may be chosen', () => {
    open({ mode: 'change', decision: decision(rules()) });
    const refusal = 'You cannot change the status of FZV-019: in this organisation only admins and stewards may. Ask one of them.';
    decisionService.changeStatus.and.returnValue(throwError(() => new HttpErrorResponse({ status: 403, error: { error: refusal, code: 'not_permitted' } })));
    decisionService.getStatusRules.and.returnValue(of(rules({ can_change_status: false, allowed_statuses: [], cannot_change_status_reason: refusal })));
    component.selected = 'accepted';

    component.submit();
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('[data-testid="status-dialog-error"]').textContent).toContain(refusal);
    expect(dialogRef.close).not.toHaveBeenCalled();
    expect(component.selected).toBeNull();
    expect(component.canSubmit).toBeFalse();
  });

  it('marks the note required after a note_required refusal', () => {
    open({ mode: 'change', decision: decision(rules()) });
    decisionService.changeStatus.and.returnValue(throwError(() => new HttpErrorResponse({
      status: 400, error: { error: 'A note is required in this organisation: say in a sentence why the status changes.', code: 'note_required' }
    })));
    component.selected = 'accepted';

    component.submit();

    expect(component.noteRequired).toBeTrue();
    expect(component.canSubmit).toBeFalse();
  });

  it('undoes a supersede with a note', () => {
    const superseded = rules({
      status: 'superseded', can_change_status: false, allowed_statuses: [], can_undo_supersede: true,
      superseded_by: [{ id: 57, display_id: 'FZV-057', title: 'Newer', relationship_id: 9 }]
    });
    open({ mode: 'undo', decision: decision(superseded) });
    decisionService.undoSupersede.and.returnValue(of({
      message: 'FZV-019 is no longer superseded; its status is accepted again.', previous_status: 'superseded',
      restored_status: 'accepted', removed_links: [{ id: 57, display_id: 'FZV-057' }], decision: decision(rules({ status: 'accepted' }))
    }));
    expect(text()).toContain('superseded by FZV-057');
    component.note = 'Linked by mistake';

    component.submit();

    expect(decisionService.undoSupersede).toHaveBeenCalledWith(19, 'Linked by mistake');
    expect(dialogRef.close).toHaveBeenCalled();
  });
});
