import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { DecisionHistoryListComponent } from './decision-history-list.component';
import { DecisionHistory } from '../../models/decision.model';

describe('DecisionHistoryListComponent', () => {
  let fixture: ComponentFixture<DecisionHistoryListComponent>;

  const base = {
    decision_id: 42, title: 'Adopt a shared glossary', context: 'Before', decision: 'D', consequences: 'C',
    changed_at: '2026-11-30T14:14:00Z'
  };
  const dana = { id: 7, name: 'Dana Okafor', email: 'dana@example.com' } as any;

  const history: DecisionHistory[] = [
    {
      ...base, id: 4, status: 'proposed', event_type: 'status_changed', previous_status: 'proposed', new_status: 'accepted',
      changed_by: dana, channel: 'mcp', client: { kind: 'oauth', id: 1, name: 'Claude' },
      change_reason: 'Ratified at the architecture review on 28 Nov'
    },
    {
      ...base, id: 3, status: 'accepted', event_type: 'superseded', previous_status: 'accepted', new_status: 'superseded',
      changed_by: dana, channel: 'web', related_decision: { id: 57, display_id: 'FZV-057' }, change_reason: 'Superseded by FZV-057'
    },
    {
      ...base, id: 2, status: 'proposed', event_type: 'edited', changed_fields: ['context', 'consequences'],
      changed_by: dana, channel: 'slack'
    },
    { ...base, id: 1, status: 'proposed', event_type: 'created', new_status: 'proposed', changed_by: dana, channel: 'web' },
    { ...base, id: 0, status: 'proposed', event_type: 'edited', derived: true, details_recorded: false, changed_by: null }
  ] as DecisionHistory[];

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [DecisionHistoryListComponent],
      providers: [provideRouter([])]
    }).compileComponents();
    fixture = TestBed.createComponent(DecisionHistoryListComponent);
    fixture.componentInstance.tenant = 'example.com';
    fixture.componentInstance.history = history;
    fixture.detectChanges();
  });

  function entries(): HTMLElement[] {
    return Array.from(fixture.nativeElement.querySelectorAll('[data-testid="history-entry"]'));
  }

  /** The words of an element, one space between them (the layout spaces them, not the markup). */
  function textOf(element: Element | null): string {
    const words: string[] = [];
    const walker = document.createTreeWalker(element || document.createElement('div'), NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const value = (walker.currentNode.textContent || '').trim();
      if (value) {
        words.push(value);
      }
    }
    return words.join(' ').replace(/\s+/g, ' ');
  }

  function open(entry: HTMLElement): void {
    (entry.querySelector('[data-testid="history-toggle"]') as HTMLButtonElement).click();
    fixture.detectChanges();
  }

  it('shows each entry as two quiet lines: what happened, then when and who', () => {
    const [status, superseded, edited, created, old] = entries();

    expect(textOf(status.querySelector('[data-testid="history-summary"]'))).toBe('Proposed → to Accepted');
    expect(textOf(status.querySelector('[data-testid="history-date"]'))).toBe('30 Nov 2026');
    expect(textOf(status.querySelector('[data-testid="history-who"]'))).toBe('Dana Okafor');
    expect(textOf(superseded.querySelector('[data-testid="history-summary"]'))).toBe('Replaced by FZV-057');
    expect(textOf(edited.querySelector('[data-testid="history-summary"]'))).toBe('Edited');
    expect(textOf(created.querySelector('[data-testid="history-summary"]'))).toBe('Recorded as Proposed');
    expect(textOf(old.querySelector('[data-testid="history-summary"]'))).toBe('Edited');
    expect(old.querySelector('[data-testid="history-who"]')).toBeNull();
  });

  it('keeps the note, the channel and the snapshot hidden until the entry is opened', () => {
    const [status, superseded, edited] = entries();

    // A small mark says there is a note; the note itself is not shown
    const hint = status.querySelector('[data-testid="history-note-hint"]')!;
    // The icon and the visible word are decoration; screen readers read "Has a note"
    expect(hint.querySelector('mat-icon')!.getAttribute('aria-hidden')).toBe('true');
    expect(textOf(hint.querySelector('span[aria-hidden="true"]'))).toBe('Note');
    expect(textOf(hint.querySelector('.visually-hidden'))).toBe('Has a note');
    expect(status.textContent).not.toContain('Ratified');
    expect(status.querySelector('[data-testid="history-note"]')).toBeNull();
    expect(status.textContent).not.toContain('AI client');
    expect(status.textContent).not.toContain('14:14');
    // The reason the app wrote says the same as the line: no note mark
    expect(superseded.querySelector('[data-testid="history-note-hint"]')).toBeNull();
    expect(edited.querySelector('[data-testid="history-note-hint"]')).toBeNull();
    expect(fixture.nativeElement.querySelector('[data-testid="history-details"]')).toBeNull();
  });

  it('opens an entry with a disclosure button and shows the details', () => {
    const status = entries()[0];
    const toggle = status.querySelector('[data-testid="history-toggle"]') as HTMLButtonElement;
    expect(toggle.tagName).toBe('BUTTON');
    expect(toggle.getAttribute('type')).toBe('button');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    // Points at the details only while they exist
    expect(toggle.hasAttribute('aria-controls')).toBeFalse();

    open(status);

    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const details = status.querySelector('[data-testid="history-details"]') as HTMLElement;
    expect(toggle.getAttribute('aria-controls')).toBe(details.id);
    expect(textOf(details)).toContain('When');
    expect(textOf(details)).toMatch(/30 Nov 2026, \d\d:\d\d/);
    expect(textOf(details.querySelector('[data-testid="history-channel"]'))).toBe('AI client (Claude)');
    expect(textOf(details.querySelector('[data-testid="history-note"]'))).toBe('Note Ratified at the architecture review on 28 Nov');
    expect(textOf(details.querySelector('[data-testid="history-snapshot"]'))).toContain('Before this change');

    open(status);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.hasAttribute('aria-controls')).toBeFalse();
    expect(status.querySelector('[data-testid="history-details"]')).toBeNull();
  });

  it('shows the edited fields, the linked decision and the old entries plainly when opened', () => {
    const [, superseded, edited, , old] = entries();
    open(superseded);
    open(edited);
    open(old);

    expect(superseded.querySelector('[data-testid="history-related-link"]')?.getAttribute('href')).toBe('/example.com/decision/57');
    expect(textOf(edited.querySelector('[data-testid="history-fields"]'))).toBe('Context, Consequences');
    expect(textOf(edited.querySelector('[data-testid="history-channel"]'))).toBe('Slack');
    expect(textOf(old.querySelector('[data-testid="history-details"]'))).toContain('The details of this change were not recorded.');
  });

  it('shows the snapshot text with its formatting', () => {
    fixture.componentInstance.history = [{
      ...base, id: 9, status: 'proposed', event_type: 'edited', changed_fields: ['context'],
      context: '<b>Bold</b> <ul><li>one</li></ul> &lt;script&gt;x&lt;/script&gt; <a href="javascript:alert(1)">bad</a>',
      decision: '', changed_by: dana, channel: 'web'
    } as DecisionHistory];
    fixture.detectChanges();
    open(entries()[0]);

    const snapshot = fixture.nativeElement.querySelector('[data-testid="history-snapshot"]') as HTMLElement;
    expect(snapshot.querySelector('b')?.textContent).toBe('Bold');
    expect(snapshot.querySelector('li')?.textContent).toBe('one');
    expect(snapshot.querySelector('script, a')).toBeNull();
    expect(snapshot.textContent).toContain('<script>x</script>');
    expect(snapshot.textContent).toContain('Nothing written.');
  });

  it('shows a note exactly as it was typed (notes are stored as typed, not escaped)', () => {
    fixture.componentInstance.history = [{
      ...base, id: 9, status: 'accepted', event_type: 'status_changed', previous_status: 'proposed', new_status: 'accepted',
      changed_by: dana, change_reason: 'Use <b>x</b> &amp; R&D'
    } as DecisionHistory];
    fixture.detectChanges();
    open(entries()[0]);

    const note = fixture.nativeElement.querySelector('[data-testid="history-note"]') as HTMLElement;
    expect(note.querySelector('b')).toBeNull();
    expect(textOf(note)).toBe('Note Use <b>x</b> &amp; R&D');
  });

  it('shows the latest five and a "Show all" control for a longer history', () => {
    const long = Array.from({ length: 12 }, (_, index) => ({
      ...base, id: 100 - index, status: 'proposed', event_type: 'edited', changed_fields: ['context'], changed_by: dana
    })) as DecisionHistory[];
    fixture.componentInstance.history = long;
    fixture.detectChanges();

    expect(entries().length).toBe(5);
    const showAll = fixture.nativeElement.querySelector('[data-testid="history-show-all"]') as HTMLButtonElement;
    expect(textOf(showAll)).toBe('Show all 12');
    expect(showAll.getAttribute('aria-expanded')).toBe('false');

    showAll.click();
    fixture.detectChanges();
    expect(entries().length).toBe(12);
    expect(textOf(showAll)).toBe('Show the latest 5');
    expect(showAll.getAttribute('aria-expanded')).toBe('true');
  });

  it('has no "Show all" control for five entries or fewer', () => {
    expect(entries().length).toBe(5);
    expect(fixture.nativeElement.querySelector('[data-testid="history-show-all"]')).toBeNull();
  });

  it('keeps an opened entry open when a new entry arrives at the top', () => {
    open(entries()[0]);
    fixture.componentInstance.history = [
      { ...base, id: 5, status: 'accepted', event_type: 'edited', changed_fields: ['title'], changed_by: dana } as DecisionHistory,
      ...history
    ];
    fixture.detectChanges();

    expect(entries()[0].querySelector('[data-testid="history-details"]')).toBeNull();
    expect(entries()[1].querySelector('[data-testid="history-details"]')).not.toBeNull();
  });
});
