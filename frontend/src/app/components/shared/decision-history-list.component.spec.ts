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

  it('summarises each entry without expanding it', () => {
    const [status, superseded, edited, created, old] = entries();

    expect(textOf(status.querySelector('[data-testid="history-summary"]'))).toBe('Status Proposed → Accepted');
    expect(textOf(status.querySelector('[data-testid="history-who"]'))).toBe('person Dana Okafor · via an AI client (Claude)');
    expect(textOf(status.querySelector('[data-testid="history-note"]'))).toBe('“Ratified at the architecture review on 28 Nov”');

    expect(textOf(superseded.querySelector('[data-testid="history-summary"]'))).toContain('Superseded by FZV-057');
    expect(superseded.querySelector('[data-testid="history-related-link"]')?.getAttribute('href')).toBe('/example.com/decision/57');
    // The reason the app wrote says the same as the summary: not repeated
    expect(superseded.querySelector('[data-testid="history-note"]')).toBeNull();

    expect(textOf(edited.querySelector('[data-testid="history-summary"]'))).toBe('Edited Context, Consequences');
    expect(textOf(edited.querySelector('[data-testid="history-who"]'))).toContain('via Slack');

    expect(textOf(created.querySelector('[data-testid="history-summary"]'))).toBe('Created Proposed');
    expect(textOf(created.querySelector('[data-testid="history-who"]'))).toBe('person Dana Okafor');

    expect(textOf(old.querySelector('[data-testid="history-summary"]'))).toBe('Edited (details not recorded)');
    expect(old.querySelector('[data-testid="history-who"]')).toBeNull();
  });

  it('shows the snapshot when an entry is expanded', () => {
    expect(fixture.nativeElement.querySelector('.history-snapshot')).toBeNull();

    entries()[2].click();
    fixture.detectChanges();

    const snapshot = textOf(fixture.nativeElement.querySelector('.history-snapshot'));
    expect(snapshot).toContain('Before this change');
    expect(snapshot).toContain('Adopt a shared glossary');
    expect(entries()[2].getAttribute('aria-expanded')).toBe('true');
  });
});
