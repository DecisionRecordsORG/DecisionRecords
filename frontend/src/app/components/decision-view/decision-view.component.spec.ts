import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ActivatedRoute, Router, RouterLink, convertToParamMap, provideRouter } from '@angular/router';
import { By } from '@angular/platform-browser';
import { DecisionPageMessageService } from '../../services/decision-page-message.service';
import { HttpErrorResponse } from '@angular/common/http';
import { OverlayContainer } from '@angular/cdk/overlay';
import { BehaviorSubject, Subject, of, throwError } from 'rxjs';

import { DecisionViewComponent } from './decision-view.component';
import { DecisionService } from '../../services/decision.service';
import { AuthService } from '../../services/auth.service';
import { DecisionTemplateService } from '../../services/decision-template.service';
import { governanceTenantTemplate, tenantTemplate } from '../../services/decision-template.testing';
import { Decision, DecisionRelationship, GovernanceSettings, StatusRules } from '../../models/decision.model';
import { StatusChangeDialogComponent } from '../shared/status-change-dialog.component';
import { ConfirmDialogComponent } from '../shared/confirm-dialog.component';

describe('DecisionViewComponent', () => {
  let component: DecisionViewComponent;
  let fixture: ComponentFixture<DecisionViewComponent>;
  let decisionService: jasmine.SpyObj<DecisionService>;
  let templateService: jasmine.SpyObj<DecisionTemplateService>;
  let authState: { isMasterAccount: boolean; canDeleteDecisions: boolean };
  let router: Router;
  let params$: BehaviorSubject<ReturnType<typeof convertToParamMap>>;

  const LINK_REASON = 'FZV-056 is superseded by FZV-057. Remove that link to change its status.';
  const LOCKED = 'FZV-056 is accepted and locked. Reopen it to change it, or record a new decision that supersedes it.';

  function settings(authority: GovernanceSettings['status_change_authority']): GovernanceSettings {
    return { status_change_authority: authority, status_change_note_required: false, accepted_text_policy: 'editable' };
  }

  function rules(overrides: Partial<StatusRules> = {}): StatusRules {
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
      can_supersede: true,
      settings: settings('members'),
      ...overrides
    };
  }

  /** A superseded decision, superseded by FZV-057, that this person may undo. */
  function supersededRules(overrides: Partial<StatusRules> = {}): StatusRules {
    return rules({
      status: 'superseded',
      can_change_status: false,
      allowed_statuses: [],
      cannot_change_status_reason: LINK_REASON,
      superseded_by: [{ id: 57, display_id: 'FZV-057', title: 'Newer', relationship_id: 9 }],
      can_undo_supersede: true,
      // As the server says it: a decision already replaced cannot be replaced again
      can_supersede: false,
      cannot_supersede_reason: 'FZV-056 is already replaced by FZV-057. Undo that replacement before another decision can replace it.',
      ...overrides
    });
  }

  function decision(overrides: Partial<Decision> = {}): Decision {
    return {
      id: 56,
      display_id: 'FZV-056',
      title: 'Use event sourcing',
      context: 'Need stronger auditability',
      decision: 'Adopt append-only event storage',
      consequences: 'More complex read models',
      status: 'accepted',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      owner: { id: 7, email: 'ada@example.com', name: 'Ada Lovelace' } as any,
      outgoing_relationships: [],
      incoming_relationships: [],
      status_rules: rules(),
      ...overrides
    };
  }

  function render(value: Decision | null = decision()): HTMLElement {
    if (value) {
      decisionService.getDecision.and.returnValue(of(value));
    }
    fixture = TestBed.createComponent(DecisionViewComponent);
    component = fixture.componentInstance;
    router = TestBed.inject(Router);
    if (!jasmine.isSpy(router.navigate)) {
      spyOn(router, 'navigate').and.resolveTo(true);
    }
    const snackBar = (component as any).snackBar;
    if (!jasmine.isSpy(snackBar.open)) {
      spyOn(snackBar, 'open');
    }
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function byTestId(root: ParentNode, id: string): HTMLElement | null {
    return root.querySelector(`[data-testid="${id}"]`);
  }

  function allByTestId(root: ParentNode, id: string): HTMLElement[] {
    return Array.from(root.querySelectorAll(`[data-testid="${id}"]`));
  }

  function text(element: Element | null): string {
    return (element?.textContent || '').replace(/\s+/g, ' ').trim();
  }

  function paragraphs(root: HTMLElement, key: string): string[] {
    return Array.from(root.querySelectorAll(`[data-testid="section-${key}"] .decision-text > p`))
      .map((p) => p.innerHTML);
  }

  /** Open the More actions menu; its items render in the overlay container. */
  function openMenu(root: HTMLElement): HTMLElement {
    (byTestId(root, 'more-actions-button') as HTMLButtonElement).click();
    fixture.detectChanges();
    return TestBed.inject(OverlayContainer).getContainerElement();
  }

  function relationship(overrides: Partial<DecisionRelationship>): DecisionRelationship {
    return {
      id: 1,
      direction: 'outgoing',
      relationship_type: 'relates_to',
      label: 'Relates to',
      notes: null,
      counterpart: { id: 40, display_id: 'FZV-040', title: 'Older one', status: 'accepted' } as any,
      ...overrides
    };
  }

  beforeEach(async () => {
    decisionService = jasmine.createSpyObj<DecisionService>('DecisionService', ['getDecision', 'deleteDecision']);
    templateService = jasmine.createSpyObj<DecisionTemplateService>('DecisionTemplateService', ['getTenantTemplate']);
    templateService.getTenantTemplate.and.returnValue(of(tenantTemplate()));
    authState = { isMasterAccount: false, canDeleteDecisions: true };
    params$ = new BehaviorSubject(convertToParamMap({ tenant: 'example.org', id: '56' }));

    await TestBed.configureTestingModule({
      imports: [DecisionViewComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        {
          provide: ActivatedRoute,
          useValue: {
            snapshot: { paramMap: convertToParamMap({ tenant: 'example.org', id: '56' }) },
            paramMap: params$.asObservable()
          }
        },
        { provide: DecisionService, useValue: decisionService },
        { provide: DecisionTemplateService, useValue: templateService },
        { provide: AuthService, useValue: authState }
      ]
    }).compileComponents();
  });

  describe('reading', () => {
    it('opens as a read view: the only form field is the comment box', () => {
      const root = render();

      expect(decisionService.getDecision).toHaveBeenCalledWith(56);
      expect(byTestId(root, 'decision-read-view')).not.toBeNull();
      expect(root.querySelector('input')).toBeNull();
      expect(Array.from(root.querySelectorAll('textarea')).map((t) => t.id)).toEqual(['new-comment']);
      expect(root.querySelector('mat-form-field')).toBeNull();
    });

    it('shows the id, type, title as the page heading and the status', () => {
      const root = render(decision({ decision_type: 'Policy' }));

      expect(text(byTestId(root, 'decision-id'))).toBe('FZV-056');
      expect(text(byTestId(root, 'decision-type-value'))).toBe('Policy');
      const heading = root.querySelector('h1')!;
      expect(heading.getAttribute('data-testid')).toBe('decision-title');
      expect(text(heading)).toBe('Use event sourcing');
      expect(text(byTestId(root, 'decision-status'))).toContain('Accepted');
    });

    it('moves focus to the heading once the decision has loaded', () => {
      const root = render();
      fixture.detectChanges();
      expect(document.activeElement).toBe(byTestId(root, 'decision-title'));
    });

    it('names the owner, or says "Not named" when there is none', () => {
      let root = render();
      expect(text(byTestId(root, 'decision-owner'))).toBe('Ada Lovelace');

      fixture.destroy();
      root = render(decision({ owner: undefined, owner_email: undefined }));
      expect(text(byTestId(root, 'decision-owner'))).toBe('Not named');
    });

    it('names an outside owner by email', () => {
      const root = render(decision({ owner: undefined, owner_email: 'someone@external.com' }));
      expect(text(byTestId(root, 'decision-owner'))).toBe('someone@external.com');
    });

    it('shows "Last changed" only when it differs from when it was recorded', () => {
      let root = render();
      expect(byTestId(root, 'decision-updated')).toBeNull();

      fixture.destroy();
      root = render(decision({ updated_at: '2026-02-01T00:00:00Z' }));
      expect(byTestId(root, 'decision-updated')).not.toBeNull();
    });

    it('says the decision cannot be opened when loading fails', () => {
      decisionService.getDecision.and.returnValue(throwError(() => new HttpErrorResponse({ status: 404 })));
      const root = render(null);

      expect(byTestId(root, 'decision-not-found')).not.toBeNull();
      expect(byTestId(root, 'decision-read-view')).toBeNull();
      expect(byTestId(root, 'edit-decision-button')).toBeNull();
    });

    it('says the decision cannot be opened for an id that is not a number', () => {
      params$.next(convertToParamMap({ tenant: 'example.org', id: 'abc' }));
      const root = render();

      expect(byTestId(root, 'decision-not-found')).not.toBeNull();
      expect(decisionService.getDecision).not.toHaveBeenCalled();
    });

    it('follows a link to another decision on the same page', () => {
      render();
      decisionService.getDecision.and.returnValue(of(decision({ id: 57, display_id: 'FZV-057', title: 'Newer' })));

      params$.next(convertToParamMap({ tenant: 'example.org', id: '57' }));
      fixture.detectChanges();

      expect(decisionService.getDecision).toHaveBeenCalledWith(57);
      expect(text(byTestId(fixture.nativeElement, 'decision-title'))).toBe('Newer');
    });

    it('ignores the answer for a decision the page has already moved away from', () => {
      const first = new Subject<Decision>();
      const second = new Subject<Decision>();
      decisionService.getDecision.and.returnValues(first.asObservable(), second.asObservable());
      fixture = TestBed.createComponent(DecisionViewComponent);
      component = fixture.componentInstance;
      fixture.detectChanges();

      params$.next(convertToParamMap({ tenant: 'example.org', id: '57' }));
      second.next(decision({ id: 57, display_id: 'FZV-057', title: 'Newer' }));
      first.next(decision());
      fixture.detectChanges();

      expect(component.decision?.id).toBe(57);
      expect(text(byTestId(fixture.nativeElement, 'decision-title'))).toBe('Newer');
    });

    it('shows stored text as people wrote it: entities decoded, nothing parsed as markup', () => {
      const root = render(decision({
        title: 'R&amp;D 5 &lt; 6',
        context: 'Fish &amp; chips &lt;b&gt;not bold&lt;/b&gt;',
        outgoing_relationships: [relationship({ counterpart: { id: 40, display_id: 'FZV-040', title: 'Q&amp;A', status: 'accepted' } as any,
                                                notes: '<b>A</b> &amp; B' })]
      }));

      expect(text(byTestId(root, 'decision-title'))).toBe('R&D 5 < 6');
      const context = byTestId(root, 'section-context')!;
      expect(text(context)).toContain('Fish & chips <b>not bold</b>');
      expect(context.querySelector('b')).toBeNull();
      expect(text(byTestId(root, 'linked-decisions'))).toContain('Q&A');
      // Notes are stored as typed: shown exactly as typed, never as markup
      expect(text(byTestId(root, 'linked-decisions'))).toContain('<b>A</b> &amp; B');
      expect(byTestId(root, 'linked-decisions')!.querySelector('b')).toBeNull();
    });
  });

  describe('the three sections', () => {
    function headings(root: HTMLElement): string[] {
      return Array.from(root.querySelectorAll('.document-section h2')).map((h) => text(h));
    }

    it('uses the General headings by default', () => {
      const root = render();
      expect(headings(root)).toEqual(['Context', 'Decision', 'Consequences']);
      expect(paragraphs(root, 'context')).toEqual(['Need stronger auditability']);
    });

    it('uses the organisation template headings', () => {
      templateService.getTenantTemplate.and.returnValue(of(governanceTenantTemplate()));
      const root = render();

      expect(headings(root)).toEqual([
        'Matter and background', 'Decision and reasons', 'Alternatives, interests and implications'
      ]);
    });

    it('keeps the General headings when the template cannot be loaded', () => {
      templateService.getTenantTemplate.and.returnValue(throwError(() => new HttpErrorResponse({ status: 500 })));
      const root = render();

      expect(headings(root)).toEqual(['Context', 'Decision', 'Consequences']);
      expect(byTestId(root, 'decision-read-view')).not.toBeNull();
    });

    it('does not ask a master account for the template', () => {
      authState.isMasterAccount = true;
      render();
      expect(templateService.getTenantTemplate).not.toHaveBeenCalled();
    });

    it('splits the text into paragraphs at blank lines and keeps single line breaks', () => {
      const root = render(decision({
        context: 'First paragraph\nstill the first\n\nSecond paragraph\r\n\r\n\r\nThird paragraph\n  \nFourth'
      }));

      expect(paragraphs(root, 'context')).toEqual([
        'First paragraph<br>still the first', 'Second paragraph', 'Third paragraph', 'Fourth'
      ]);
    });

    it('shows the stored formatting, and only the formatting the server allows', () => {
      const root = render(decision({
        context: '<p>We chose <b>PostgreSQL</b>, see <a href="https://www.postgresql.org/docs/">the manual</a>.</p>'
          + '<ul><li>Run <code>make migrate</code></li><li>Then <i>restart</i></li></ul>'
          + '<pre>psql -c "select 1"</pre>'
          + '&lt;script&gt;alert(1)&lt;/script&gt;<a href="javascript:alert(1)">bad link</a>'
      }));
      const context = byTestId(root, 'section-context')!;

      expect(context.querySelector('b')?.textContent).toBe('PostgreSQL');
      expect(Array.from(context.querySelectorAll('li')).map((li) => text(li))).toEqual(['Run make migrate', 'Then restart']);
      expect(context.querySelector('li code')?.textContent).toBe('make migrate');
      expect(context.querySelector('pre')?.textContent).toBe('psql -c "select 1"');
      const links = context.querySelectorAll('a');
      expect(links.length).toBe(1);
      expect(links[0].getAttribute('href')).toBe('https://www.postgresql.org/docs/');
      expect(links[0].getAttribute('rel')).toBe('noopener noreferrer nofollow');
      expect(links[0].getAttribute('target')).toBe('_blank');
      expect(context.querySelector('script')).toBeNull();
      expect(text(context)).toContain('<script>alert(1)</script>bad link');
    });

    it('keeps the title as plain text', () => {
      const root = render(decision({ title: 'Use &lt;b&gt;tags&lt;/b&gt;' }));
      expect(text(byTestId(root, 'decision-title'))).toBe('Use <b>tags</b>');
      expect(byTestId(root, 'decision-title')!.querySelector('b')).toBeNull();
    });

    it('says "Nothing written yet." for an empty section', () => {
      const root = render(decision({ consequences: '', decision: '   \n\n ' }));

      expect(text(byTestId(root, 'section-consequences')!.querySelector('p'))).toBe('Nothing written yet.');
      expect(byTestId(root, 'section-consequences')!.querySelectorAll('p').length).toBe(1);
      expect(text(byTestId(root, 'section-decision')!.querySelector('p'))).toBe('Nothing written yet.');
    });
  });

  describe('actions', () => {
    it('links Edit to the edit form', () => {
      const root = render();
      const edit = byTestId(root, 'edit-decision-button') as HTMLAnchorElement;
      expect(edit.getAttribute('href')).toBe('/example.org/decision/56/edit');
      // The form knows it was opened from here, so Save and Cancel go back one step
      const link = fixture.debugElement.query(By.css('[data-testid="edit-decision-button"]')).injector.get(RouterLink);
      expect(link.state).toEqual({ fromView: true });
    });

    it('says "Changes saved" when the form left that message, and only for this decision', () => {
      TestBed.inject(DecisionPageMessageService).set(56, 'Changes saved');
      render();
      expect((component as any).snackBar.open).toHaveBeenCalledWith('Changes saved', 'Close', jasmine.anything());
      fixture.detectChanges();
      expect(document.activeElement).toBe(byTestId(fixture.nativeElement, 'decision-title'));

      fixture.destroy();
      (component as any).snackBar.open.calls.reset();
      TestBed.inject(DecisionPageMessageService).set(99, 'Changes saved');
      render();
      expect((component as any).snackBar.open).not.toHaveBeenCalled();
    });

    it('offers Change status when the server allows it', () => {
      const root = render();
      expect(byTestId(root, 'change-status-button')).not.toBeNull();
      expect(byTestId(root, 'change-status-reason')).toBeNull();
    });

    it('shows the server\'s reason instead of Change status when the person may not change it', () => {
      const refusal = 'You cannot change the status of FZV-056: in this organisation only admins and stewards may. Ask one of them.';
      const root = render(decision({
        status: 'proposed',
        status_rules: rules({ status: 'proposed', can_change_status: false, allowed_statuses: [],
          cannot_change_status_reason: refusal, settings: settings('stewards') })
      }));

      expect(byTestId(root, 'change-status-button')).toBeNull();
      expect(text(byTestId(root, 'change-status-reason'))).toBe(refusal);
    });

    it('opens the status dialog and shows the decision as changed', () => {
      const root = render();
      const changed = decision({ status: 'archived', status_rules: rules({ status: 'archived' }) });
      const open = spyOn((component as any).dialog, 'open').and.returnValue(
        { afterClosed: () => of({ decision: changed, message: 'FZV-056 is now archived' }) } as any);
      decisionService.getDecision.and.returnValue(of(changed));

      (byTestId(root, 'change-status-button') as HTMLButtonElement).click();
      fixture.detectChanges();

      expect(open.calls.mostRecent().args[0]).toBe(StatusChangeDialogComponent);
      const data = (open.calls.mostRecent().args[1] as any).data;
      expect(data.mode).toBe('change');
      expect(data.decision.id).toBe(56);
      expect((component as any).snackBar.open).toHaveBeenCalledWith('FZV-056 is now archived', 'Close', jasmine.anything());
      // Read again, so the new history entry shows
      expect(decisionService.getDecision).toHaveBeenCalledTimes(2);
      expect(text(byTestId(root, 'decision-status'))).toContain('Archived');
    });

    it('changes nothing when the status dialog is cancelled, and reads the rules again', () => {
      const root = render();
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(undefined) } as any);

      (byTestId(root, 'change-status-button') as HTMLButtonElement).click();
      fixture.detectChanges();

      expect(decisionService.getDecision).toHaveBeenCalledTimes(2);
      expect((component as any).snackBar.open).not.toHaveBeenCalled();
      expect(text(byTestId(root, 'decision-status'))).toContain('Accepted');
    });

    it('stops offering Change status when the dialog closed after a refusal and the rules changed', () => {
      const root = render();
      const refusal = 'You cannot change the status of FZV-056: in this organisation only admins and stewards may. Ask one of them.';
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(undefined) } as any);
      decisionService.getDecision.and.returnValue(of(decision({ status_rules: rules({
        can_change_status: false, allowed_statuses: [], cannot_change_status_reason: refusal }) })));

      (byTestId(root, 'change-status-button') as HTMLButtonElement).click();
      fixture.detectChanges();

      expect(byTestId(root, 'change-status-button')).toBeNull();
      expect(text(byTestId(root, 'change-status-reason'))).toBe(refusal);
    });

    it('moves focus to the heading after the status changed', fakeAsync(() => {
      const root = render();
      const changed = decision({ status: 'archived', status_rules: rules({ status: 'archived' }) });
      spyOn((component as any).dialog, 'open').and.returnValue(
        { afterClosed: () => of({ decision: changed, message: 'FZV-056 is now archived' }) } as any);
      decisionService.getDecision.and.returnValue(of(changed));
      (byTestId(root, 'change-status-button') as HTMLButtonElement).focus();

      (byTestId(root, 'change-status-button') as HTMLButtonElement).click();
      fixture.detectChanges();
      tick();

      expect(document.activeElement).toBe(byTestId(root, 'decision-title'));
    }));

    it('offers Supersede and Delete under More actions', () => {
      const root = render();
      const overlay = openMenu(root);

      expect(byTestId(overlay, 'supersede-menu-item')).not.toBeNull();
      expect(byTestId(overlay, 'delete-decision-button')).not.toBeNull();
    });

    it('starts a new decision that supersedes this one', () => {
      const root = render();
      const overlay = openMenu(root);

      (byTestId(overlay, 'supersede-menu-item') as HTMLButtonElement).click();

      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.org', 'decision', 'new'], { queryParams: { supersedes: 56 } });
    });

    it('leaves Delete out for someone who may not delete', () => {
      authState.canDeleteDecisions = false;
      const root = render();
      const overlay = openMenu(root);

      expect(byTestId(overlay, 'supersede-menu-item')).not.toBeNull();
      expect(byTestId(overlay, 'delete-decision-button')).toBeNull();
    });

    it('leaves out the menu when there is nothing in it', () => {
      authState.canDeleteDecisions = false;
      const root = render(decision({ status_rules: rules({ can_supersede: false }) }));
      expect(byTestId(root, 'more-actions-button')).toBeNull();
    });

    it('deletes after confirming and goes to the list', () => {
      const root = render();
      decisionService.deleteDecision.and.returnValue(of(undefined as any));
      const overlay = openMenu(root);
      const open = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(true) } as any);

      (byTestId(overlay, 'delete-decision-button') as HTMLButtonElement).click();

      expect(open.calls.mostRecent().args[0]).toBe(ConfirmDialogComponent);
      const data = (open.calls.mostRecent().args[1] as any).data;
      expect(data.title).toBe('Delete FZV-056?');
      expect(data.message).toContain('permanently erased after 30 days');
      expect(data.message).toContain('no restore option');
      expect(data.message).not.toContain('cannot be undone');
      expect(decisionService.deleteDecision).toHaveBeenCalledWith(56);
      expect(router.navigate).toHaveBeenCalledWith(['/', 'example.org']);
    });

    it('deletes nothing when the confirm is cancelled', () => {
      render();
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(false) } as any);

      component.confirmDelete();

      expect(decisionService.deleteDecision).not.toHaveBeenCalled();
      expect(router.navigate).not.toHaveBeenCalled();
    });

    it('shows the server\'s message when a delete is refused with one', () => {
      render();
      decisionService.deleteDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 429, error: { error: 'Deletion rate limited', message: 'Your deletion privileges have been temporarily suspended.' } })));
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(true) } as any);

      component.confirmDelete();

      expect((component as any).snackBar.open).toHaveBeenCalledWith(
        'Your deletion privileges have been temporarily suspended.', 'Close', jasmine.anything());
    });

    it('stays on the page and says why when the delete fails', () => {
      render();
      decisionService.deleteDecision.and.returnValue(throwError(() => new HttpErrorResponse({
        status: 403, error: { error: 'Only admins may delete decisions.' } })));
      spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(true) } as any);

      component.confirmDelete();

      expect(router.navigate).not.toHaveBeenCalled();
      expect((component as any).snackBar.open).toHaveBeenCalledWith('Only admins may delete decisions.', 'Close', jasmine.anything());
    });

    it('gives a master account the read-only notice and no actions', () => {
      authState.isMasterAccount = true;
      authState.canDeleteDecisions = false;
      const root = render(decision({ status_rules: supersededRules({ can_undo_supersede: false }), status: 'superseded' }));

      expect(byTestId(root, 'read-only-notice')).not.toBeNull();
      expect(byTestId(root, 'edit-decision-button')).toBeNull();
      expect(byTestId(root, 'change-status-button')).toBeNull();
      expect(byTestId(root, 'more-actions-button')).toBeNull();
      expect(byTestId(root, 'undo-supersede-button')).toBeNull();
      expect(byTestId(root, 'undo-supersede-who')).toBeNull();
    });
  });

  describe('supersede', () => {
    it('says what replaced it, links to it and offers Undo without repeating "Remove that link"', () => {
      const root = render(decision({ status: 'superseded', status_rules: supersededRules() }));

      expect(text(byTestId(root, 'decision-status'))).toContain('Superseded');
      const line = byTestId(root, 'superseded-line')!;
      expect(text(line)).toContain('FZV-057');
      expect(text(line)).toContain('Newer');
      const link = byTestId(root, 'superseded-by-link') as HTMLAnchorElement;
      expect(link.getAttribute('href')).toBe('/example.org/decision/57');
      expect(byTestId(root, 'undo-supersede-button')).not.toBeNull();
      expect(byTestId(root, 'undo-supersede-who')).toBeNull();
      // The replacement notice says what to do; the status reason is not repeated
      expect(byTestId(root, 'change-status-reason')).toBeNull();
      expect(root.textContent).not.toContain('Remove that link');
    });

    it('links every decision that supersedes it', () => {
      const root = render(decision({ status: 'superseded', status_rules: supersededRules({
        superseded_by: [
          { id: 57, display_id: 'FZV-057', title: 'Newer', relationship_id: 9 },
          { id: 58, display_id: 'FZV-058', title: 'Newest', relationship_id: 10 }
        ]
      }) }));

      expect(allByTestId(root, 'superseded-by-link').map((a) => a.getAttribute('href')))
        .toEqual(['/example.org/decision/57', '/example.org/decision/58']);
    });

    it('says who can undo when this person cannot (stewards)', () => {
      const root = render(decision({ status: 'superseded',
        status_rules: supersededRules({ can_undo_supersede: false, settings: settings('stewards') }) }));

      expect(byTestId(root, 'undo-supersede-button')).toBeNull();
      expect(text(byTestId(root, 'undo-supersede-who')))
        .toBe('Only an admin or a steward can undo this by removing the link from FZV-057.');
      expect(root.textContent).not.toContain('Remove that link');
    });

    it('names the owner too under owner and stewards', () => {
      const root = render(decision({ status: 'superseded',
        status_rules: supersededRules({ can_undo_supersede: false, settings: settings('owner_and_stewards') }) }));

      expect(text(byTestId(root, 'undo-supersede-who')))
        .toContain("Only this decision's owner, an admin or a steward can undo this");
    });

    it('names the action "Undo the replacement" and says what replaced it', () => {
      const root = render(decision({ status: 'superseded', status_rules: supersededRules() }));

      expect(text(byTestId(root, 'undo-supersede-button'))).toContain('Undo the replacement');
      expect(text(byTestId(root, 'superseded-line'))).toContain('Replaced by FZV-057');
    });

    it('moves focus to the heading after Undo', fakeAsync(() => {
      const root = render(decision({ status: 'superseded', status_rules: supersededRules() }));
      const restored = decision();
      spyOn((component as any).dialog, 'open').and.returnValue(
        { afterClosed: () => of({ decision: restored, message: 'Undone' }) } as any);
      decisionService.getDecision.and.returnValue(of(restored));

      (byTestId(root, 'undo-supersede-button') as HTMLButtonElement).click();
      fixture.detectChanges();
      tick();

      expect(document.activeElement).toBe(byTestId(root, 'decision-title'));
    }));

    it('opens the undo dialog from Undo and shows the restored decision', () => {
      const root = render(decision({ status: 'superseded', status_rules: supersededRules() }));
      const restored = decision();
      const open = spyOn((component as any).dialog, 'open').and.returnValue(
        { afterClosed: () => of({ decision: restored, message: 'Supersede undone' }) } as any);
      decisionService.getDecision.and.returnValue(of(restored));

      (byTestId(root, 'undo-supersede-button') as HTMLButtonElement).click();
      fixture.detectChanges();

      expect(open.calls.mostRecent().args[0]).toBe(StatusChangeDialogComponent);
      expect((open.calls.mostRecent().args[1] as any).data.mode).toBe('undo');
      expect(byTestId(root, 'superseded-line')).toBeNull();
      expect(text(byTestId(root, 'decision-status'))).toContain('Accepted');
    });

    it('does not offer Replace when the server refuses it (already replaced)', () => {
      const root = render(decision({ status: 'superseded', status_rules: supersededRules() }));
      const overlay = openMenu(root);

      expect(byTestId(overlay, 'supersede-menu-item')).toBeNull();
      expect(byTestId(overlay, 'delete-decision-button')).not.toBeNull();
    });

    it('follows the server, not the status: Replace on a superseded record the server allows it for', () => {
      const root = render(decision({ status: 'superseded', status_rules: rules({
        status: 'superseded', can_change_status: true, allowed_statuses: ['proposed', 'accepted', 'archived'],
        superseded_without_link: true, can_supersede: true }) }));
      const overlay = openMenu(root);

      expect(text(byTestId(overlay, 'supersede-menu-item'))).toContain('Replace with a new decision');
    });

    it('shows a superseded record without a link, with Change status available', () => {
      const root = render(decision({ status: 'superseded', status_rules: rules({
        status: 'superseded',
        can_change_status: true,
        allowed_statuses: ['proposed', 'accepted', 'archived'],
        superseded_without_link: true
      }) }));

      expect(text(byTestId(root, 'decision-status'))).toContain('Superseded');
      expect(byTestId(root, 'superseded-line')).toBeNull();
      expect(byTestId(root, 'superseded-by-link')).toBeNull();
      expect(byTestId(root, 'undo-supersede-button')).toBeNull();
      expect(byTestId(root, 'superseded-without-link')).not.toBeNull();
      expect(byTestId(root, 'change-status-button')).not.toBeNull();
    });

    it('on the replacing decision, links back to the decision it replaces', () => {
      const root = render(decision({
        id: 57, display_id: 'FZV-057', title: 'Newer',
        outgoing_relationships: [relationship({
          id: 9, relationship_type: 'supersedes', label: 'Supersedes',
          counterpart: { id: 56, display_id: 'FZV-056', title: 'Use event sourcing', status: 'superseded' } as any
        })]
      }));

      const line = byTestId(root, 'supersedes-line')!;
      expect(text(line)).toContain('Replaces FZV-056');
      expect(text(line)).toContain('Use event sourcing');
      expect(byTestId(line, 'supersedes-link')!.getAttribute('href')).toBe('/example.org/decision/56');
      expect(byTestId(root, 'superseded-line')).toBeNull();
    });

    it('shows no supersedes line for other kinds of link', () => {
      const root = render(decision({ outgoing_relationships: [relationship({})] }));
      expect(byTestId(root, 'supersedes-line')).toBeNull();
    });
  });

  describe('locked text', () => {
    it('shows the lock notice and keeps Supersede out of the menu (the notice offers it)', () => {
      const root = render(decision({ status_rules: rules({ text_locked: true, text_locked_reason: LOCKED }) }));

      expect(text(byTestId(root, 'text-lock-reason'))).toBe(LOCKED);
      expect(byTestId(root, 'lock-supersede-button')).not.toBeNull();
      const overlay = openMenu(root);
      expect(byTestId(overlay, 'supersede-menu-item')).toBeNull();
      expect(byTestId(overlay, 'delete-decision-button')).not.toBeNull();
    });

    it('Reopen opens the status dialog with Proposed chosen', () => {
      const root = render(decision({ status_rules: rules({ text_locked: true, text_locked_reason: LOCKED }) }));
      const open = spyOn((component as any).dialog, 'open').and.returnValue({ afterClosed: () => of(undefined) } as any);

      (byTestId(root, 'lock-reopen-button') as HTMLButtonElement).click();

      expect(open.calls.mostRecent().args[0]).toBe(StatusChangeDialogComponent);
      expect((open.calls.mostRecent().args[1] as any).data).toEqual(jasmine.objectContaining({ mode: 'change', preset: 'proposed' }));
    });

    it('shows no lock notice when the text is not locked', () => {
      const root = render();
      expect(byTestId(root, 'text-lock-notice')).toBeNull();
    });
  });

  describe('linked decisions', () => {
    it('lists outgoing and incoming links with their labels and links', () => {
      const root = render(decision({
        outgoing_relationships: [relationship({ notes: 'Shares the event store' })],
        incoming_relationships: [relationship({
          id: 2, direction: 'incoming', relationship_type: 'depends_on', label: 'Depended on by',
          counterpart: { id: 60, display_id: 'FZV-060', title: 'Reporting service', status: 'proposed' } as any
        })]
      }));

      const items = allByTestId(root, 'relationship-item');
      expect(items.length).toBe(2);
      expect(text(items[0].querySelector('.link-label'))).toBe('Relates to');
      expect(text(items[0].querySelector('.link-id'))).toBe('FZV-040');
      expect(text(items[0].querySelector('a'))).toContain('Older one');
      expect(items[0].querySelector('a')!.getAttribute('href')).toBe('/example.org/decision/40');
      expect(text(items[0].querySelector('.link-notes'))).toBe('Shares the event store');
      expect(text(items[1].querySelector('.link-label'))).toBe('Depended on by');
      expect(items[1].querySelector('a')!.getAttribute('href')).toBe('/example.org/decision/60');
    });

    it('says "None" when nothing is linked', () => {
      const root = render();
      expect(allByTestId(root, 'relationship-item').length).toBe(0);
      expect(text(byTestId(root, 'linked-decisions'))).toContain('None');
    });

    it('gives the history count to screen readers as words, not as an aria-label on a plain span', () => {
      const root = render(decision({ history: [1, 2].map((id) => ({ id, event_type: 'created', status: 'proposed', new_status: 'proposed', title: 'T', changed_at: '2026-01-01T10:00:00Z' }) as any) }));
      const count = root.querySelector('.count') as HTMLElement;
      expect(count.getAttribute('aria-label')).toBeNull();
      expect(text(count)).toBe('2 entries');
      expect(text(count.querySelector('.visually-hidden')!)).toBe('entries');
    });

    it('lists spaces when there are any', () => {
      const root = render(decision({ spaces: [{ id: 10, name: 'Platform' } as any] }));
      expect(text(byTestId(root, 'decision-spaces'))).toContain('Platform');
    });
  });

  describe('comments', () => {
    it('come after the three sections in the main column, not in the side column', () => {
      const root = render(decision({
        comment_count: 1,
        comments: [{ id: 3, decision_id: 56, body: 'Agreed', author: 'Rosa Lindqvist', user_id: 7, channel: 'web',
                     created_at: '2026-12-03T09:30:00Z', can_delete: false }]
      }));
      const documentColumn = byTestId(root, 'decision-document')!;
      const comments = byTestId(documentColumn, 'decision-comments')!;
      expect(comments).not.toBeNull();
      expect(root.querySelector('aside [data-testid="decision-comments"]')).toBeNull();
      const sections = documentColumn.querySelectorAll('.document-section');
      expect(sections[sections.length - 1].compareDocumentPosition(comments) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(text(byTestId(root, 'comments-count'))).toBe('1');
      expect(text(byTestId(root, 'comment-author'))).toBe('Rosa Lindqvist');
    });

    it('the headings run in order: the title, the sections, then Comments', () => {
      const root = render(decision({ comments: [] }));
      const comments = byTestId(root, 'decision-comments')!;
      expect(comments.querySelector('h2')!.textContent!.trim()).toBe('Comments');
      expect(text(byTestId(root, 'comments-empty'))).toBe('No comments yet.');
    });

    it('a super admin gets no comment box', () => {
      authState.isMasterAccount = true;
      const root = render(decision({ comments: [] }));
      expect(byTestId(root, 'comment-form')).toBeNull();
    });

    it('keeps the list and the count when a comment is added', () => {
      render(decision({ comments: [], comment_count: 0 }));
      const added = { id: 9, decision_id: 56, body: 'x', author: 'Me', user_id: 3, channel: 'web' as const,
                      created_at: '2026-12-03T09:30:00Z', can_delete: true };
      component.onCommentsChange([added]);
      expect(component.decision!.comments!.length).toBe(1);
      expect(component.decision!.comment_count).toBe(1);
    });
  });
});
