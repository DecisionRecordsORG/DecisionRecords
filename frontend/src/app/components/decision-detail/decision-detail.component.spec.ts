import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ActivatedRoute, Router, convertToParamMap, provideRouter } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable, Subject, isObservable, of, throwError } from 'rxjs';

import { DecisionDetailComponent } from './decision-detail.component';
import { DECISION_FORM_COPY } from '../shared/decision-form-copy';
import { DecisionService } from '../../services/decision.service';
import { SpaceService } from '../../services/space.service';
import { AuthService } from '../../services/auth.service';
import { DecisionTemplateService } from '../../services/decision-template.service';
import { governanceTenantTemplate, tenantTemplate } from '../../services/decision-template.testing';
import { CreationRules, Decision, Space, StatusRules, TenantMember } from '../../models/decision.model';
import { DuplicateDecisionDialogComponent } from '../shared/duplicate-decision-dialog.component';
import { UnsavedChangesDialogComponent } from '../shared/unsaved-changes-dialog.component';
import { StatusChangeDialogComponent } from '../shared/status-change-dialog.component';

describe('DecisionDetailComponent', () => {
  let component: DecisionDetailComponent;
  let fixture: ComponentFixture<DecisionDetailComponent>;
  let decisionService: jasmine.SpyObj<DecisionService>;
  let spaceService: jasmine.SpyObj<SpaceService>;
  let templateService: jasmine.SpyObj<DecisionTemplateService>;
  let router: Router;
  let spaces$: Subject<Space[]>;
  let authState: { isMasterAccount: boolean; canDeleteDecisions: boolean };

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
    display_id: 'DR-42',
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

  function creationRules(overrides: Partial<CreationRules> = {}): CreationRules {
    return {
      allowed_statuses: ['proposed', 'accepted'],
      default_status: 'proposed',
      cannot_create_reasons: {},
      settings: { status_change_authority: 'members', status_change_note_required: false, accepted_text_policy: 'editable' },
      ...overrides
    };
  }

  const CREATE_REFUSAL = 'You cannot create a decision as accepted in this organisation. Create it as proposed and ask an admin or a steward to accept it.';
  const OWNER_REFUSAL = 'You cannot change the owner of DR-42: in this organisation only admins and stewards may. Ask one of them.';

  const members: TenantMember[] = [{ id: 7, name: 'Ada Lovelace' }, { id: 8, name: 'Grace Hopper' }];

  /**
   * Create the page for `/example.com/decision/new` (no id) or `/example.com/decision/<id>`.
   * Spaces arrive after the page has initialised, as they do over HTTP.
   */
  function createPage(id?: string, spacesArrive = true, queryParams: Record<string, string> = {}): void {
    const params: Record<string, string> = id ? { tenant: 'example.com', id } : { tenant: 'example.com' };
    TestBed.overrideProvider(ActivatedRoute, {
      useValue: { snapshot: { params, paramMap: convertToParamMap(params), queryParamMap: convertToParamMap(queryParams) } }
    });
    fixture = TestBed.createComponent(DecisionDetailComponent);
    component = fixture.componentInstance;
    router = TestBed.inject(Router);
    spyOn(router, 'navigate').and.resolveTo(true);
    spyOn((component as any).snackBar, 'open');
    fixture.detectChanges();
    if (spacesArrive) {
      spaces$.next(mockSpaces);
    }
  }

  /** Spy on the confirm dialog the component opens; `result` is what the user picks. */
  function spyOnConfirm(result: boolean | undefined): jasmine.Spy {
    return spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(result) });
  }

  function resolveLeave(): boolean {
    const answer = component.confirmDiscardChanges();
    if (!isObservable(answer)) {
      return answer;
    }
    let value: boolean | undefined;
    (answer as Observable<boolean>).subscribe(result => (value = result));
    return value as boolean;
  }

  function beforeUnloadPrevented(): boolean {
    const event = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent;
    component.onBeforeUnload(event);
    return event.defaultPrevented;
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
    decisionService.getCreationRules.and.returnValue(of(creationRules()));
    spaceService = jasmine.createSpyObj<SpaceService>('SpaceService', ['getSpaces']);
    templateService = jasmine.createSpyObj<DecisionTemplateService>('DecisionTemplateService', ['getTenantTemplate']);
    templateService.getTenantTemplate.and.returnValue(of(tenantTemplate()));
    authState = { isMasterAccount: false, canDeleteDecisions: true };

    decisionService.getDecision.and.returnValue(of(mockDecision));
    decisionService.getDecisionRelationshipCatalog.and.returnValue(of({ packs: [], types: [] }));
    decisionService.getDecisionReferences.and.returnValue(of([]));
    decisionService.getTenantMembers.and.returnValue(of(members));
    spaces$ = new Subject<Space[]>();
    spaceService.getSpaces.and.returnValue(spaces$);

    await TestBed.configureTestingModule({
      imports: [DecisionDetailComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: DecisionService, useValue: decisionService },
        { provide: SpaceService, useValue: spaceService },
        { provide: DecisionTemplateService, useValue: templateService },
        { provide: AuthService, useValue: authState }
      ]
    }).compileComponents();
  });

  describe('owner picker', () => {
    it('loads members from the tenant members endpoint and lists them by name only', () => {
      createPage();

      expect(decisionService.getTenantMembers).toHaveBeenCalledTimes(1);
      expect(component.tenantMembers).toEqual(members);
    });

    it('keeps the form usable when the members request fails', () => {
      decisionService.getTenantMembers.and.returnValue(
        throwError(() => new HttpErrorResponse({ status: 500, statusText: 'Server Error' }))
      );
      spyOn(console, 'error');

      createPage();

      expect(component.tenantMembers).toEqual([]);
      expect(component.isLoading).toBeFalse();
    });
  });

  describe('field wording', () => {
    it('shows the same placeholder and hint as the decision modal for every field', () => {
      createPage();
      fixture.detectChanges();

      for (const control of ['title', 'context', 'decision', 'consequences'] as const) {
        const input: HTMLElement = fixture.nativeElement.querySelector(`[formControlName="${control}"]`);
        const hint = input.closest('mat-form-field')?.querySelector('mat-hint')?.textContent?.trim();
        expect(DECISION_FORM_COPY[control]).toEqual(
          jasmine.objectContaining({ placeholder: input.getAttribute('placeholder'), hint })
        );
      }
    });

    it('keeps the Context, Decision and Consequences labels', () => {
      createPage();
      fixture.detectChanges();

      const labels = Array.from(fixture.nativeElement.querySelectorAll('mat-label'))
        .map((label: any) => label.textContent.trim());
      expect(labels).toEqual(jasmine.arrayContaining(['Title', 'Context', 'Decision', 'Consequences']));
    });
  });

  describe('decision template', () => {
    function labels(): string[] {
      return Array.from(fixture.nativeElement.querySelectorAll('mat-label'))
        .map((label: any) => label.textContent.trim());
    }

    it('takes the three headings and the caution from the tenant template', () => {
      templateService.getTenantTemplate.and.returnValue(of(governanceTenantTemplate()));
      createPage();
      fixture.detectChanges();

      expect(labels()).toEqual(jasmine.arrayContaining([
        'Title', 'Matter and background', 'Decision and reasons', 'Alternatives, interests and implications'
      ]));
      expect(labels()).not.toContain('Consequences');
      expect(fixture.nativeElement.querySelector('[data-testid="template-caution"]').textContent)
        .toContain('Do not record decisions about identifiable patients, pupils or service users here.');
    });

    it('keeps the General headings when the template cannot be loaded', () => {
      templateService.getTenantTemplate.and.returnValue(
        throwError(() => new HttpErrorResponse({ status: 500, statusText: 'Server Error' }))
      );
      createPage();
      fixture.detectChanges();

      expect(labels()).toEqual(jasmine.arrayContaining(['Title', 'Context', 'Decision', 'Consequences']));
      expect(fixture.nativeElement.querySelector('[data-testid="decision-type-select"]')).toBeNull();
    });

    it('sends the chosen type with a new decision and counts it as unsaved input', () => {
      createPage();
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));
      component.form.patchValue({ title: 'Typed decision' });
      const before = component.hasUnsavedChanges();
      component.selectedDecisionType = 'Policy';

      expect(before).toBeTrue();
      component.onSubmit();

      expect((decisionService.createDecision.calls.mostRecent().args[0] as any).decision_type).toBe('Policy');
    });

    it('keeps offering a type from an earlier template for the decision that has it', () => {
      templateService.getTenantTemplate.and.returnValue(of(governanceTenantTemplate()));
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, decision_type: 'Architecture' }));
      createPage('42');

      expect(component.selectedDecisionType).toBe('Architecture');
      expect(component.decisionTypeOptions).toEqual(['Appointment', 'Service change', 'Architecture']);
      expect(component.hasUnsavedChanges()).toBeFalse();
    });
  });

  describe('delete confirmation', () => {
    it('describes the soft delete truthfully', () => {
      createPage('42');
      const confirm = spyOnConfirm(false);

      component.confirmDelete();

      const message: string = (confirm.calls.mostRecent().args[1] as any).data.message;
      expect(message).toContain('DR-42');
      expect(message).toContain('permanently erased after 30 days');
      expect(message).toContain('no restore option');
      expect(message).not.toContain('cannot be undone');
      expect(decisionService.deleteDecision).not.toHaveBeenCalled();
    });
  });

  describe('unsaved changes on a new decision', () => {
    it('lets the user leave without asking when nothing was entered', () => {
      createPage();
      const confirm = spyOnConfirm(true);

      // The preselected default space is not user input
      expect(component.selectedSpaceIds).toEqual([10]);
      expect(component.hasUnsavedChanges()).toBeFalse();
      expect(resolveLeave()).toBeTrue();
      expect(beforeUnloadPrevented()).toBeFalse();
      expect(confirm).not.toHaveBeenCalled();
    });

    it('asks before leaving when a field was typed, and stays on Keep Editing', () => {
      createPage();
      const confirm = spyOnConfirm(false);
      component.form.patchValue({ title: 'Draft title' });

      expect(resolveLeave()).toBeFalse();
      expect(confirm).toHaveBeenCalledTimes(1);
      expect((confirm.calls.mostRecent().args[1] as any).data.title).toBe('Unsaved Changes');
      expect(component.form.value.title).toBe('Draft title');
    });

    it('leaves on Discard, and treats dismissing the confirm as Keep Editing', () => {
      createPage();
      component.form.patchValue({ title: 'Draft title' });

      const confirm = spyOnConfirm(true);
      expect(resolveLeave()).toBeTrue();

      confirm.and.returnValue({ afterClosed: () => of(undefined) });
      expect(resolveLeave()).toBeFalse();
    });

    it('notices owner, external owner email, spaces and relationships, which are not in the reactive form', () => {
      createPage();

      component.selectedOwnerId = 7;
      expect(component.form.dirty).toBeFalse();
      expect(component.hasUnsavedChanges()).toBeTrue();
      component.selectedOwnerId = null;
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.ownerEmail = 'someone@external.com';
      expect(component.hasUnsavedChanges()).toBeTrue();
      component.ownerEmail = '';

      component.selectedSpaceIds = [];
      expect(component.hasUnsavedChanges()).toBeTrue();
      component.selectedSpaceIds = [10];

      component.addRelationship();
      expect(component.hasUnsavedChanges()).toBeFalse();
      component.editableRelationships[0].target_decision_id = 5;
      expect(component.hasUnsavedChanges()).toBeTrue();
    });

    it('warns before the browser unloads the page when there is unsaved input', () => {
      createPage();
      component.ownerEmail = 'someone@external.com';

      expect(beforeUnloadPrevented()).toBeTrue();
    });

    it('keeps input typed before the default space arrived as unsaved', () => {
      createPage(undefined, false);

      component.form.patchValue({ title: 'Typed early' });
      spaces$.next(mockSpaces);

      expect(component.selectedSpaceIds).toEqual([10]);
      expect(component.hasUnsavedChanges()).toBeTrue();
    });

    it('does not ask when navigating to the decision after a successful create', () => {
      createPage();
      const confirm = spyOnConfirm(true);
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));
      component.form.patchValue({ title: 'Draft title' });
      component.selectedOwnerId = 7;

      component.onSubmit();

      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 99]);
      expect(resolveLeave()).toBeTrue();
      expect(beforeUnloadPrevented()).toBeFalse();
      expect(confirm).not.toHaveBeenCalled();
    });

    it('still asks after a failed create, because the input is still unsaved', () => {
      createPage();
      spyOnConfirm(false);
      decisionService.createDecision.and.returnValue(
        throwError(() => new HttpErrorResponse({ status: 500, statusText: 'Server Error' }))
      );
      component.form.patchValue({ title: 'Draft title' });

      component.onSubmit();

      expect(component.hasUnsavedChanges()).toBeTrue();
      expect(resolveLeave()).toBeFalse();
    });

    it('never asks a master account, which cannot edit', () => {
      authState.isMasterAccount = true;
      createPage();
      const confirm = spyOnConfirm(true);

      expect(resolveLeave()).toBeTrue();
      expect(confirm).not.toHaveBeenCalled();
    });
  });

  describe('unsaved changes on an existing decision', () => {
    it('does not ask for a decision that was opened and not changed', () => {
      createPage('42');
      const confirm = spyOnConfirm(true);

      expect(component.hasUnsavedChanges()).toBeFalse();
      expect(resolveLeave()).toBeTrue();
      expect(beforeUnloadPrevented()).toBeFalse();
      expect(confirm).not.toHaveBeenCalled();
    });

    it('does not ask while the decision is still loading', () => {
      decisionService.getDecision.and.returnValue(new Subject<Decision>());
      createPage('42');

      expect(component.hasUnsavedChanges()).toBeFalse();
    });

    it('asks after an edit and stops asking once the change is saved', () => {
      createPage('42');
      spyOnConfirm(false);
      decisionService.updateDecision.and.returnValue(of({ ...mockDecision, title: 'Use event sourcing everywhere' }));

      component.form.patchValue({ title: 'Use event sourcing everywhere', change_reason: 'Scope' });
      component.selectedOwnerId = 8;
      expect(resolveLeave()).toBeFalse();

      component.onSubmit();

      expect(component.hasUnsavedChanges()).toBeFalse();
      expect(resolveLeave()).toBeTrue();

      // A later edit is unsaved again
      component.form.patchValue({ context: 'New context' });
      expect(component.hasUnsavedChanges()).toBeTrue();
    });

    it('does not ask when navigating away after deleting the decision', () => {
      createPage('42');
      decisionService.deleteDecision.and.returnValue(of(undefined as any));
      component.form.patchValue({ title: 'Edited before deleting' });

      component.deleteDecision();

      expect(router.navigate).toHaveBeenCalledWith(['/']);
      expect(resolveLeave()).toBeTrue();
    });
  });

  describe('status and decision rules', () => {
    it('shows the status panel and never sends the status with an edit', () => {
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, status_rules: statusRules() }));
      decisionService.updateDecision.and.returnValue(of(mockDecision));
      createPage('42');
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('[data-testid="change-status-button"]')).not.toBeNull();
      expect(fixture.nativeElement.querySelector('[data-testid="create-status-select"]')).toBeNull();

      component.form.patchValue({ title: 'Use event sourcing for orders' });
      component.onSubmit();

      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('status' in sent).toBeFalse();
      expect(sent.title).toBe('Use event sourcing for orders');
    });

    it('replaces editing the text of a locked decision with the lock line', () => {
      decisionService.getDecision.and.returnValue(of({
        ...mockDecision,
        status_rules: statusRules({ text_locked: true, text_locked_reason: 'DR-42 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.' })
      }));
      decisionService.updateDecision.and.returnValue(of(mockDecision));
      createPage('42');
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('[data-testid="text-lock-notice"]').textContent).toContain('Reopen');
      // Read-only, not disabled: the text keeps its full contrast
      expect(fixture.nativeElement.querySelector('input[formcontrolname="title"]').readOnly).toBeTrue();
      expect(fixture.nativeElement.querySelector('textarea[formcontrolname="consequences"]').readOnly).toBeTrue();
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.selectedOwnerId = 8;
      component.onSubmit();
      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('title' in sent).toBeFalse();
      expect(sent.owner_id).toBe(8);
    });

    it('starts a superseding decision from Supersede', () => {
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, status_rules: statusRules({ text_locked: true, text_locked_reason: 'locked' }) }));
      createPage('42');

      component.startSupersede();

      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 'new'], { queryParams: { supersedes: 42 } });
    });

    it('fills in the supersedes link when opened from Supersede, without counting it as unsaved input', () => {
      decisionService.getDecisionReferences.and.returnValue(of([{ id: 42, display_id: 'DR-42', title: 'Use event sourcing', status: 'accepted' }] as any));
      createPage(undefined, true, { supersedes: '42' });
      fixture.detectChanges();

      expect(component.editableRelationships).toEqual([{ target_decision_id: 42, relationship_type: 'supersedes', notes: '' }]);
      expect(fixture.nativeElement.querySelector('[data-testid="supersede-notice"]').textContent).toContain('DR-42');
      expect(component.hasUnsavedChanges()).toBeFalse();
    });

    it('keeps the form after a duplicate refusal and creates anyway on request', () => {
      createPage();
      const duplicate = new HttpErrorResponse({
        status: 409,
        error: { error: 'DR-41 with this title was created a moment ago.', code: 'duplicate', existing_id: 41, existing_display_id: 'DR-41' }
      });
      decisionService.createDecision.and.returnValues(throwError(() => duplicate), of({ ...mockDecision, id: 99 }));
      const open = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of('create') });
      component.form.patchValue({ title: 'Twice' });

      component.onSubmit();

      expect(open.calls.mostRecent().args[0]).toBe(DuplicateDecisionDialogComponent);
      expect(decisionService.createDecision).toHaveBeenCalledTimes(2);
      expect(decisionService.createDecision.calls.mostRecent().args[0].allow_duplicate).toBeTrue();
      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 99]);
    });

    it('goes back to Proposed and says why when creating as accepted is refused', () => {
      createPage();
      const refusal = CREATE_REFUSAL;
      decisionService.createDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 403, error: { error: refusal, code: 'not_permitted' }
      })));
      component.form.patchValue({ title: 'Agreed already', status: 'accepted' });

      component.onSubmit();

      expect(component.form.get('status')?.value).toBe('proposed');
      expect(component.canCreateAccepted).toBeFalse();
      expect((component as any).snackBar.open).toHaveBeenCalledWith(refusal, 'Close', jasmine.anything());
    });
    it('offers Accepted at creation only when the server says this person may', () => {
      decisionService.getCreationRules.and.returnValue(of(creationRules({
        allowed_statuses: ['proposed'],
        cannot_create_reasons: { accepted: CREATE_REFUSAL },
        settings: { status_change_authority: 'stewards', status_change_note_required: false, accepted_text_policy: 'editable' }
      })));
      createPage();
      fixture.detectChanges();

      expect(decisionService.getCreationRules).toHaveBeenCalled();
      expect(decisionService.getStatusRules).not.toHaveBeenCalled();
      expect(component.canCreateAccepted).toBeFalse();
      expect(component.acceptedRefusal).toBe(CREATE_REFUSAL);
      expect(fixture.nativeElement.querySelector('[data-testid="create-accepted-hint"]')).not.toBeNull();
    });

    it('offers Accepted at creation when the server allows it, whoever is named owner', () => {
      createPage();
      component.selectedOwnerId = null;
      fixture.detectChanges();
      expect(component.canCreateAccepted).toBeTrue();
      expect(fixture.nativeElement.querySelector('[data-testid="create-accepted-hint"]')).toBeNull();
    });
  });

  describe('owner authority', () => {
    it('disables the owner fields with the reason and leaves the owner out of the save', async () => {
      decisionService.getDecision.and.returnValue(of({
        ...mockDecision, owner_id: 7,
        status_rules: statusRules({ can_change_owner: false, cannot_change_owner_reason: OWNER_REFUSAL })
      }));
      decisionService.updateDecision.and.returnValue(of(mockDecision));
      createPage('42');
      fixture.detectChanges();
      // ngModel applies [disabled] asynchronously
      await fixture.whenStable();
      fixture.detectChanges();

      expect(component.ownerLocked).toBeTrue();
      expect(fixture.nativeElement.querySelector('[data-testid="owner-locked-reason"]').textContent).toContain(OWNER_REFUSAL);
      expect(fixture.nativeElement.querySelector('input[data-testid="owner-email-input"]').disabled).toBeTrue();

      component.form.patchValue({ title: 'Renamed' });
      component.onSubmit();
      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('owner_id' in sent).toBeFalse();
      expect('owner_email' in sent).toBeFalse();
      expect(sent.title).toBe('Renamed');
    });

    it('keeps the other edits when the server refuses an owner change, and puts the owner back', () => {
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, owner_id: 7, status_rules: statusRules() }));
      decisionService.updateDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 403, error: { error: OWNER_REFUSAL, code: 'not_permitted', action: 'change_owner' }
      })));
      decisionService.getStatusRules.and.returnValue(of(statusRules({ can_change_owner: false, cannot_change_owner_reason: OWNER_REFUSAL })));
      createPage('42');

      component.form.patchValue({ title: 'Renamed', context: 'More context' });
      component.selectedOwnerId = 8;
      component.onSubmit();
      fixture.detectChanges();

      expect((component as any).snackBar.open).toHaveBeenCalledWith(OWNER_REFUSAL, 'Close', jasmine.anything());
      expect(component.form.get('title')?.value).toBe('Renamed');
      expect(component.form.get('context')?.value).toBe('More context');
      expect(component.selectedOwnerId).toBe(7);
      expect(component.ownerLocked).toBeTrue();
      expect(component.hasUnsavedChanges()).toBeTrue();
    });

    it('leaves the owner fields open when the person may change it', () => {
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, status_rules: statusRules({ can_change_owner: true }) }));
      createPage('42');
      fixture.detectChanges();
      expect(component.ownerLocked).toBeFalse();
      expect(fixture.nativeElement.querySelector('[data-testid="owner-locked-reason"]')).toBeNull();
    });
  });

  describe('owner at creation', () => {
    const SET_OWNER_REFUSAL = 'You cannot choose the owner of a new decision in this organisation: the owner may change its status, so an admin or a steward assigns the owner. Create it without an owner and ask one of them.';

    it('disables the owner fields with the reason and sends no owner when only admins and stewards name it', async () => {
      decisionService.getCreationRules.and.returnValue(of(creationRules({
        allowed_statuses: ['proposed'], cannot_create_reasons: { accepted: CREATE_REFUSAL },
        can_set_owner: false, cannot_set_owner_reason: SET_OWNER_REFUSAL,
        settings: { status_change_authority: 'owner_and_stewards', status_change_note_required: false, accepted_text_policy: 'editable' }
      })));
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));
      createPage();
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();

      expect(component.ownerLocked).toBeTrue();
      expect(fixture.nativeElement.querySelector('[data-testid="owner-locked-reason"]').textContent).toContain(SET_OWNER_REFUSAL);
      expect(fixture.nativeElement.querySelector('input[data-testid="owner-email-input"]').disabled).toBeTrue();

      component.form.patchValue({ title: 'Ownerless' });
      component.onSubmit();
      const sent = decisionService.createDecision.calls.mostRecent().args[0] as any;
      expect('owner_id' in sent).toBeFalse();
      expect('owner_email' in sent).toBeFalse();
    });

    it('leaves the owner fields open when the person may name the owner', () => {
      decisionService.getCreationRules.and.returnValue(of(creationRules({ can_set_owner: true, cannot_set_owner_reason: null })));
      createPage();
      fixture.detectChanges();
      expect(component.ownerLocked).toBeFalse();
      expect(fixture.nativeElement.querySelector('[data-testid="owner-locked-reason"]')).toBeNull();
    });

    it('clears and locks the owner when the server refuses it, keeping the rest of the form', () => {
      createPage();
      decisionService.createDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 403, error: { error: SET_OWNER_REFUSAL, code: 'not_permitted', action: 'change_owner' }
      })));
      component.form.patchValue({ title: 'Mine', context: 'Why' });
      component.selectedOwnerId = 7;

      component.onSubmit();
      fixture.detectChanges();

      expect(component.selectedOwnerId).toBeNull();
      expect(component.ownerLocked).toBeTrue();
      expect(component.ownerLockedReason).toBe(SET_OWNER_REFUSAL);
      expect(component.form.get('context')?.value).toBe('Why');
      expect(component.form.get('status')?.value).toBe('proposed');
    });
  });

  describe('unsaved edits before a status action', () => {
    const LOCKED = 'DR-42 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.';
    const proposed: Decision = { ...mockDecision, status: 'proposed',
      status_rules: statusRules({ status: 'proposed', allowed_statuses: ['accepted', 'archived'] }) };
    const acceptedAndLocked: Decision = { ...mockDecision, status: 'accepted',
      status_rules: statusRules({ text_locked: true, text_locked_reason: LOCKED,
        settings: { status_change_authority: 'members', status_change_note_required: false, accepted_text_policy: 'locked' } }) };

    /** The page's dialogs: the unsaved-changes question answers `choice`; the status dialog `statusResult`. */
    function dialogs(choice: 'save' | 'discard' | 'cancel', statusResult: any = undefined): jasmine.Spy {
      return spyOn((component as any).dialog, 'open').and.callFake((type: unknown) => ({
        afterClosed: () => of(type === UnsavedChangesDialogComponent ? choice : statusResult)
      }));
    }

    function opened(spy: jasmine.Spy): unknown[] {
      return spy.calls.all().map((call) => call.args[0]);
    }

    it('acts at once when nothing is unsaved', () => {
      decisionService.getDecision.and.returnValue(of(proposed));
      createPage('42');
      const open = dialogs('cancel');
      let given: Decision | null = null;
      component.resolveUnsavedChanges().subscribe((decision) => (given = decision));
      expect(given as unknown).toEqual(component.decision);
      expect(open).not.toHaveBeenCalled();
    });

    it('Cancel keeps the typed text and opens no status dialog', () => {
      decisionService.getDecision.and.returnValue(of(proposed));
      createPage('42');
      component.form.patchValue({ context: 'Typed, not saved' });
      const open = dialogs('cancel');

      component.reopen();

      expect(opened(open)).toEqual([UnsavedChangesDialogComponent]);
      expect(component.form.get('context')?.value).toBe('Typed, not saved');
      expect(decisionService.updateDecision).not.toHaveBeenCalled();
    });

    it('Discard puts back the stored text, then opens the status dialog', () => {
      decisionService.getDecision.and.returnValue(of(proposed));
      createPage('42');
      component.form.patchValue({ context: 'Typed, not saved' });
      component.selectedOwnerId = 8;
      const open = dialogs('discard');

      component.reopen();

      expect(opened(open)).toEqual([UnsavedChangesDialogComponent, StatusChangeDialogComponent]);
      expect(component.form.get('context')?.value).toBe(mockDecision.context);
      expect(component.selectedOwnerId).toBeNull();
      expect(component.hasUnsavedChanges()).toBeFalse();
      expect(decisionService.updateDecision).not.toHaveBeenCalled();
    });

    it('Save saves the typed text first, then opens the status dialog on the saved decision', () => {
      decisionService.getDecision.and.returnValue(of(proposed));
      const saved = { ...proposed, context: 'Typed, then saved' };
      decisionService.updateDecision.and.returnValue(of(saved));
      createPage('42');
      component.form.patchValue({ context: 'Typed, then saved' });
      const open = dialogs('save');

      component.reopen();

      expect((decisionService.updateDecision.calls.mostRecent().args[1] as any).context).toBe('Typed, then saved');
      expect(opened(open)).toEqual([UnsavedChangesDialogComponent, StatusChangeDialogComponent]);
      expect((open.calls.mostRecent().args[1] as any).data.decision.context).toBe('Typed, then saved');
      expect(component.hasUnsavedChanges()).toBeFalse();
    });

    it('a failed Save opens no status dialog and keeps the text', () => {
      decisionService.getDecision.and.returnValue(of(proposed));
      decisionService.updateDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 500, error: { error: 'Failed' } })));
      createPage('42');
      component.form.patchValue({ context: 'Typed, not saved' });
      const open = dialogs('save');

      component.reopen();

      expect(opened(open)).toEqual([UnsavedChangesDialogComponent]);
      expect(component.form.get('context')?.value).toBe('Typed, not saved');
    });

    it('Supersede asks first, and goes nowhere on Cancel', () => {
      decisionService.getDecision.and.returnValue(of(acceptedAndLocked));
      createPage('42');
      component.selectedOwnerId = 8;
      dialogs('cancel');

      component.startSupersede();

      expect(router.navigate).not.toHaveBeenCalled();
    });

    it('accepting under "locked" never replaces typed text without a choice', () => {
      decisionService.getDecision.and.returnValue(of(proposed));
      createPage('42');
      component.form.patchValue({ context: 'Typed, not saved' });

      // The status changed (for example in another tab) while text was typed
      component.onDecisionChanged(acceptedAndLocked);
      fixture.detectChanges();

      expect(component.form.get('context')?.value).toBe('Typed, not saved');
      expect(component.lockedTextUnsaved).toBeTrue();
      expect(fixture.nativeElement.querySelector('[data-testid="locked-text-unsaved"]').textContent).toContain(LOCKED);

      component.discardTextChanges();
      fixture.detectChanges();
      expect(component.form.get('context')?.value).toBe(mockDecision.context);
      expect(fixture.nativeElement.querySelector('[data-testid="locked-text-unsaved"]')).toBeNull();
    });

    it('keeps the typed text when a save is refused because the decision was locked meanwhile', () => {
      decisionService.getDecision.and.returnValue(of(proposed));
      decisionService.updateDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 409, error: { error: LOCKED, code: 'text_locked', fields: ['context'] } })));
      decisionService.getStatusRules.and.returnValue(of(acceptedAndLocked.status_rules!));
      createPage('42');
      component.form.patchValue({ context: 'Typed, not saved' });

      component.onSubmit();
      fixture.detectChanges();

      expect(component.form.get('context')?.value).toBe('Typed, not saved');
      expect(component.textLocked).toBeTrue();
      expect(component.lockedTextUnsaved).toBeTrue();
      expect(component.hasUnsavedChanges()).toBeTrue();
      // Saving again would drop the text: refused until the person chooses
      decisionService.updateDecision.calls.reset();
      component.onSubmit();
      expect(decisionService.updateDecision).not.toHaveBeenCalled();
    });
  });
});
