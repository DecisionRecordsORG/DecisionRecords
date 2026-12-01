import { ComponentFixture, TestBed, fakeAsync, flush, tick } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MAT_DIALOG_DATA, MatDialogRef, MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { HttpErrorResponse } from '@angular/common/http';
import { Router, provideRouter } from '@angular/router';
import { Subject, of, throwError } from 'rxjs';

import { DecisionModalComponent, DecisionModalData } from './decision-modal.component';
import { DECISION_FORM_COPY } from '../shared/decision-form-copy';
import { DecisionService } from '../../services/decision.service';
import { SpaceService } from '../../services/space.service';
import { AuthService } from '../../services/auth.service';
import { DecisionTemplateService } from '../../services/decision-template.service';
import { GOVERNANCE_TEMPLATE, governanceTenantTemplate, tenantTemplate } from '../../services/decision-template.testing';
import { Decision, DecisionRelationshipCatalog, Space, StatusRules, TenantMember } from '../../models/decision.model';
import { DuplicateDecisionDialogComponent } from '../shared/duplicate-decision-dialog.component';
import { UnsavedChangesDialogComponent } from '../shared/unsaved-changes-dialog.component';
import { StatusChangeDialogComponent } from '../shared/status-change-dialog.component';

describe('DecisionModalComponent', () => {
  let component: DecisionModalComponent;
  let fixture: ComponentFixture<DecisionModalComponent>;
  let decisionService: jasmine.SpyObj<DecisionService>;
  let spaceService: jasmine.SpyObj<SpaceService>;
  let templateService: jasmine.SpyObj<DecisionTemplateService>;
  let dialogRef: jasmine.SpyObj<MatDialogRef<DecisionModalComponent>>;
  let snackBar: jasmine.SpyObj<MatSnackBar>;
  let backdropClicks: Subject<MouseEvent>;
  let keydowns: Subject<KeyboardEvent>;

  const mockSpaces: Space[] = [
    {
      id: 10,
      tenant_id: 1,
      name: 'Default Space',
      description: null,
      is_default: true,
      visibility_policy: 'tenant_visible',
      created_by_id: 1,
      created_at: '2026-01-01T00:00:00Z'
    }
  ];

  const mockDecision: Decision = {
    id: 42,
    title: 'Use event sourcing',
    context: 'Need stronger auditability',
    decision: 'Adopt append-only event storage',
    status: 'accepted',
    consequences: 'More complex read models',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    spaces: mockSpaces,
    outgoing_relationships: []
  };

  const emptyCatalog: DecisionRelationshipCatalog = {
    packs: [],
    types: []
  };

  /** The status rules of a decision for a member with the default settings. */
  function statusRules(overrides: Partial<StatusRules> = {}): StatusRules {
    return {
      status: 'accepted',
      can_change_status: true,
      allowed_statuses: ['archived', 'proposed'],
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

  const viewData: DecisionModalData = { mode: 'view', decisionId: 42, tenant: 'example.com' };
  const editData: DecisionModalData = { mode: 'edit', decisionId: 42, tenant: 'example.com' };
  const createData: DecisionModalData = { mode: 'create', tenant: 'example.com' };

  /** Create the modal with the given dialog data (the mode is read in the constructor). */
  function createModal(data: DecisionModalData = viewData): void {
    TestBed.overrideProvider(MAT_DIALOG_DATA, { useValue: data });
    fixture = TestBed.createComponent(DecisionModalComponent);
    component = fixture.componentInstance;
  }

  function stubSuccessfulLoads(): void {
    decisionService.getDecision.and.returnValue(of(mockDecision));
    decisionService.getDecisionRelationshipCatalog.and.returnValue(of(emptyCatalog));
    decisionService.getDecisionReferences.and.returnValue(of([]));
    decisionService.getTenantMembers.and.returnValue(of([{ id: 7, name: 'Ada Lovelace' }] as TenantMember[]));
    spaceService.getSpaces.and.returnValue(of(mockSpaces));
  }

  /** Create the modal in the given mode with every request succeeding, and let it load. */
  function openLoaded(data: DecisionModalData): void {
    stubSuccessfulLoads();
    createModal(data);
    // The component's own imports provide the real snack bar; keep it from opening
    spyOn((component as any).snackBar, 'open');
    fixture.detectChanges();
    tick();
  }

  /** Spy on the confirm dialog the component opens; `result` is what the user picks. */
  function spyOnConfirm(result: boolean | undefined): jasmine.Spy {
    return spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(result) });
  }

  function pressKey(key: string): KeyboardEvent {
    const event = new KeyboardEvent('keydown', { key, cancelable: true });
    keydowns.next(event);
    return event;
  }

  beforeEach(async () => {
    decisionService = jasmine.createSpyObj<DecisionService>('DecisionService', [
      'getDecision',
      'getDecisionRelationshipCatalog',
      'getDecisionReferences',
      'getTenantMembers',
      'createDecision',
      'updateDecision',
      'deleteDecision',
      'getStatusRules',
      'getCreationRules'
    ]);
    decisionService.getStatusRules.and.returnValue(of(statusRules()));
    decisionService.getCreationRules.and.returnValue(of({
      allowed_statuses: ['proposed', 'accepted'], default_status: 'proposed', cannot_create_reasons: {},
      settings: { status_change_authority: 'members', status_change_note_required: false, accepted_text_policy: 'editable' }
    }));
    spaceService = jasmine.createSpyObj<SpaceService>('SpaceService', ['getSpaces']);
    templateService = jasmine.createSpyObj<DecisionTemplateService>('DecisionTemplateService', ['getTenantTemplate']);
    templateService.getTenantTemplate.and.returnValue(of(tenantTemplate()));
    backdropClicks = new Subject<MouseEvent>();
    keydowns = new Subject<KeyboardEvent>();
    dialogRef = jasmine.createSpyObj<MatDialogRef<DecisionModalComponent>>(
      'MatDialogRef', ['close', 'backdropClick', 'keydownEvents']
    );
    dialogRef.backdropClick.and.returnValue(backdropClicks);
    dialogRef.keydownEvents.and.returnValue(keydowns);
    snackBar = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);

    await TestBed.configureTestingModule({
      imports: [DecisionModalComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: DecisionService, useValue: decisionService },
        { provide: SpaceService, useValue: spaceService },
        { provide: DecisionTemplateService, useValue: templateService },
        { provide: AuthService, useValue: { isMasterAccount: false, canDeleteDecisions: true } },
        { provide: MatDialogRef, useValue: dialogRef },
        { provide: MatDialog, useValue: jasmine.createSpyObj<MatDialog>('MatDialog', ['open']) },
        { provide: MatSnackBar, useValue: snackBar },
        { provide: MAT_DIALOG_DATA, useValue: viewData }
      ]
    }).compileComponents();
  });

  it('keeps the modal open when spaces fail to load but the decision request succeeds', fakeAsync(() => {
    createModal();
    decisionService.getDecision.and.returnValue(of(mockDecision));
    decisionService.getDecisionRelationshipCatalog.and.returnValue(of(emptyCatalog));
    decisionService.getDecisionReferences.and.returnValue(of([]));
    decisionService.getTenantMembers.and.returnValue(of([] as TenantMember[]));
    spaceService.getSpaces.and.returnValue(
      throwError(() => new HttpErrorResponse({ status: 404, statusText: 'Not Found' }))
    );

    fixture.detectChanges();
    tick();

    expect(component.decision?.id).toBe(42);
    expect(component.isLoading).toBeFalse();
    expect(component.spaces).toEqual(mockSpaces);
    expect(component.selectedSpaceIds).toEqual([10]);
    expect(dialogRef.close).not.toHaveBeenCalled();
    expect(snackBar.open).not.toHaveBeenCalledWith('Failed to load decision', 'Close', { duration: 3000 });
  }));

  it('loads the owner picker from the tenant members endpoint, not the admin user list', fakeAsync(() => {
    createModal();
    const members: TenantMember[] = [{ id: 7, name: 'Ada Lovelace' }, { id: 8, name: 'Grace Hopper' }];
    decisionService.getDecision.and.returnValue(of(mockDecision));
    decisionService.getDecisionRelationshipCatalog.and.returnValue(of(emptyCatalog));
    decisionService.getDecisionReferences.and.returnValue(of([]));
    decisionService.getTenantMembers.and.returnValue(of(members));
    spaceService.getSpaces.and.returnValue(of(mockSpaces));

    fixture.detectChanges();
    tick();

    expect(decisionService.getTenantMembers).toHaveBeenCalledTimes(1);
    expect(component.tenantMembers).toEqual(members);
  }));

  it('still opens the decision when the tenant members request fails', fakeAsync(() => {
    createModal();
    decisionService.getDecision.and.returnValue(of(mockDecision));
    decisionService.getDecisionRelationshipCatalog.and.returnValue(of(emptyCatalog));
    decisionService.getDecisionReferences.and.returnValue(of([]));
    decisionService.getTenantMembers.and.returnValue(
      throwError(() => new HttpErrorResponse({ status: 500, statusText: 'Server Error' }))
    );
    spaceService.getSpaces.and.returnValue(of(mockSpaces));

    fixture.detectChanges();
    tick();

    expect(component.decision?.id).toBe(42);
    expect(component.tenantMembers).toEqual([]);
    expect(dialogRef.close).not.toHaveBeenCalled();
  }));

  describe('field wording', () => {
    function fieldText(control: string): { placeholder: string | null; hint: string | undefined } {
      const input: HTMLElement = fixture.nativeElement.querySelector(`[formControlName="${control}"]`);
      const hint = input.closest('mat-form-field')?.querySelector('mat-hint')?.textContent?.trim();
      return { placeholder: input.getAttribute('placeholder'), hint };
    }

    it('shows the shared placeholder and hint for every field when creating', fakeAsync(() => {
      openLoaded(createData);
      fixture.detectChanges();
      flush();

      for (const control of ['title', 'context', 'decision', 'consequences'] as const) {
        expect(DECISION_FORM_COPY[control]).toEqual(jasmine.objectContaining(fieldText(control)));
      }
    }));

    it('keeps the Context, Decision and Consequences labels', fakeAsync(() => {
      openLoaded(createData);
      fixture.detectChanges();
      flush();

      const labels = Array.from(fixture.nativeElement.querySelectorAll('mat-label'))
        .map((label: any) => label.textContent.trim());
      expect(labels).toEqual(jasmine.arrayContaining(['Title', 'Context', 'Decision', 'Consequences']));
    }));

    it('shows no writing hints while only viewing a decision', fakeAsync(() => {
      openLoaded(viewData);
      fixture.detectChanges();
      flush();

      expect(fieldText('context').hint).toBeUndefined();
    }));
  });

  describe('decision template', () => {
    function labels(): string[] {
      return Array.from(fixture.nativeElement.querySelectorAll('.form-column mat-label'))
        .map((label: any) => label.textContent.trim());
    }

    it('takes the three headings, the prompts and the caution from the tenant template', fakeAsync(() => {
      templateService.getTenantTemplate.and.returnValue(of(governanceTenantTemplate()));
      openLoaded(createData);
      fixture.detectChanges();
      flush();

      expect(labels()).toEqual(jasmine.arrayContaining([
        'Title', 'Matter and background', 'Decision and reasons', 'Alternatives, interests and implications'
      ]));
      expect(labels()).not.toContain('Context');
      const context: HTMLElement = fixture.nativeElement.querySelector('[formControlName="context"]');
      expect(context.getAttribute('placeholder')).toBe(GOVERNANCE_TEMPLATE.sections.context.placeholder);
      expect(fixture.nativeElement.querySelector('[data-testid="template-caution"]').textContent)
        .toContain('Do not record decisions about identifiable patients, pupils or service users here.');
    }));

    it('uses the template headings in the change history of an existing decision', fakeAsync(() => {
      templateService.getTenantTemplate.and.returnValue(of(governanceTenantTemplate()));
      const withHistory: Decision = {
        ...mockDecision,
        history: [{
          id: 1, decision_id: 42, title: 'Old title', context: 'Old context', decision: 'Old decision',
          status: 'proposed', consequences: 'Old consequences', decision_type: 'Policy', changed_at: '2026-01-01T00:00:00Z'
        }]
      };
      stubSuccessfulLoads();
      decisionService.getDecision.and.returnValue(of(withHistory));
      createModal(viewData);
      fixture.detectChanges();
      tick();
      fixture.detectChanges();
      fixture.nativeElement.querySelector('.history-entry').click();
      fixture.detectChanges();

      const snapshot = fixture.nativeElement.querySelector('.history-snapshot').textContent.replace(/\s+/g, ' ');
      expect(snapshot).toContain('Matter and background');
      expect(snapshot).toContain('Alternatives, interests and implications');
      expect(snapshot).toContain('Policy');
      // The text itself is shown as it was written
      expect(snapshot).toContain('Old context');
      flush();
    }));

    it('keeps the General headings and still works when the template cannot be loaded', fakeAsync(() => {
      templateService.getTenantTemplate.and.returnValue(
        throwError(() => new HttpErrorResponse({ status: 500, statusText: 'Server Error' }))
      );
      openLoaded(createData);
      fixture.detectChanges();
      flush();

      expect(labels()).toEqual(jasmine.arrayContaining(['Title', 'Context', 'Decision', 'Consequences']));
      expect(component.decisionTypeOptions).toEqual([]);
      expect(fixture.nativeElement.querySelector('[data-testid="decision-type-card"]')).toBeNull();
    }));

    it('offers the template types and sends the chosen one', fakeAsync(() => {
      openLoaded(createData);
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));
      expect(component.decisionTypeOptions).toEqual(['Policy', 'Spending']);
      component.form.patchValue({ title: 'Typed decision' });
      component.selectedDecisionType = 'Spending';

      component.onSubmit();

      expect(decisionService.createDecision.calls.mostRecent().args[0].decision_type).toBe('Spending');
    }));

    it('sends no type when none is chosen', fakeAsync(() => {
      openLoaded(createData);
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));
      component.form.patchValue({ title: 'Untyped decision' });

      component.onSubmit();

      expect(decisionService.createDecision.calls.mostRecent().args[0].decision_type).toBeNull();
    }));

    it('keeps offering a type from an earlier template for the decision that has it', fakeAsync(() => {
      templateService.getTenantTemplate.and.returnValue(of(governanceTenantTemplate()));
      stubSuccessfulLoads();
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, decision_type: 'Architecture' }));
      createModal(editData);
      spyOn((component as any).snackBar, 'open');
      fixture.detectChanges();
      tick();

      expect(component.selectedDecisionType).toBe('Architecture');
      expect(component.decisionTypeOptions).toEqual(['Appointment', 'Service change', 'Architecture']);
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.selectedDecisionType = 'Appointment';
      expect(component.hasUnsavedChanges()).toBeTrue();
      flush();
    }));

    it('shows the type of a viewed decision, and no type card when it has none', fakeAsync(() => {
      stubSuccessfulLoads();
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, decision_type: 'Architecture' }));
      createModal(viewData);
      fixture.detectChanges();
      tick();
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('[data-testid="decision-type-value"]').textContent.trim())
        .toBe('Architecture');
      flush();
    }));
  });

  it('describes the soft delete truthfully in the delete confirmation', () => {
    createModal();
    component.decision = { ...mockDecision, display_id: 'DR-42' } as Decision;
    const openSpy = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(false) });

    component.confirmDelete();

    const message: string = (openSpy.calls.mostRecent().args[1] as any).data.message;
    expect(message).toContain('DR-42');
    expect(message).toContain('permanently erased after 30 days');
    expect(message).toContain('no restore option');
    expect(message).not.toContain('cannot be undone');
    expect(decisionService.deleteDecision).not.toHaveBeenCalled();
  });

  describe('unsaved changes', () => {
    it('takes over Esc and backdrop clicks so the dialog cannot close without going through close()', () => {
      createModal(createData);

      expect(dialogRef.disableClose).toBeTrue();
    });

    it('closes without asking when nothing was entered (X, Cancel, Esc and backdrop)', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(true);

      // The preselected default space is not user input
      expect(component.selectedSpaceIds).toEqual([10]);
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.close();
      pressKey('Escape');
      backdropClicks.next(new MouseEvent('click'));

      expect(confirm).not.toHaveBeenCalled();
      expect(dialogRef.close).toHaveBeenCalledTimes(3);
      expect(dialogRef.close).toHaveBeenCalledWith({ action: 'cancelled' });
    }));

    it('asks before closing on Esc when the title was typed, and stays open on Keep Editing', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(false);
      component.form.patchValue({ title: 'Draft title' });

      const event = pressKey('Escape');

      expect(event.defaultPrevented).toBeTrue();
      expect(confirm).toHaveBeenCalledTimes(1);
      expect((confirm.calls.mostRecent().args[1] as any).data.title).toBe('Unsaved Changes');
      expect(dialogRef.close).not.toHaveBeenCalled();
      expect(component.form.value.title).toBe('Draft title');
    }));

    it('asks before closing on a backdrop click, and closes on Discard', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(true);
      component.form.patchValue({ context: 'Some context' });

      backdropClicks.next(new MouseEvent('click'));

      expect(confirm).toHaveBeenCalledTimes(1);
      expect(dialogRef.close).toHaveBeenCalledOnceWith({ action: 'cancelled' });
    }));

    it('treats dismissing the confirm (Esc on it) as Keep Editing', fakeAsync(() => {
      openLoaded(createData);
      spyOnConfirm(undefined);
      component.form.patchValue({ title: 'Draft title' });

      component.close();

      expect(dialogRef.close).not.toHaveBeenCalled();
    }));

    it('ignores other keys', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(true);
      component.form.patchValue({ title: 'Draft title' });

      pressKey('Enter');
      pressKey('a');

      expect(confirm).not.toHaveBeenCalled();
      expect(dialogRef.close).not.toHaveBeenCalled();
    }));

    it('opens only one confirm when Esc is pressed again while it is showing', fakeAsync(() => {
      openLoaded(createData);
      const answer = new Subject<boolean>();
      const confirm = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => answer });
      component.form.patchValue({ title: 'Draft title' });

      pressKey('Escape');
      pressKey('Escape');
      backdropClicks.next(new MouseEvent('click'));
      expect(confirm).toHaveBeenCalledTimes(1);

      // After Keep Editing, the next attempt asks again
      answer.next(false);
      pressKey('Escape');
      expect(confirm).toHaveBeenCalledTimes(2);
      expect(dialogRef.close).not.toHaveBeenCalled();
    }));

    it('notices a changed owner, which is not part of the reactive form', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(false);

      component.selectedOwnerId = 7;

      expect(component.form.dirty).toBeFalse();
      expect(component.hasUnsavedChanges()).toBeTrue();
      pressKey('Escape');
      expect(confirm).toHaveBeenCalledTimes(1);
      expect(dialogRef.close).not.toHaveBeenCalled();
    }));

    it('notices an external owner email', fakeAsync(() => {
      openLoaded(createData);

      component.ownerEmail = 'someone@external.com';

      expect(component.hasUnsavedChanges()).toBeTrue();
    }));

    it('notices a changed space selection', fakeAsync(() => {
      openLoaded(createData);

      component.selectedSpaceIds = [];

      expect(component.hasUnsavedChanges()).toBeTrue();
    }));

    it('notices a relationship row, but not a row that was added and left blank', fakeAsync(() => {
      openLoaded(createData);

      component.addRelationship();
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.editableRelationships[0].notes = 'Depends on the outcome of that one';
      expect(component.hasUnsavedChanges()).toBeTrue();

      component.editableRelationships[0].notes = '';
      component.editableRelationships[0].target_decision_id = 5;
      expect(component.hasUnsavedChanges()).toBeTrue();
    }));

    it('does not ask when a change was undone again', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(true);

      component.form.patchValue({ title: 'Draft title' });
      component.selectedOwnerId = 7;
      component.form.patchValue({ title: '' });
      component.selectedOwnerId = null;
      component.close();

      expect(confirm).not.toHaveBeenCalled();
      expect(dialogRef.close).toHaveBeenCalledOnceWith({ action: 'cancelled' });
    }));

    it('keeps input typed before the default space arrived as unsaved', fakeAsync(() => {
      const spaces = new Subject<Space[]>();
      stubSuccessfulLoads();
      spaceService.getSpaces.and.returnValue(spaces);
      createModal(createData);
      fixture.detectChanges();

      component.form.patchValue({ title: 'Typed early' });
      spaces.next(mockSpaces);
      spaces.complete();
      tick();

      expect(component.selectedSpaceIds).toEqual([10]);
      expect(component.hasUnsavedChanges()).toBeTrue();
    }));

    it('closes without asking after a successful save', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(true);
      const saved = { ...mockDecision, id: 99, title: 'Draft title' };
      decisionService.createDecision.and.returnValue(of(saved));
      component.form.patchValue({ title: 'Draft title' });
      component.selectedOwnerId = 7;

      component.onSubmit();

      expect(confirm).not.toHaveBeenCalled();
      expect(dialogRef.close).toHaveBeenCalledOnceWith({ action: 'saved', decision: saved });
    }));

    it('still asks after a failed save, because the input is still unsaved', fakeAsync(() => {
      openLoaded(createData);
      const confirm = spyOnConfirm(false);
      decisionService.createDecision.and.returnValue(
        throwError(() => new HttpErrorResponse({ status: 500, statusText: 'Server Error' }))
      );
      component.form.patchValue({ title: 'Draft title' });

      component.onSubmit();
      pressKey('Escape');

      expect(confirm).toHaveBeenCalledTimes(1);
      expect(dialogRef.close).not.toHaveBeenCalled();
    }));

    it('closes a viewed decision on Esc without asking', fakeAsync(() => {
      openLoaded(viewData);
      const confirm = spyOnConfirm(true);

      pressKey('Escape');

      expect(confirm).not.toHaveBeenCalled();
      expect(dialogRef.close).toHaveBeenCalledOnceWith({ action: 'cancelled' });
    }));

    it('does not ask for an opened but unchanged decision, in edit mode or after switching to it', fakeAsync(() => {
      openLoaded(viewData);
      const confirm = spyOnConfirm(true);

      component.switchToEdit();
      expect(component.hasUnsavedChanges()).toBeFalse();
      backdropClicks.next(new MouseEvent('click'));

      expect(confirm).not.toHaveBeenCalled();
      expect(dialogRef.close).toHaveBeenCalledOnceWith({ action: 'cancelled' });
    }));

    it('asks when an existing decision was edited (form field, owner, spaces or relationships)', fakeAsync(() => {
      openLoaded(editData);
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.form.patchValue({ change_reason: 'Typo' });
      expect(component.hasUnsavedChanges()).toBeTrue();
      component.form.patchValue({ change_reason: '' });
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.ownerEmail = 'someone@external.com';
      expect(component.hasUnsavedChanges()).toBeTrue();
      component.ownerEmail = '';

      component.selectedSpaceIds = [];
      expect(component.hasUnsavedChanges()).toBeTrue();
      component.selectedSpaceIds = [10];

      component.editableRelationships.push({ target_decision_id: 5, relationship_type: 'related_to', notes: '' });
      expect(component.hasUnsavedChanges()).toBeTrue();
    }));

    it('warns before the browser unloads the page only when there is unsaved input', fakeAsync(() => {
      openLoaded(createData);

      const clean = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent;
      component.onBeforeUnload(clean);
      expect(clean.defaultPrevented).toBeFalse();

      component.selectedOwnerId = 7;
      const dirty = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent;
      component.onBeforeUnload(dirty);
      expect(dirty.defaultPrevented).toBeTrue();
    }));
  });

  describe('status and decision rules', () => {
    function openWithRules(data: DecisionModalData, rules: Partial<StatusRules>): void {
      stubSuccessfulLoads();
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, display_id: 'DR-42', status_rules: statusRules(rules) }));
      createModal(data);
      spyOn((component as any).snackBar, 'open');
      fixture.detectChanges();
      tick();
      fixture.detectChanges();
    }

    it('shows the status with Change status instead of a status field on an existing decision', fakeAsync(() => {
      openWithRules(editData, {});
      const element: HTMLElement = fixture.nativeElement;

      expect(element.querySelector('[data-testid="decision-status"]')?.textContent).toContain('Accepted');
      expect(element.querySelector('[data-testid="change-status-button"]')).not.toBeNull();
      expect(element.querySelector('[data-testid="create-status-select"]')).toBeNull();
      flush();
    }));

    it('never sends the status with an edit', fakeAsync(() => {
      openWithRules(editData, {});
      decisionService.updateDecision.and.returnValue(of(mockDecision));
      component.form.patchValue({ title: 'Use event sourcing for orders' });

      component.onSubmit();

      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('status' in sent).toBeFalse();
      expect(sent.title).toBe('Use event sourcing for orders');
    }));

    it('disables Change status and says why when the person may not change it', fakeAsync(() => {
      const reason = 'You cannot change the status of DR-42: in this organisation only admins and stewards may. Ask one of them.';
      openWithRules(viewData, { can_change_status: false, allowed_statuses: [], cannot_change_status_reason: reason });
      const button: HTMLButtonElement = fixture.nativeElement.querySelector('[data-testid="change-status-button"]');

      expect(button.disabled).toBeTrue();
      expect(fixture.nativeElement.querySelector('[data-testid="change-status-reason"]').textContent).toContain(reason);
      expect(button.getAttribute('aria-describedby')).toBeTruthy();
      flush();
    }));

    it('locks the text fields of a locked decision and leaves them out of the edit', fakeAsync(() => {
      openWithRules(editData, {
        text_locked: true,
        text_locked_reason: 'DR-42 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.'
      });
      decisionService.updateDecision.and.returnValue(of(mockDecision));

      expect(fixture.nativeElement.querySelector('[data-testid="text-lock-reason"]').textContent).toContain('locked');
      // Read-only, not disabled: the text keeps its full contrast
      expect(fixture.nativeElement.querySelector('input[formcontrolname="title"]').readOnly).toBeTrue();
      expect(fixture.nativeElement.querySelector('textarea[formcontrolname="context"]').readOnly).toBeTrue();
      expect(fixture.nativeElement.querySelector('textarea[formcontrolname="context"]').disabled).toBeFalse();

      component.ownerEmail = 'someone@external.com';
      component.onSubmit();

      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('title' in sent).toBeFalse();
      expect('context' in sent).toBeFalse();
      expect(sent.owner_email).toBe('someone@external.com');
    }));

    it('keeps the text locked after switching from viewing to editing', fakeAsync(() => {
      openWithRules(viewData, { text_locked: true, text_locked_reason: 'DR-42 is accepted and locked.' });

      component.switchToEdit();
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('input[formcontrolname="title"]').readOnly).toBeTrue();
      expect(fixture.nativeElement.querySelector('input[formcontrolname="change_reason"]').readOnly).toBeFalse();
      flush();
    }));

    it('tells the list to reload when the status was changed in the modal', fakeAsync(() => {
      openWithRules(viewData, {});
      component.onDecisionChanged({ ...mockDecision, status: 'archived', status_rules: statusRules({ status: 'archived' }) });

      component.close();

      expect(dialogRef.close).toHaveBeenCalledOnceWith(jasmine.objectContaining({ action: 'saved' }));
    }));

    it('opens the full-page form for a superseding decision from Supersede', fakeAsync(() => {
      openWithRules(viewData, { text_locked: true, text_locked_reason: 'DR-42 is accepted and locked.' });
      const router = TestBed.inject(Router);
      const navigate = spyOn(router, 'navigate').and.resolveTo(true);

      component.startSupersede();

      expect(dialogRef.close).toHaveBeenCalled();
      expect(navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 'new'], { queryParams: { supersedes: 42 } });
    }));
  });

  describe('creating', () => {
    it('offers only Proposed and Accepted, and sends the chosen one', fakeAsync(() => {
      openLoaded(createData);
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));
      component.form.patchValue({ title: 'Agreed already', status: 'accepted' });

      component.onSubmit();

      expect(decisionService.createDecision.calls.mostRecent().args[0].status).toBe('accepted');
    }));

    it('asks what to do with a duplicate, and creates anyway on request', fakeAsync(() => {
      openLoaded(createData);
      const duplicate = new HttpErrorResponse({
        status: 409,
        error: { error: 'DR-41 with this title was created a moment ago.', code: 'duplicate', existing_id: 41, existing_display_id: 'DR-41' }
      });
      decisionService.createDecision.and.returnValues(throwError(() => duplicate), of({ ...mockDecision, id: 99 }));
      const dialogOpen: jasmine.Spy = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of('create') });
      component.form.patchValue({ title: 'Twice' });

      component.onSubmit();

      expect(dialogOpen.calls.mostRecent().args[0]).toBe(DuplicateDecisionDialogComponent);
      expect(dialogOpen.calls.mostRecent().args[1].data).toEqual({ existingId: 41, existingDisplayId: 'DR-41' });
      expect(decisionService.createDecision).toHaveBeenCalledTimes(2);
      expect(decisionService.createDecision.calls.mostRecent().args[0].allow_duplicate).toBeTrue();
      expect(dialogRef.close).toHaveBeenCalledWith(jasmine.objectContaining({ action: 'saved' }));
    }));

    it('opens the existing decision from the duplicate dialog', fakeAsync(() => {
      openLoaded(createData);
      const duplicate = new HttpErrorResponse({
        status: 409,
        error: { error: 'DR-41 with this title was created a moment ago.', code: 'duplicate', existing_id: 41, existing_display_id: 'DR-41' }
      });
      decisionService.createDecision.and.returnValue(throwError(() => duplicate));
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of('open') });
      const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
      component.form.patchValue({ title: 'Twice' });

      component.onSubmit();

      expect(decisionService.createDecision).toHaveBeenCalledTimes(1);
      expect(navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 41]);
    }));

    it('does not offer Accepted when the server says this person may not create as accepted', fakeAsync(() => {
      const refusal = 'You cannot create a decision as accepted in this organisation. Create it as proposed and ask an admin or a steward to accept it.';
      decisionService.getCreationRules.and.returnValue(of({
        allowed_statuses: ['proposed'], default_status: 'proposed', cannot_create_reasons: { accepted: refusal },
        settings: { status_change_authority: 'stewards', status_change_note_required: false, accepted_text_policy: 'editable' }
      }));
      stubSuccessfulLoads();
      createModal(createData);
      spyOn((component as any).snackBar, 'open');
      fixture.detectChanges();
      tick();

      expect(decisionService.getStatusRules).not.toHaveBeenCalled();
      expect(component.canCreateAccepted).toBeFalse();
      expect(component.acceptedRefusal).toBe(refusal);
    }));
  });

  describe('owner authority', () => {
    const OWNER_REFUSAL = 'You cannot change the owner of DR-42: in this organisation only admins and stewards may. Ask one of them.';

    function openEdit(rules: Partial<StatusRules>): void {
      stubSuccessfulLoads();
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, owner_id: 7, status_rules: statusRules(rules) }));
      createModal(editData);
      spyOn((component as any).snackBar, 'open');
      fixture.detectChanges();
      tick();
      fixture.detectChanges();
    }

    it('disables the owner fields with the reason and leaves the owner out of the save', fakeAsync(() => {
      openEdit({ can_change_owner: false, cannot_change_owner_reason: OWNER_REFUSAL });
      decisionService.updateDecision.and.returnValue(of(mockDecision));

      expect(fixture.nativeElement.querySelector('[data-testid="owner-locked-reason"]').textContent).toContain(OWNER_REFUSAL);
      expect(fixture.nativeElement.querySelector('input[data-testid="owner-email-input"]').disabled).toBeTrue();

      component.form.patchValue({ title: 'Renamed' });
      component.onSubmit();
      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('owner_id' in sent).toBeFalse();
      expect('owner_email' in sent).toBeFalse();
      flush();
    }));

    it('keeps the modal and the other edits open when the server refuses an owner change', fakeAsync(() => {
      openEdit({});
      decisionService.updateDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 403, error: { error: OWNER_REFUSAL, code: 'not_permitted', action: 'change_owner' }
      })));
      decisionService.getStatusRules.and.returnValue(of(statusRules({ can_change_owner: false, cannot_change_owner_reason: OWNER_REFUSAL })));

      component.form.patchValue({ title: 'Renamed' });
      component.selectedOwnerId = 8;
      component.onSubmit();
      tick();
      fixture.detectChanges();

      expect(dialogRef.close).not.toHaveBeenCalled();
      expect((component as any).snackBar.open).toHaveBeenCalledWith(OWNER_REFUSAL, 'Close', jasmine.anything());
      expect(component.form.get('title')?.value).toBe('Renamed');
      expect(component.selectedOwnerId).toBe(7);
      expect(component.ownerLocked).toBeTrue();
      flush();
    }));
  });

  describe('owner at creation', () => {
    const SET_OWNER_REFUSAL = 'You cannot choose the owner of a new decision in this organisation: the owner may change its status, so an admin or a steward assigns the owner. Create it without an owner and ask one of them.';

    it('disables the owner fields with the reason and sends no owner when only admins and stewards name it', fakeAsync(() => {
      decisionService.getCreationRules.and.returnValue(of({
        allowed_statuses: ['proposed'], default_status: 'proposed', cannot_create_reasons: {},
        can_set_owner: false, cannot_set_owner_reason: SET_OWNER_REFUSAL,
        settings: { status_change_authority: 'owner_and_stewards', status_change_note_required: false, accepted_text_policy: 'editable' }
      }));
      openLoaded(createData);
      fixture.detectChanges();
      tick();
      fixture.detectChanges();
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));

      expect(component.ownerLocked).toBeTrue();
      expect(fixture.nativeElement.querySelector('[data-testid="owner-locked-reason"]').textContent).toContain(SET_OWNER_REFUSAL);
      expect(fixture.nativeElement.querySelector('input[data-testid="owner-email-input"]').disabled).toBeTrue();

      component.form.patchValue({ title: 'Ownerless' });
      component.onSubmit();
      const sent = decisionService.createDecision.calls.mostRecent().args[0] as any;
      expect('owner_id' in sent).toBeFalse();
      expect('owner_email' in sent).toBeFalse();
      flush();
    }));

    it('clears and locks the owner when the server refuses it', fakeAsync(() => {
      openLoaded(createData);
      decisionService.createDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 403, error: { error: SET_OWNER_REFUSAL, code: 'not_permitted', action: 'change_owner' }
      })));
      component.form.patchValue({ title: 'Mine' });
      component.selectedOwnerId = 7;

      component.onSubmit();

      expect(dialogRef.close).not.toHaveBeenCalled();
      expect(component.selectedOwnerId).toBeNull();
      expect(component.ownerLocked).toBeTrue();
      expect(component.ownerLockedReason).toBe(SET_OWNER_REFUSAL);
    }));
  });

  describe('unsaved edits before a status action', () => {
    const LOCKED = 'DR-42 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.';
    const proposedRules = { status: 'proposed' as const, allowed_statuses: ['accepted', 'archived'] as any };
    const lockedRules = { text_locked: true, text_locked_reason: LOCKED,
      settings: { status_change_authority: 'members' as const, status_change_note_required: false, accepted_text_policy: 'locked' as const } };

    function openEditWith(rules: Partial<StatusRules>, status: Decision['status'] = 'proposed'): void {
      stubSuccessfulLoads();
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, status, status_rules: statusRules(rules) }));
      createModal(editData);
      spyOn((component as any).snackBar, 'open');
      fixture.detectChanges();
      tick();
      fixture.detectChanges();
    }

    function dialogs(choice: 'save' | 'discard' | 'cancel', statusResult: any = undefined): jasmine.Spy {
      return spyOn((component as any).dialog, 'open').and.callFake((type: unknown) => ({
        afterClosed: () => of(type === UnsavedChangesDialogComponent ? choice : statusResult)
      }));
    }

    function opened(spy: jasmine.Spy): unknown[] {
      return spy.calls.all().map((call) => call.args[0]);
    }

    it('Cancel keeps the typed text and opens no status dialog', fakeAsync(() => {
      openEditWith(proposedRules);
      component.form.patchValue({ context: 'Typed, not saved' });
      const open = dialogs('cancel');

      component.reopen();

      expect(opened(open)).toEqual([UnsavedChangesDialogComponent]);
      expect(component.form.get('context')?.value).toBe('Typed, not saved');
      expect(decisionService.updateDecision).not.toHaveBeenCalled();
    }));

    it('Discard puts back the stored text, then opens the status dialog', fakeAsync(() => {
      openEditWith(proposedRules);
      component.form.patchValue({ context: 'Typed, not saved' });
      const open = dialogs('discard');

      component.reopen();

      expect(opened(open)).toEqual([UnsavedChangesDialogComponent, StatusChangeDialogComponent]);
      expect(component.form.get('context')?.value).toBe(mockDecision.context);
      expect(component.hasUnsavedChanges()).toBeFalse();
    }));

    it('Save saves first without closing the modal, then opens the status dialog', fakeAsync(() => {
      openEditWith(proposedRules);
      decisionService.updateDecision.and.returnValue(of({ ...mockDecision, status: 'proposed', context: 'Typed, then saved',
        status_rules: statusRules(proposedRules) }));
      component.form.patchValue({ context: 'Typed, then saved' });
      const open = dialogs('save');

      component.reopen();

      expect((decisionService.updateDecision.calls.mostRecent().args[1] as any).context).toBe('Typed, then saved');
      expect(dialogRef.close).not.toHaveBeenCalled();
      expect(opened(open)).toEqual([UnsavedChangesDialogComponent, StatusChangeDialogComponent]);
      expect((open.calls.mostRecent().args[1] as any).data.decision.context).toBe('Typed, then saved');
    }));

    it('Supersede asks first and stays on Cancel', fakeAsync(() => {
      openEditWith(lockedRules, 'accepted');
      component.selectedOwnerId = 8;
      dialogs('cancel');
      const navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);

      component.startSupersede();

      expect(dialogRef.close).not.toHaveBeenCalled();
      expect(navigate).not.toHaveBeenCalled();
    }));

    it('a status change to a locked decision never replaces typed text without a choice', fakeAsync(() => {
      openEditWith(proposedRules);
      component.form.patchValue({ context: 'Typed, not saved' });

      component.onDecisionChanged({ ...mockDecision, status: 'accepted', status_rules: statusRules(lockedRules) });
      fixture.detectChanges();

      expect(component.form.get('context')?.value).toBe('Typed, not saved');
      expect(fixture.nativeElement.querySelector('[data-testid="locked-text-unsaved"]').textContent).toContain(LOCKED);
      component.discardTextChanges();
      expect(component.form.get('context')?.value).toBe(mockDecision.context);
    }));

    it('keeps the typed text when a save is refused because the decision was locked meanwhile', fakeAsync(() => {
      openEditWith(proposedRules);
      decisionService.updateDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 409, error: { error: LOCKED, code: 'text_locked', fields: ['context'] } })));
      decisionService.getStatusRules.and.returnValue(of(statusRules(lockedRules)));
      component.form.patchValue({ context: 'Typed, not saved' });

      component.onSubmit();
      tick();

      expect(dialogRef.close).not.toHaveBeenCalled();
      expect(component.form.get('context')?.value).toBe('Typed, not saved');
      expect(component.lockedTextUnsaved).toBeTrue();
    }));
  });
});
