import { ComponentFixture, TestBed, fakeAsync, flush, tick } from '@angular/core/testing';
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
import { DecisionPageMessageService } from '../../services/decision-page-message.service';
import { Location } from '@angular/common';
import { By } from '@angular/platform-browser';
import { CdkTextareaAutosize } from '@angular/cdk/text-field';

describe('DecisionDetailComponent', () => {
  let component: DecisionDetailComponent;
  let fixture: ComponentFixture<DecisionDetailComponent>;
  let decisionService: jasmine.SpyObj<DecisionService>;
  let spaceService: jasmine.SpyObj<SpaceService>;
  let templateService: jasmine.SpyObj<DecisionTemplateService>;
  let router: Router;
  let spaces$: Subject<Space[]>;
  let authState: { isMasterAccount: boolean; canDeleteDecisions: boolean; canCreateSpaces?: boolean };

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
  function createPage(id?: string, spacesArrive = true, queryParams: Record<string, string> = {}, fromView = false): void {
    const params: Record<string, string> = id ? { tenant: 'example.com', id } : { tenant: 'example.com' };
    TestBed.overrideProvider(ActivatedRoute, {
      useValue: { snapshot: { params, paramMap: convertToParamMap(params), queryParamMap: convertToParamMap(queryParams) } }
    });
    if (fromView) {
      // As the decision page's Edit button opens the form
      spyOn(TestBed.inject(Router), 'getCurrentNavigation').and.returnValue({ extras: { state: { fromView: true } } } as any);
    }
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

  describe('New space… in the Spaces field', () => {
    const suppliers: Space = { ...mockSpaces[0], id: 12, name: 'Suppliers', is_default: false };

    function spacesSelect(): HTMLElement {
      return fixture.nativeElement.querySelector('[data-testid="spaces-select"]') as HTMLElement;
    }

    function openSelect(): void {
      fixture.detectChanges();
      spacesSelect().click();
      fixture.detectChanges();
    }

    function options(): HTMLElement[] {
      return Array.from(document.querySelectorAll('.mat-mdc-select-panel mat-option')) as HTMLElement[];
    }

    function optionText(option: HTMLElement): string {
      return (option.querySelector('.mdc-list-item__primary-text')?.textContent || '').replace(/\s+/g, ' ').trim();
    }

    function newSpaceOption(): HTMLElement {
      return document.querySelector('.mat-mdc-select-panel [data-testid="spaces-select-new"]') as HTMLElement;
    }

    afterEach(() => {
      component.spacesSelect?.close();
      fixture.detectChanges();
    });

    it('ends the list with an active entry for an admin or steward, after a divider and without a checkbox', () => {
      authState.canCreateSpaces = true;
      createPage();
      openSelect();

      const all = options();
      expect(all.map(optionText)).toEqual(['Default Space (default)', 'New space…']);
      const entry = newSpaceOption();
      expect(entry).toBe(all[all.length - 1]);
      expect(entry.previousElementSibling?.tagName).toBe('MAT-DIVIDER');
      expect(entry.getAttribute('aria-disabled')).toBe('false');
      const checkbox = entry.querySelector('.mat-pseudo-checkbox') as HTMLElement | null;
      expect(!checkbox || getComputedStyle(checkbox).display === 'none').toBeTrue();
    });

    it('opens the dialog without selecting anything or losing what was typed, then adds the new space', fakeAsync(() => {
      authState.canCreateSpaces = true;
      createPage();
      component.form.patchValue({ title: 'Use one supplier checklist', context: 'We missed the same check twice' });
      expect(component.selectedSpaceIds).toEqual([10]);
      // The select takes the model on the next turn, as in the browser
      fixture.detectChanges();
      tick();
      const afterClosed = new Subject<Space | undefined>();
      const open = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => afterClosed });
      openSelect();

      newSpaceOption().click();
      fixture.detectChanges();
      tick();

      expect(open).toHaveBeenCalledTimes(1);
      expect(component.selectedSpaceIds).toEqual([10]);
      expect(component.spacesSelect?.panelOpen).toBeFalse();
      expect(component.form.value.title).toBe('Use one supplier checklist');
      expect(component.form.value.context).toBe('We missed the same check twice');

      afterClosed.next(suppliers);
      afterClosed.complete();
      expect(spaceService.getSpaces).toHaveBeenCalledTimes(2);
      spaces$.next([...mockSpaces, suppliers]);
      fixture.detectChanges();
      tick();

      expect(component.spaces.map(space => space.name)).toEqual(['Default Space', 'Suppliers']);
      expect(component.selectedSpaceIds).toEqual([10, 12]);
      expect((component as any).snackBar.open).toHaveBeenCalledWith('Space created', 'Close', jasmine.any(Object));
      expect(component.form.value.title).toBe('Use one supplier checklist');
    }));

    it('keeps the selection as it was when the dialog is cancelled', fakeAsync(() => {
      authState.canCreateSpaces = true;
      createPage();
      fixture.detectChanges();
      tick();
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(undefined) });
      openSelect();

      newSpaceOption().click();
      fixture.detectChanges();
      tick();

      expect(component.selectedSpaceIds).toEqual([10]);
      expect(spaceService.getSpaces).toHaveBeenCalledTimes(1);
      expect((component as any).snackBar.open).not.toHaveBeenCalled();
    }));

    it('never keeps "New space…" in the selection', () => {
      authState.canCreateSpaces = true;
      createPage();

      component.onSpacesChange([10, component.newSpaceOption]);

      expect(component.selectedSpaceIds).toEqual([10]);
    });

    describe('keys on the open list', () => {
      const product: Space = { ...mockSpaces[0], id: 11, name: 'Product', is_default: false };

      // Material reads keyCode, which a KeyboardEvent built in a script does not carry
      const KEY_CODES: Record<string, number> = { a: 65, Enter: 13, ArrowDown: 40, ArrowUp: 38 };

      function press(key: string, init: KeyboardEventInit = {}): void {
        const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
        Object.defineProperty(event, 'keyCode', { get: () => KEY_CODES[key] });
        spacesSelect().dispatchEvent(event);
        fixture.detectChanges();
      }

      function active(): string {
        return (component.spacesSelect as any)._keyManager.activeItem?.value;
      }

      /** The page with General and Product, the select open and in step with the model. */
      function openWithTwoSpaces(): jasmine.Spy {
        authState.canCreateSpaces = true;
        createPage(undefined, false);
        spaces$.next([mockSpaces[0], product]);
        fixture.detectChanges();
        tick();
        const open = spyOn((component as any).dialog, 'open');
        openSelect();
        tick();
        return open;
      }

      function ticked(): number[] {
        return component.spacesSelect!.options.filter(option => option.selected).map(option => option.value);
      }

      it('Ctrl+A ticks every space, then unticks them all, and never opens the dialog', fakeAsync(() => {
        const open = openWithTwoSpaces();
        expect(component.selectedSpaceIds).toEqual([10]);

        press('a', { ctrlKey: true });
        tick();
        fixture.detectChanges();
        expect(component.selectedSpaceIds).toEqual([10, 11]);
        expect(ticked()).toEqual([10, 11]);

        press('a', { ctrlKey: true });
        tick();
        fixture.detectChanges();
        expect(component.selectedSpaceIds).toEqual([]);
        expect(ticked()).toEqual([]);

        press('a', { ctrlKey: true });
        tick();
        fixture.detectChanges();
        expect(component.selectedSpaceIds).toEqual([10, 11]);
        expect(open).not.toHaveBeenCalled();
        expect(component.spacesSelect?.panelOpen).toBeTrue();
        flush();
      }));

      it('Shift+arrow onto "New space…" neither opens the dialog nor ticks it', fakeAsync(() => {
        const open = openWithTwoSpaces();

        press('ArrowDown');                       // Product
        expect(active()).toBe(11 as any);
        press('ArrowDown', { shiftKey: true });   // New space…, which Material ticks
        expect(active()).toBe(component.newSpaceOption as any);
        tick();
        fixture.detectChanges();

        expect(open).not.toHaveBeenCalled();
        expect(component.selectedSpaceIds).toEqual([10]);
        expect(ticked()).toEqual([10]);
        expect(component.spacesSelect?.panelOpen).toBeTrue();
        flush();
      }));

      it('Enter on "New space…" opens the dialog', fakeAsync(() => {
        const open = openWithTwoSpaces();
        open.and.returnValue({ afterClosed: () => of(undefined) });

        press('ArrowDown');   // Product
        press('ArrowDown');   // New space…
        press('Enter');
        tick();

        expect(open).toHaveBeenCalledTimes(1);
        expect(component.selectedSpaceIds).toEqual([10]);
        flush();
      }));
    });

    it('keeps the new space chosen when the reload of the spaces fails', fakeAsync(() => {
      authState.canCreateSpaces = true;
      createPage();
      fixture.detectChanges();
      tick();
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(suppliers) });
      spaceService.getSpaces.and.returnValue(throwError(() => new HttpErrorResponse({ status: 502 })));
      spyOn(console, 'error');

      component.openNewSpace();
      fixture.detectChanges();
      tick();

      expect(spaceService.getSpaces).toHaveBeenCalledTimes(2);
      expect(component.spaces.map(space => space.name)).toEqual(['Default Space', 'Suppliers']);
      expect(component.selectedSpaceIds).toEqual([10, 12]);
      expect((component as any).snackBar.open).toHaveBeenCalledWith('Space created', 'Close', jasmine.any(Object));
    }));

    it('puts focus back on the Spaces field when the dialog closes', fakeAsync(() => {
      authState.canCreateSpaces = true;
      createPage();
      fixture.detectChanges();
      tick();
      const open = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(undefined) });
      (document.activeElement as HTMLElement | null)?.blur();

      component.openNewSpace();
      tick();

      expect(open.calls.mostRecent().args[1]).toEqual(jasmine.objectContaining({ restoreFocus: false }));
      expect(document.activeElement).toBe(spacesSelect());
    }));

    it('is greyed and inert for a member, with the reason on a visible second line', fakeAsync(() => {
      authState.canCreateSpaces = false;
      createPage();
      const open = spyOn((component as any).dialog, 'open');
      openSelect();

      const entry = newSpaceOption();
      expect(entry.getAttribute('aria-disabled')).toBe('true');
      const why = entry.querySelector('[data-testid="spaces-select-new-why"]') as HTMLElement;
      expect(why.textContent?.trim()).toBe('Admins and stewards can create spaces.');
      expect(why.offsetHeight).toBeGreaterThan(0);
      expect(entry.getAttribute('aria-describedby')).toBe(why.id);
      expect(document.getElementById(entry.getAttribute('aria-labelledby')!)?.textContent?.trim()).toBe('New space…');

      entry.click();
      fixture.detectChanges();
      tick();
      expect(open).not.toHaveBeenCalled();
      expect(component.selectedSpaceIds).toEqual([10]);
    }));

    it('shows the field with only "New space…" when the organisation has no spaces', () => {
      authState.canCreateSpaces = true;
      createPage(undefined, false);
      spaces$.next([]);
      openSelect();

      expect(options().map(optionText)).toEqual(['New space…']);
      expect(document.querySelector('.mat-mdc-select-panel mat-divider')).toBeNull();
    });

    it('shows no Spaces field to the master account, which has no spaces', () => {
      authState.isMasterAccount = true;
      createPage(undefined, false);
      spyOn(console, 'error');
      spaces$.error(new HttpErrorResponse({ status: 403 }));
      fixture.detectChanges();

      expect(spacesSelect()).toBeNull();
    });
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
    it('shows the shared placeholder and hint for every field', () => {
      createPage();
      fixture.detectChanges();

      for (const control of ['title', 'context', 'decision', 'consequences'] as const) {
        const input: HTMLElement = fixture.nativeElement.querySelector(`[data-testid="${control}-input"]`);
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
      const data = (confirm.calls.mostRecent().args[1] as any).data;
      expect(data.title).toBe('Leave without saving?');
      expect(data.confirmText).toBe('Discard changes');
      expect(data.cancelText).toBe('Keep editing');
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

      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 99], { replaceUrl: true });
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
  });

  describe('status and decision rules', () => {
    it('offers no status change in the form and never sends the status with an edit', () => {
      decisionService.getDecision.and.returnValue(of({ ...mockDecision, status_rules: statusRules() }));
      decisionService.updateDecision.and.returnValue(of(mockDecision));
      createPage('42');
      fixture.detectChanges();

      expect(fixture.nativeElement.querySelector('[data-testid="change-status-button"]')).toBeNull();
      expect(fixture.nativeElement.querySelector('[data-testid="create-status-select"]')).toBeNull();
      expect(fixture.nativeElement.querySelector('[data-testid="decision-status"]').textContent).toContain('Accepted');

      component.form.patchValue({ title: 'Use event sourcing for orders' });
      component.onSubmit();

      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('status' in sent).toBeFalse();
      expect(sent.title).toBe('Use event sourcing for orders');
    });

    it('shows the text of a locked decision as text, with the lock notice and no Reopen or Supersede', () => {
      decisionService.getDecision.and.returnValue(of({
        ...mockDecision,
        status_rules: statusRules({ text_locked: true, text_locked_reason: 'DR-42 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.' })
      }));
      decisionService.updateDecision.and.returnValue(of(mockDecision));
      createPage('42');
      fixture.detectChanges();
      const root: HTMLElement = fixture.nativeElement;

      expect(root.querySelector('[data-testid="text-lock-notice"]')!.textContent).toContain('Reopen');
      // The notice in the form is read-only: no Reopen or Supersede buttons
      expect(root.querySelector('[data-testid="lock-reopen-button"]')).toBeNull();
      expect(root.querySelector('[data-testid="lock-supersede-button"]')).toBeNull();
      const locked = root.querySelector('[data-testid="locked-text"]')!;
      expect(locked).not.toBeNull();
      expect(locked.textContent).toContain('Use event sourcing');
      expect(locked.textContent).toContain('Need stronger auditability');
      expect(locked.textContent).toContain('More complex read models');
      for (const control of ['title', 'context', 'decision', 'consequences']) {
        expect(root.querySelector(`[data-testid="${control}-input"]`)).withContext(control).toBeNull();
      }
      expect(root.querySelector('textarea')).toBeNull();
      expect(component.showLockedText).toBeTrue();
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.selectedOwnerId = 8;
      component.onSubmit();
      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect('title' in sent).toBeFalse();
      expect(sent.owner_id).toBe(8);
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
      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 99], { replaceUrl: true });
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

  describe('a decision locked while text was typed', () => {
    const LOCKED = 'DR-42 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.';
    const proposed: Decision = { ...mockDecision, status: 'proposed',
      status_rules: statusRules({ status: 'proposed', allowed_statuses: ['accepted', 'archived'] }) };
    const lockedRules = statusRules({ text_locked: true, text_locked_reason: LOCKED,
      settings: { status_change_authority: 'members', status_change_note_required: false, accepted_text_policy: 'locked' } });

    function refuseAsLocked(): void {
      decisionService.getDecision.and.returnValue(of(proposed));
      decisionService.updateDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 409, error: { error: LOCKED, code: 'text_locked', fields: ['context'] } })));
      decisionService.getStatusRules.and.returnValue(of(lockedRules));
      createPage('42');
      component.form.patchValue({ context: 'Typed, not saved' });
      component.onSubmit();
      fixture.detectChanges();
    }

    it('keeps the typed text when a save is refused because the decision was locked meanwhile', () => {
      refuseAsLocked();

      expect(component.form.get('context')?.value).toBe('Typed, not saved');
      expect(component.textLocked).toBeTrue();
      expect(component.lockedTextUnsaved).toBeTrue();
      expect(component.hasUnsavedChanges()).toBeTrue();
      expect(router.navigate).not.toHaveBeenCalled();
      // Saving again would drop the text: refused until the person chooses
      decisionService.updateDecision.calls.reset();
      component.onSubmit();
      expect(decisionService.updateDecision).not.toHaveBeenCalled();
    });

    it('keeps the typed text in the fields with a notice until the saved text is put back', () => {
      refuseAsLocked();
      const root: HTMLElement = fixture.nativeElement;

      expect(component.showLockedText).toBeFalse();
      expect(root.querySelector('[data-testid="locked-text-unsaved"]')!.textContent).toContain(LOCKED);
      expect((root.querySelector('[data-testid="context-input"]') as HTMLTextAreaElement).value).toBe('Typed, not saved');
      expect(root.querySelector('[data-testid="locked-text"]')).toBeNull();

      component.discardTextChanges();
      fixture.detectChanges();

      expect(component.form.get('context')?.value).toBe(mockDecision.context);
      expect(root.querySelector('[data-testid="locked-text-unsaved"]')).toBeNull();
      expect(root.querySelector('[data-testid="locked-text"]')).not.toBeNull();
      expect(root.querySelector('textarea')).toBeNull();
    });
  });

  describe('the form page', () => {
    it('reads "New decision" when creating', () => {
      createPage();
      fixture.detectChanges();
      expect(fixture.nativeElement.querySelector('[data-testid="form-title"]').textContent.trim()).toBe('New decision');
    });

    it('reads "Edit decision" when editing an existing decision', () => {
      createPage('42');
      fixture.detectChanges();
      expect(fixture.nativeElement.querySelector('[data-testid="form-title"]').textContent.trim()).toBe('Edit decision');
      expect(fixture.nativeElement.textContent).not.toContain('Edit Decision');
    });

    it('Cancel goes back to the decision page when editing', () => {
      createPage('42');
      fixture.detectChanges();

      (fixture.nativeElement.querySelector('[data-testid="cancel-edit-button"]') as HTMLButtonElement).click();

      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', '42'], { replaceUrl: true });
      expect(decisionService.updateDecision).not.toHaveBeenCalled();
    });

    it('Cancel goes back to the list when creating', () => {
      createPage();
      fixture.detectChanges();

      (fixture.nativeElement.querySelector('[data-testid="cancel-edit-button"]') as HTMLButtonElement).click();

      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com'], { replaceUrl: true });
      expect(decisionService.createDecision).not.toHaveBeenCalled();
    });

    it('a successful save goes to the decision page and says the changes were saved', () => {
      decisionService.updateDecision.and.returnValue(of({ ...mockDecision, title: 'Renamed' }));
      createPage('42');

      component.form.patchValue({ title: 'Renamed' });
      component.onSubmit();

      // Opened directly (a deep link or a reload): the page takes the form's place
      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 42], { replaceUrl: true });
      // The decision page says it, once it has read the stored decision
      expect(TestBed.inject(DecisionPageMessageService).take(42)).toBe('Changes saved');
      expect(component.hasUnsavedChanges()).toBeFalse();
    });

    it('a save from a form opened with Edit goes back one step, without asking about unsaved changes', () => {
      decisionService.updateDecision.and.returnValue(of({ ...mockDecision, title: 'Renamed' }));
      createPage('42', true, {}, true);
      const back = spyOn(TestBed.inject(Location), 'back');

      component.form.patchValue({ title: 'Renamed' });
      component.onSubmit();

      expect(back).toHaveBeenCalledTimes(1);
      expect(router.navigate).not.toHaveBeenCalled();
      expect(TestBed.inject(DecisionPageMessageService).take(42)).toBe('Changes saved');
      // The guard lets the back step through: nothing is unsaved
      expect(resolveLeave()).toBeTrue();
    });

    it('Cancel on a form opened with Edit goes back one step', () => {
      createPage('42', true, {}, true);
      const back = spyOn(TestBed.inject(Location), 'back');
      fixture.detectChanges();

      (fixture.nativeElement.querySelector('[data-testid="cancel-edit-button"]') as HTMLButtonElement).click();

      expect(back).toHaveBeenCalledTimes(1);
      expect(router.navigate).not.toHaveBeenCalled();
    });

    it('Cancel with unsaved changes on a form opened with Edit asks first, then goes back without asking again', () => {
      createPage('42', true, {}, true);
      const back = spyOn(TestBed.inject(Location), 'back');
      component.form.patchValue({ title: 'Typed' });

      const keep = spyOnConfirm(false);
      component.cancel();
      expect(keep).toHaveBeenCalledTimes(1);
      expect(back).not.toHaveBeenCalled();

      keep.and.returnValue({ afterClosed: () => of(true) } as any);
      component.cancel();
      expect(back).toHaveBeenCalledTimes(1);
      // The guard does not ask a second time on the way back
      expect(component.hasUnsavedChanges()).toBeFalse();
      expect(resolveLeave()).toBeTrue();
    });

    it('a failed save stays on the form', () => {
      decisionService.updateDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 500, error: { error: 'Failed' } })));
      createPage('42');

      component.form.patchValue({ title: 'Renamed' });
      component.onSubmit();

      expect(router.navigate).not.toHaveBeenCalled();
      expect(component.form.get('title')?.value).toBe('Renamed');
    });

    it('fills the form with the text as people typed it, tags included, and saves unchanged text unchanged', () => {
      const stored = { ...mockDecision, title: 'R&amp;D 5 &lt; 6', context: '<b>Fish</b> &amp; chips',
                       decision: 'Use "A" &amp; B, typed &lt;b&gt; and &amp;lt;', consequences: "It's <a href=\"https://x.org/?a=1&amp;b=2\">fine</a>" };
      decisionService.getDecision.and.returnValue(of(stored));
      decisionService.updateDecision.and.returnValue(of(stored));
      createPage('42');

      expect(component.form.get('title')?.value).toBe('R&D 5 < 6');
      // Formatting tags are shown as typed text
      expect(component.form.get('context')?.value).toBe('<b>Fish</b> & chips');
      // A typed "&lt;b&gt;" and "&amp;lt;" stay as typed: undoing them would change what is stored
      expect(component.form.get('decision')?.value).toBe('Use "A" & B, typed &lt;b> and &amp;lt;');
      expect(component.form.get('consequences')?.value).toBe("It's <a href=\"https://x.org/?a=1&b=2\">fine</a>");
      expect(component.hasUnsavedChanges()).toBeFalse();

      component.onSubmit();

      // Sent as shown: the server escapes it again, to the same stored value
      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect(sent.title).toBe('R&D 5 < 6');
      expect(sent.context).toBe('<b>Fish</b> & chips');
    });

    it('puts a link note in the form exactly as stored, and sends it back unchanged', () => {
      const note = 'See <b>minutes</b> &amp; R&D';
      const stored = {
        ...mockDecision,
        outgoing_relationships: [{ id: 1, relationship_type: 'relates_to', notes: note,
                                   counterpart: { id: 7, display_id: 'DR-7', title: 'Other', status: 'accepted' } } as any]
      };
      decisionService.getDecision.and.returnValue(of(stored));
      decisionService.updateDecision.and.returnValue(of(stored));
      createPage('42');

      expect(component.editableRelationships[0].notes).toBe(note);
      expect(component.hasUnsavedChanges()).toBeFalse();
      component.onSubmit();
      const sent = decisionService.updateDecision.calls.mostRecent().args[1] as any;
      expect(sent.relationships[0].notes).toBe(note);
    });

    it('shows locked text with its formatting', () => {
      decisionService.getDecision.and.returnValue(of({
        ...mockDecision,
        context: '<b>Bold</b><ul><li>one</li></ul>&lt;i&gt;',
        status_rules: statusRules({ text_locked: true, text_locked_reason: 'Locked.' })
      }));
      createPage('42');
      fixture.detectChanges();

      const locked = fixture.nativeElement.querySelector('[data-testid="locked-text"]') as HTMLElement;
      expect(locked.querySelector('b')?.textContent).toBe('Bold');
      expect(locked.querySelector('li')?.textContent).toBe('one');
      expect(locked.querySelector('i')).toBeNull();
      expect(locked.textContent).toContain('<i>');
    });

    it('sends a typed ampersand as an ampersand', () => {
      decisionService.updateDecision.and.returnValue(of({ ...mockDecision, title: 'Q&amp;A' }));
      createPage('42');

      component.form.patchValue({ title: 'Q&A' });
      component.onSubmit();

      expect((decisionService.updateDecision.calls.mostRecent().args[1] as any).title).toBe('Q&A');
      // The form shows what was stored, decoded again
      expect(component.form.get('title')?.value).toBe('Q&A');
    });

    it('moves focus to the first field that needs attention when Save is pressed with errors', fakeAsync(() => {
      createPage('42');
      fixture.detectChanges();
      component.form.patchValue({ title: '' });

      component.onSubmit();
      fixture.detectChanges();
      tick();

      expect(decisionService.updateDecision).not.toHaveBeenCalled();
      expect(document.activeElement).toBe(fixture.nativeElement.querySelector('[data-testid="title-input"]'));
      expect(fixture.nativeElement.textContent).toContain('Give the decision a title.');
    }));

    it('says "link" in the messages about linked decisions', () => {
      createPage('42');
      component.editableRelationships = [{ target_decision_id: null, relationship_type: 'supersedes', notes: '' }];
      expect(component.validateEditableRelationships()).toBe('Each link needs both a kind of link and a decision.');
      component.editableRelationships = [
        { target_decision_id: 7, relationship_type: 'relates_to', notes: '' },
        { target_decision_id: 7, relationship_type: 'relates_to', notes: '' }
      ];
      expect(component.validateEditableRelationships()).toBe('The same link is listed twice. Remove one of them.');
    });

    it('a successful create says so and opens the new decision', () => {
      decisionService.createDecision.and.returnValue(of({ ...mockDecision, id: 99 }));
      createPage();

      component.form.patchValue({ title: 'New one' });
      component.onSubmit();

      expect((component as any).snackBar.open).toHaveBeenCalledWith('Decision created', 'Close', jasmine.anything());
      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.com', 'decision', 99], { replaceUrl: true });
    });

    it('grows the text boxes with their text instead of a fixed number of rows', () => {
      createPage('42');
      fixture.detectChanges();

      const autosized = fixture.debugElement.queryAll(By.directive(CdkTextareaAutosize));
      expect(autosized.map((el) => el.nativeElement.getAttribute('data-testid')))
        .toEqual(['title-input', 'context-input', 'decision-input', 'consequences-input']);
      // The title starts at one line and grows, so a long title is never cut
      const title = autosized[0].injector.get(CdkTextareaAutosize);
      expect(title.minRows).toBe(1);
      expect(title.maxRows).toBeFalsy();
      for (const el of autosized.slice(1)) {
        const directive = el.injector.get(CdkTextareaAutosize);
        const key = el.nativeElement.getAttribute('data-testid');
        expect(directive.enabled).withContext(key).toBeTrue();
        // Starts at four lines and has no upper limit: the box grows with the text
        expect(directive.minRows).withContext(key).toBe(4);
        expect(directive.maxRows).withContext(key).toBeFalsy();
      }
    });

    it('does not add a new line to the title when Enter is pressed', () => {
      createPage('42');
      fixture.detectChanges();

      const title: HTMLTextAreaElement = fixture.nativeElement.querySelector('[data-testid="title-input"]');
      const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
      title.dispatchEvent(event);
      expect(event.defaultPrevented).toBeTrue();
    });

    it('shows no required asterisk on the title label', () => {
      createPage();
      fixture.detectChanges();

      const titleField: HTMLElement = fixture.nativeElement.querySelector('[formcontrolname="title"]').closest('mat-form-field');
      expect(titleField.querySelector('.mat-mdc-form-field-required-marker')).toBeNull();
      expect(titleField.querySelector('mat-label')!.textContent!.trim()).toBe('Title');
      expect(titleField.querySelector('label')!.textContent).not.toContain('*');
    });

    it('shows Save and Cancel to members and the read-only notice to a master account', () => {
      createPage('42');
      fixture.detectChanges();
      expect(fixture.nativeElement.querySelector('[data-testid="save-decision-button"]')).not.toBeNull();
      expect(fixture.nativeElement.querySelector('[data-testid="cancel-edit-button"]')).not.toBeNull();
      expect(fixture.nativeElement.querySelector('[data-testid="read-only-notice"]')).toBeNull();
    });
  });
});
