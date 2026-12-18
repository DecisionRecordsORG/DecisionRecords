import { ComponentFixture, TestBed, fakeAsync, flush, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting, HttpTestingController } from '@angular/common/http/testing';
import { provideRouter } from '@angular/router';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { DecisionListComponent } from './decision-list.component';
import { DecisionService } from '../../services/decision.service';
import { AuthService } from '../../services/auth.service';
import { Decision, Space } from '../../models/decision.model';
import { tenantTemplate } from '../../services/decision-template.testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of } from 'rxjs';
import { NewSpaceDialogComponent } from '../shared/new-space-dialog.component';

describe('DecisionListComponent', () => {
  let component: DecisionListComponent;
  let fixture: ComponentFixture<DecisionListComponent>;
  let httpMock: HttpTestingController;

  const mockDecisions: Decision[] = [
    {
      id: 1,
      title: 'Use Angular for Frontend',
      context: 'We need a frontend framework',
      decision: 'Use Angular with Material design',
      status: 'accepted',
      consequences: 'Team needs Angular training',
      created_at: '2024-01-01T00:00:00Z',
      updated_at: '2024-01-02T00:00:00Z',
      domain: 'example.com'
    },
    {
      id: 2,
      title: 'Use PostgreSQL',
      context: 'Database selection needed',
      decision: 'Use PostgreSQL for data storage',
      status: 'proposed',
      consequences: 'Need to set up replication',
      created_at: '2024-01-03T00:00:00Z',
      updated_at: '2024-01-03T00:00:00Z',
      domain: 'example.com'
    },
    {
      id: 3,
      title: 'Deprecated API',
      context: 'Old API needs replacement',
      decision: 'Deprecate v1 API',
      status: 'archived',
      consequences: 'Clients need migration',
      created_at: '2024-01-04T00:00:00Z',
      updated_at: '2024-01-05T00:00:00Z',
      domain: 'example.com'
    }
  ];

  const mockUser = {
    id: 1,
    email: 'test@example.com',
    name: 'Test User',
    sso_domain: 'example.com',
    is_admin: false,
    created_at: '2024-01-01T00:00:00Z',
    last_login: '2024-01-01T00:00:00Z'
  };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [DecisionListComponent, NoopAnimationsModule],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        DecisionService,
        AuthService
      ]
    }).compileComponents();

    fixture = TestBed.createComponent(DecisionListComponent);
    component = fixture.componentInstance;
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => {
    httpMock.verify();
  });

  /**
   * Answer everything the page asks for when it opens: who is signed in, the
   * decisions, the spaces for the space filter, and the tenant's decision
   * template. The verify() above fails a spec that leaves any of them open,
   * so a new request added to the page has to be answered here.
   */
  function loadPage(decisions: Decision[], spaces: Space[] = [], user: object = mockUser): void {
    httpMock.expectOne('/api/user/me').flush(user);
    fixture.detectChanges();
    httpMock.expectOne('/api/decisions').flush(decisions);
    httpMock.expectOne('/api/spaces').flush(spaces);
    httpMock.expectOne('/api/tenant/decision-template').flush(tenantTemplate());
  }

  it('should create', () => {
    loadPage(mockDecisions);

    expect(component).toBeTruthy();
  });

  it('should load decisions on init', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    expect(component.decisions.length).toBe(3);
    expect(component.filteredDecisions.length).toBe(3);
    expect(component.isLoading).toBeFalse();
  }));

  it('should filter decisions by search term', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    component.searchTerm = 'Angular';
    component.filterDecisions();

    expect(component.filteredDecisions.length).toBe(1);
    expect(component.filteredDecisions[0].title).toBe('Use Angular for Frontend');
  }));

  it('should filter decisions by status', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    component.filterByStatus('accepted');

    expect(component.statusFilter).toBe('accepted');
    expect(component.filteredDecisions.length).toBe(1);
    expect(component.filteredDecisions[0].status).toBe('accepted');
  }));

  it('should clear status filter when empty string passed', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    component.filterByStatus('accepted');
    expect(component.filteredDecisions.length).toBe(1);

    component.filterByStatus('');
    expect(component.filteredDecisions.length).toBe(3);
  }));

  it('should combine search and status filters', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    component.searchTerm = 'Use';
    component.statusFilter = 'proposed';
    component.filterDecisions();

    expect(component.filteredDecisions.length).toBe(1);
    expect(component.filteredDecisions[0].title).toBe('Use PostgreSQL');
  }));

  it('should search in context field', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    component.searchTerm = 'framework';
    component.filterDecisions();

    expect(component.filteredDecisions.length).toBe(1);
    expect(component.filteredDecisions[0].title).toBe('Use Angular for Frontend');
  }));

  it('should search case-insensitively', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    component.searchTerm = 'ANGULAR';
    component.filterDecisions();

    expect(component.filteredDecisions.length).toBe(1);
  }));

  it('should show empty state when no decisions', fakeAsync(() => {
    loadPage([]);
    tick();

    expect(component.decisions.length).toBe(0);
    expect(component.filteredDecisions.length).toBe(0);
  }));

  it('labels the create buttons in sentence case', fakeAsync(() => {
    loadPage([]);
    tick();
    fixture.detectChanges();

    const root: HTMLElement = fixture.nativeElement;
    const newButton = root.querySelector('[data-testid="new-decision-button"]');
    if (newButton) {
      expect(newButton.textContent).toContain('New decision');
    }
    const first = root.querySelector('.create-btn');
    if (first) {
      expect(first.textContent).toContain('Create your first decision');
    }
    expect(root.textContent).not.toContain('New Decision');
    expect(root.textContent).not.toContain('Create Your First Decision');
  }));

  it('finds "R&D" in a title stored as "R&amp;D"', fakeAsync(() => {
    loadPage([{ ...mockDecisions[0], title: 'R&amp;D budget' }]);
    tick();
    component.searchTerm = 'r&d';
    component.filterDecisions();
    expect(component.filteredDecisions.length).toBe(1);
  }));

  it('shows the preview as plain text, without the stored tags', fakeAsync(() => {
    loadPage([{ ...mockDecisions[0], context: '<p>We chose <b>Postgres</b> &amp; <code>psql</code></p><ul><li>one</li></ul>' }]);
    tick();
    fixture.detectChanges();
    const preview = fixture.nativeElement.querySelector('[data-testid="decision-card-preview"]') as HTMLElement;
    expect(preview.querySelector('b, code, li')).toBeNull();
    expect(preview.textContent!.replace(/\s+/g, ' ').trim()).toBe('We chose Postgres & psql one');
  }));

  it('searches the words of formatted text, not its tags', fakeAsync(() => {
    loadPage([{ ...mockDecisions[0], title: 'Plain', context: 'Use <b>bold</b>ly', decision: '' }]);
    tick();
    component.searchTerm = 'boldly';
    component.filterDecisions();
    expect(component.filteredDecisions.length).toBe(1);
    component.searchTerm = '<b>';
    component.filterDecisions();
    expect(component.filteredDecisions.length).toBe(0);
  }));

  it('should show empty filtered state when no matches', fakeAsync(() => {
    loadPage(mockDecisions);
    tick();

    component.searchTerm = 'nonexistent';
    component.filterDecisions();

    expect(component.filteredDecisions.length).toBe(0);
  }));

  describe('toolbar', () => {
    const typed: Decision[] = [
      { ...mockDecisions[0], decision_type: 'Security', created_by: { id: 1, email: 'test@example.com', name: 'Test User' } as any },
      { ...mockDecisions[1], decision_type: 'Architecture', created_by: { id: 2, email: 'other@example.com', name: 'Other' } as any },
      { ...mockDecisions[2] }
    ];

    function toolbar(): HTMLElement {
      fixture.detectChanges();
      return fixture.nativeElement.querySelector('[data-testid="decision-list-toolbar"]');
    }

    function cardCount(): number {
      fixture.detectChanges();
      return fixture.nativeElement.querySelectorAll('.decision-card').length;
    }

    it('shows one toolbar with search, the status segments and the count, and no filter card', fakeAsync(() => {
      loadPage(typed);
      tick();
      const bar = toolbar();

      expect(bar).toBeTruthy();
      expect(fixture.nativeElement.querySelector('.filter-card')).toBeNull();
      expect(bar.querySelector('[data-testid="decision-search"]')?.getAttribute('aria-label')).toBe('Search decisions');
      const segments = Array.from(bar.querySelectorAll('[data-testid="status-filter"] button')).map(b => (b.textContent || '').trim());
      expect(segments).toEqual(['All', 'Proposed', 'Accepted', 'Archived', 'Superseded']);
      expect(bar.querySelector('[data-testid="status-filter"]')?.getAttribute('role')).toBe('radiogroup');
      expect((bar.querySelector('[data-testid="decision-count"]')?.textContent || '').replace(/\s+/g, ' ').trim()).toBe('3 decisions');
      expect(bar.querySelector('[data-testid="clear-filters"]')).toBeNull();
    }));

    it('filters by status from a segment and marks the chosen one', fakeAsync(() => {
      loadPage(typed);
      tick();
      const accepted = toolbar().querySelector('[data-testid="status-filter-accepted"] button') as HTMLButtonElement;

      accepted.click();

      expect(component.statusFilter).toBe('accepted');
      expect(cardCount()).toBe(1);
      expect(accepted.getAttribute('aria-checked')).toBe('true');
      expect((toolbar().querySelector('[data-testid="decision-count"]')?.textContent || '').replace(/\s+/g, ' ').trim()).toBe('1 of 3 decisions');
    }));

    it('filters to my decisions with the toggle and reports it as pressed', fakeAsync(() => {
      loadPage(typed);
      tick();
      const mine = toolbar().querySelector('[data-testid="my-decisions-filter"] button') as HTMLButtonElement;

      mine.click();

      expect(component.showMyDecisionsOnly).toBeTrue();
      expect(cardCount()).toBe(1);
      expect(mine.getAttribute('aria-pressed')).toBe('true');
    }));

    it('filters by type, including decisions with no type, and shows the chosen value on the button', fakeAsync(() => {
      loadPage(typed);
      tick();

      component.setTypeFilter('Architecture');
      expect(component.filteredDecisions.map(d => d.id)).toEqual([2]);
      expect(component.typeFilterLabel).toBe('Architecture');
      expect(toolbar().querySelector('[data-testid="type-filter"]')?.classList).toContain('active');

      component.setTypeFilter(component.noTypeFilter);
      expect(component.filteredDecisions.map(d => d.id)).toEqual([3]);
      expect(component.typeFilterLabel).toBe('No type');

      component.setTypeFilter(null);
      expect(component.filteredDecisions.length).toBe(3);
      expect(component.typeFilterLabel).toBe('All');
    }));

    it('counts active filters for the phone Filters button, leaving the search out', fakeAsync(() => {
      loadPage(typed);
      tick();

      component.searchTerm = 'Use';
      component.filterDecisions();
      expect(component.activeFilterCount).toBe(0);

      component.filterByStatus('proposed');
      component.toggleMyDecisions();
      component.setTypeFilter('Security');
      expect(component.activeFilterCount).toBe(3);
      fixture.detectChanges();
      const toggle = fixture.nativeElement.querySelector('[data-testid="filters-toggle"]') as HTMLButtonElement;
      expect(toggle.getAttribute('aria-label')).toBe('Filters, 3 active');
      expect(toggle.getAttribute('aria-expanded')).toBe('false');
      toggle.click();
      fixture.detectChanges();
      expect(toggle.getAttribute('aria-expanded')).toBe('true');
    }));

    it('clears every filter and the search in one action', fakeAsync(() => {
      loadPage(typed);
      tick();
      component.searchTerm = 'zzz';
      component.filterByStatus('accepted');
      component.toggleMyDecisions();
      component.setTypeFilter('Security');
      expect(cardCount()).toBe(0);

      (toolbar().querySelector('[data-testid="clear-filters"]') as HTMLButtonElement).click();

      expect(component.hasActiveFilters()).toBeFalse();
      expect(cardCount()).toBe(3);
      expect(toolbar().querySelector('[data-testid="clear-filters"]')).toBeNull();
    }));

    it('shows the no-results state for any filter, echoing the search, never the first-use state', fakeAsync(() => {
      loadPage(typed);
      tick();

      component.toggleMyDecisions();
      component.filterByStatus('archived');
      fixture.detectChanges();
      let empty: HTMLElement = fixture.nativeElement.querySelector('[data-testid="decision-list-empty"]');
      expect(empty.querySelector('h2')?.textContent).toContain('No matching decisions');
      expect(empty.textContent).not.toContain('Create your first decision');

      component.clearFilters();
      component.searchTerm = 'zebra';
      component.filterDecisions();
      fixture.detectChanges();
      empty = fixture.nativeElement.querySelector('[data-testid="decision-list-empty"]');
      expect(empty.textContent).toContain('“zebra”');
    }));

    describe('space filter', () => {
      function space(id: number, name: string, is_default = false): Space {
        return {
          id, tenant_id: 1, name, description: null, is_default, visibility_policy: 'tenant_visible',
          created_by_id: null, created_at: '2024-01-01T00:00:00Z'
        };
      }
      const general = space(10, 'General', true);
      const finance = space(11, 'Finance');
      const summary = (s: Space) => ({ id: s.id, name: s.name, is_default: s.is_default });
      // 1: General; 2: General and Finance; 3: no space
      const spaced: Decision[] = [
        { ...typed[0], spaces: [summary(general)] },
        { ...typed[1], spaces: [summary(general), summary(finance)] },
        { ...typed[2], spaces: [] }
      ];

      it('is offered also while the organisation has only its default space', fakeAsync(() => {
        loadPage(spaced, [general]);
        tick();

        expect(toolbar().querySelector('[data-testid="space-filter"]')).toBeTruthy();
      }));

      describe('New space…', () => {
        const admin = { ...mockUser, is_admin: true, global_role: 'admin', membership: { global_role: 'admin' } };
        const steward = { ...mockUser, is_admin: true, global_role: 'steward', membership: { global_role: 'steward' } };
        const member = { ...mockUser, global_role: 'user', membership: { global_role: 'user' } };
        const suppliers = space(12, 'Suppliers');
        let dialog: MatDialog;

        function openSpaceMenu(): void {
          (toolbar().querySelector('[data-testid="space-filter"]') as HTMLButtonElement).click();
          fixture.detectChanges();
          flush();
        }

        function newSpaceItem(): HTMLElement {
          return document.querySelector('.list-filter-menu [data-testid="space-filter-new"]') as HTMLElement;
        }

        beforeEach(() => {
          // The component's own MatDialog: its standalone imports provide one
          dialog = (component as any).dialog;
        });

        for (const [role, user] of [['an admin', admin], ['a steward', steward]] as const) {
          it(`ends the menu with an active entry for ${role}`, fakeAsync(() => {
            loadPage(spaced, [general], user);
            tick();
            openSpaceMenu();

            const item = newSpaceItem();
            expect(item).toBeTruthy();
            expect(item.textContent).toContain('New space…');
            expect(item.getAttribute('aria-disabled')).toBe('false');
            expect(item.querySelector('[data-testid="space-filter-new-why"]')).toBeNull();
            // It comes last, after a divider
            const panel = document.querySelector('.list-filter-menu .mat-mdc-menu-content') as HTMLElement;
            const children = Array.from(panel.children);
            expect(children[children.length - 1]).toBe(item);
            expect(children[children.length - 2].tagName).toBe('MAT-DIVIDER');
          }));
        }

        it('is greyed and inert for a member, with the reason on a visible second line', fakeAsync(() => {
          loadPage(spaced, [general, finance], member);
          tick();
          spyOn(dialog, 'open').and.callThrough();
          openSpaceMenu();
          fixture.detectChanges();

          const item = newSpaceItem();
          expect(item.getAttribute('aria-disabled')).toBe('true');
          expect(item.classList).toContain('new-space-unavailable');
          const why = item.querySelector('[data-testid="space-filter-new-why"]') as HTMLElement;
          expect(why.textContent?.trim()).toBe('Admins and stewards can create spaces.');
          expect(why.offsetHeight).toBeGreaterThan(0);
          expect(item.getAttribute('aria-describedby')).toBe(why.id);
          expect(document.getElementById(item.getAttribute('aria-labelledby')!)?.textContent?.trim()).toBe('New space…');
          // Still reachable with the keyboard: not a disabled button
          expect(item.hasAttribute('disabled')).toBeFalse();

          item.click();
          fixture.detectChanges();
          flush();
          expect(dialog.open).not.toHaveBeenCalled();
          // The menu stays open
          expect(newSpaceItem()).toBeTruthy();
          expect(component.spaceFilter).toBeNull();
        }));

        it('creates a space from the menu, then filters the list to it and says so', fakeAsync(() => {
          loadPage(spaced, [general, finance], admin);
          tick();
          const snackBar: MatSnackBar = (component as any).snackBar;
          spyOn(snackBar, 'open');
          spyOn(dialog, 'open').and.returnValue({ afterClosed: () => of(suppliers) } as any);
          openSpaceMenu();

          newSpaceItem().click();
          fixture.detectChanges();
          flush();
          expect(dialog.open).toHaveBeenCalledWith(NewSpaceDialogComponent, jasmine.any(Object));
          httpMock.expectOne('/api/spaces').flush([general, finance, suppliers]);
          fixture.detectChanges();

          expect(component.spaces.length).toBe(3);
          expect(component.spaceFilter).toBe(suppliers.id);
          expect(component.spaceFilterLabel).toBe('Suppliers');
          expect(snackBar.open).toHaveBeenCalledWith('Space created', 'Close', jasmine.any(Object));
          flush();
        }));

        it('leaves the filter alone when the dialog is cancelled', fakeAsync(() => {
          loadPage(spaced, [general, finance], admin);
          tick();
          spyOn(dialog, 'open').and.returnValue({ afterClosed: () => of(undefined) } as any);

          component.openNewSpace();
          flush();
          httpMock.expectNone('/api/spaces');
          expect(component.spaceFilter).toBeNull();
        }));

        it('filters to the new space even when the reload of the spaces fails', fakeAsync(() => {
          loadPage(spaced, [general, finance], admin);
          tick();
          spyOn((component as any).snackBar, 'open');
          spyOn(dialog, 'open').and.returnValue({ afterClosed: () => of(suppliers) } as any);
          spyOn(console, 'error');

          component.openNewSpace();
          httpMock.expectOne('/api/spaces').flush({ error: 'Bad gateway' }, { status: 502, statusText: 'Bad Gateway' });
          fixture.detectChanges();
          flush();

          expect(component.spaces.map(s => s.name)).toEqual(['General', 'Finance', 'Suppliers']);
          expect(component.spaceFilter).toBe(suppliers.id);
          expect(component.spaceFilterLabel).toBe('Suppliers');
        }));

        for (const [outcome, result] of [['cancelling', undefined], ['creating', suppliers]] as const) {
          it(`puts focus back on the Space button after ${outcome}`, fakeAsync(() => {
            loadPage(spaced, [general, finance], admin);
            tick();
            spyOn((component as any).snackBar, 'open');
            const open = spyOn(dialog, 'open').and.returnValue({ afterClosed: () => of(result) } as any);
            openSpaceMenu();

            newSpaceItem().click();
            fixture.detectChanges();
            flush();
            if (result) {
              httpMock.expectOne('/api/spaces').flush([general, finance, suppliers]);
              fixture.detectChanges();
            }

            expect(open.calls.mostRecent().args[1]).toEqual(jasmine.objectContaining({ restoreFocus: false }));
            expect(document.activeElement).toBe(toolbar().querySelector('[data-testid="space-filter"]'));
          }));
        }
      });

      describe('empty state for a space with no decisions', () => {
        const empty = space(12, 'Suppliers');

        function emptyCard(): HTMLElement {
          fixture.detectChanges();
          return fixture.nativeElement.querySelector('[data-testid="decision-list-empty"]') as HTMLElement;
        }

        it('says how to fill the space when the space is the only filter', fakeAsync(() => {
          loadPage(spaced, [general, finance, empty]);
          tick();
          component.setSpaceFilter(empty.id);

          const card = emptyCard();
          expect(card.querySelector('h2')?.textContent?.trim()).toBe('No decisions in Suppliers yet.');
          expect(card.querySelector('p')?.textContent?.trim())
            .toBe('When you add a decision, choose this space in the Spaces field and it will appear here.');
          expect(card.querySelector('[data-testid="empty-clear-filters"]')).toBeTruthy();
        }));

        it('keeps the usual text when another filter or the search narrows the list too', fakeAsync(() => {
          loadPage(spaced, [general, finance, empty]);
          tick();
          component.setSpaceFilter(finance.id);
          component.filterByStatus('archived');
          expect(emptyCard().querySelector('h2')?.textContent?.trim()).toBe('No matching decisions');

          component.clearFilters();
          component.setSpaceFilter(empty.id);
          component.searchTerm = 'Angular';
          component.filterDecisions();
          expect(emptyCard().querySelector('h2')?.textContent?.trim()).toBe('No matching decisions');

          component.clearFilters();
          component.setSpaceFilter(component.noSpaceFilter);
          component.filterByStatus('proposed');
          expect(emptyCard().querySelector('h2')?.textContent?.trim()).toBe('No matching decisions');
        }));
      });

      it('narrows the list to a space; a decision in two spaces matches each', fakeAsync(() => {
        loadPage(spaced, [general, finance]);
        tick();
        const button = toolbar().querySelector('[data-testid="space-filter"]') as HTMLElement;
        expect(button).toBeTruthy();
        expect(button.classList).not.toContain('active');

        component.setSpaceFilter(finance.id);
        expect(component.filteredDecisions.map(d => d.id)).toEqual([2]);
        expect(component.spaceFilterLabel).toBe('Finance');
        expect(toolbar().querySelector('[data-testid="space-filter"]')?.classList).toContain('active');
        expect(toolbar().querySelector('[data-testid="space-filter"]')?.getAttribute('aria-label')).toBe('Space: Finance');
        expect((toolbar().querySelector('[data-testid="decision-count"]')?.textContent || '').replace(/\s+/g, ' ').trim())
          .toBe('1 of 3 decisions');

        component.setSpaceFilter(general.id);
        expect(component.filteredDecisions.map(d => d.id)).toEqual([1, 2]);

        component.setSpaceFilter(component.noSpaceFilter);
        expect(component.filteredDecisions.map(d => d.id)).toEqual([3]);
        expect(component.spaceFilterLabel).toBe('No space');

        component.setSpaceFilter(null);
        expect(component.filteredDecisions.length).toBe(3);
        expect(component.spaceFilterLabel).toBe('All');
      }));

      it('treats a decision the list sent without spaces as in no space', fakeAsync(() => {
        loadPage([{ ...typed[0] }], [general, finance]);
        tick();

        component.setSpaceFilter(component.noSpaceFilter);
        expect(component.filteredDecisions.length).toBe(1);
        component.setSpaceFilter(general.id);
        expect(component.filteredDecisions.length).toBe(0);
      }));

      it('combines with the other filters, counts on the phone button and is reset by Clear filters', fakeAsync(() => {
        loadPage(spaced, [general, finance]);
        tick();

        component.setSpaceFilter(general.id);
        component.filterByStatus('accepted');
        expect(component.filteredDecisions.map(d => d.id)).toEqual([1]);
        component.setTypeFilter('Architecture');
        expect(component.filteredDecisions.length).toBe(0);
        expect(component.activeFilterCount).toBe(3);
        fixture.detectChanges();
        expect(fixture.nativeElement.querySelector('[data-testid="filters-toggle"]').getAttribute('aria-label'))
          .toBe('Filters, 3 active');

        component.clearFilters();
        component.setSpaceFilter(finance.id);
        expect(component.hasActiveFilters()).toBeTrue();
        expect(component.activeFilterCount).toBe(1);
        (toolbar().querySelector('[data-testid="clear-filters"]') as HTMLButtonElement).click();

        expect(component.spaceFilter).toBeNull();
        expect(component.hasActiveFilters()).toBeFalse();
        expect(cardCount()).toBe(3);
      }));

      it('offers All spaces, No space and each space in the menu, marking the chosen one', fakeAsync(() => {
        loadPage(spaced, [general, finance]);
        tick();
        component.setSpaceFilter(finance.id);

        (toolbar().querySelector('[data-testid="space-filter"]') as HTMLButtonElement).click();
        fixture.detectChanges();
        flush();
        const items = Array.from(document.querySelectorAll('.list-filter-menu [role="menuitemradio"]')) as HTMLElement[];
        expect(items.map(item => (item.textContent || '').replace('check', '').replace(/\s+/g, ' ').trim()))
          .toEqual(['All spaces', 'No space', 'General (Default)', 'Finance']);
        expect(items.map(item => item.getAttribute('aria-checked'))).toEqual(['false', 'false', 'false', 'true']);

        items[1].click();
        fixture.detectChanges();
        flush();
        expect(component.spaceFilter).toBe(component.noSpaceFilter);
        expect(cardCount()).toBe(1);
      }));
    });

    it('clears the search with Escape and with the clear button', fakeAsync(() => {
      loadPage(typed);
      tick();
      component.searchTerm = 'Angular';
      component.filterDecisions();
      fixture.detectChanges();
      const input = fixture.nativeElement.querySelector('[data-testid="decision-search"]') as HTMLInputElement;

      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
      expect(component.searchTerm).toBe('');
      expect(component.filteredDecisions.length).toBe(3);

      component.searchTerm = 'Angular';
      component.filterDecisions();
      fixture.detectChanges();
      (fixture.nativeElement.querySelector('[data-testid="decision-search-clear"]') as HTMLButtonElement).click();
      expect(component.searchTerm).toBe('');
      flush();
    }));

    it('moves to the search with "/" unless the person is typing in a field', fakeAsync(() => {
      loadPage(typed);
      tick();
      fixture.detectChanges();
      const input = fixture.nativeElement.querySelector('[data-testid="decision-search"]') as HTMLInputElement;

      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
      expect(document.activeElement).toBe(input);

      input.blur();
      const other = document.createElement('input');
      document.body.appendChild(other);
      other.focus();
      other.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
      expect(document.activeElement).toBe(other);
      other.remove();
      flush();
    }));
  });

  describe('page title', () => {
    function signIn(tenantInfo: any): void {
      httpMock.expectOne('/api/user/me').flush({ ...mockUser, tenant_info: tenantInfo });
      fixture.detectChanges();
      httpMock.expectOne('/api/decisions').flush(mockDecisions);
      httpMock.expectOne('/api/spaces').flush([]);
      httpMock.expectOne('/api/tenant/decision-template').flush(tenantTemplate());
      fixture.detectChanges();
    }

    it('is the organisation name, not the product name', fakeAsync(() => {
      signIn({ id: 1, domain: '', name: 'Brindlewood Software', maturity_state: 'mature', admin_count: 1, steward_count: 0 });
      tick();
      const title = fixture.nativeElement.querySelector('[data-testid="decision-list-title"]') as HTMLElement;
      expect(title.tagName).toBe('H1');
      expect(title.textContent?.trim()).toBe('Brindlewood Software');
      expect(fixture.nativeElement.textContent).not.toContain('Track and manage your decision records');
    }));

    it('falls back to the domain when the organisation has no name', fakeAsync(() => {
      signIn({ id: 1, domain: '', name: null, maturity_state: 'mature', admin_count: 1, steward_count: 0 });
      tick();
      component.userDomain = 'example.com';
      fixture.detectChanges();
      expect(component.organisationName).toBe('example.com');
    }));
  });

  describe('decision card', () => {
    const thisYear = new Date().getFullYear();
    const cardDecisions: Decision[] = [
      {
        ...mockDecisions[0],
        display_id: 'ADR-1',
        decision_type: 'Infrastructure and operations',
        created_at: `${thisYear}-03-04T10:00:00Z`,
        created_by: { id: 1, email: 'test@example.com', name: 'Test User' } as any
      },
      { ...mockDecisions[1], display_id: 'ADR-2', context: '', created_at: '2024-01-03T00:00:00Z', created_by: undefined },
      { ...mockDecisions[2], display_id: 'ADR-3', status: 'superseded' }
    ];

    function cardEls(): HTMLElement[] {
      fixture.detectChanges();
      return Array.from(fixture.nativeElement.querySelectorAll('.decision-card'));
    }

    it('shows the status once, as a chip with an icon and a word; the id is a plain label', fakeAsync(() => {
      loadPage(cardDecisions);
      tick();
      const [first] = cardEls();

      expect(first.querySelectorAll('.status-chip').length).toBe(1);
      expect(first.querySelector('.status-chip')?.textContent?.trim()).toContain('Accepted');
      expect(first.querySelector('.status-chip mat-icon')?.textContent?.trim()).toBe('check_circle');
      expect(first.querySelector('[class*="status-badge"]')).toBeNull();
      const id = first.querySelector('[data-testid="decision-card-id"]') as HTMLElement;
      expect(id.textContent?.trim()).toBe('ADR-1');
      expect(id.className).not.toContain('status');
    }));

    it('puts id and type on the first line, then the title, the preview and one line of facts', fakeAsync(() => {
      loadPage(cardDecisions);
      tick();
      const [first] = cardEls();

      const type = first.querySelector('.card-kicker [data-testid="decision-card-type"]') as HTMLElement;
      expect(type.textContent?.trim()).toBe('Infrastructure and operations');
      expect(type.getAttribute('title')).toBe('Infrastructure and operations');
      expect(first.querySelector('h2.card-title')?.textContent?.trim()).toBe('Use Angular for Frontend');
      expect(first.querySelector('[data-testid="decision-card-preview"]')?.textContent?.trim()).toBe('We need a frontend framework');
      const facts = first.querySelector('[data-testid="decision-card-facts"]') as HTMLElement;
      expect(facts.querySelector('[data-testid="decision-card-author"]')?.textContent?.trim()).toBe('Test User');
      const date = facts.querySelector('[data-testid="decision-card-date"]') as HTMLElement;
      expect(date.tagName).toBe('TIME');
      expect(date.textContent?.trim()).toBe('Mar 4');
      expect(date.getAttribute('title')).toBe(`4 March ${thisYear}`);
    }));

    it('gives the year for dates in other years, and leaves out an empty preview and a missing author', fakeAsync(() => {
      loadPage(cardDecisions);
      tick();
      const second = cardEls()[1];

      expect(second.querySelector('[data-testid="decision-card-date"]')?.textContent?.trim()).toBe('Jan 3, 2024');
      expect(second.querySelector('[data-testid="decision-card-preview"]')).toBeNull();
      expect(second.querySelector('[data-testid="decision-card-author"]')).toBeNull();
      expect(second.querySelector('[data-testid="decision-card-type"]')).toBeNull();
    }));

    it('shows a superseded decision with the superseded chip', fakeAsync(() => {
      loadPage(cardDecisions);
      tick();
      const chip = cardEls()[2].querySelector('.status-chip') as HTMLElement;

      expect(chip.classList).toContain('status-superseded');
      expect(chip.textContent).toContain('Superseded');
      expect(chip.querySelector('mat-icon')?.textContent?.trim()).toBe('swap_horiz');
    }));

    it('opens the decision page from its title link, which is the card\'s one tab stop', fakeAsync(() => {
      loadPage(cardDecisions);
      tick();
      const [first] = cardEls();

      expect(first.querySelectorAll('button').length).toBe(0);
      const links = first.querySelectorAll('a');
      expect(links.length).toBe(1);
      const link = links[0] as HTMLAnchorElement;
      expect(link.getAttribute('data-testid')).toBe('decision-card-open');
      expect(link.textContent?.trim()).toBe('Use Angular for Frontend');
      expect(link.getAttribute('href')).toBe(`/${component.userDomain}/decision/${cardDecisions[0].id}`);
    }));
  });
});
