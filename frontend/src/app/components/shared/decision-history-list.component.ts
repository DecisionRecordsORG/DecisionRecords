import { Component, Input } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterModule } from '@angular/router';
import { MatIconModule } from '@angular/material/icon';
import { DecisionHistory } from '../../models/decision.model';
import { DECISION_FORM_COPY, DecisionFormCopy } from './decision-form-copy';
import { DecodeEntitiesPipe } from './decode-entities';
import { DecisionPlainTextPipe, DecisionTextPipe } from './decision-text';
import {
  HistoryHeadline,
  HistorySummary,
  historyChannelName,
  historyHeadline,
  historyNote,
  historySummary,
  statusIcon,
  statusLabel
} from './decision-status';

interface HistoryRow {
  item: DecisionHistory;
  headline: HistoryHeadline;
  summary: HistorySummary;
  note: { label: string | null; note: string | null };
  who: string;
  channel: string;
}

/** How many entries show before "Show all". */
export const HISTORY_COLLAPSED_COUNT = 5;

/**
 * The decision's history as a compact log, newest first. Each entry is one button of two
 * quiet lines (what happened; when and who, and a mark when there is a note), so the log
 * reads at a glance and stays apart from conversation such as comments. Opening an entry
 * shows the rest: the time of day, the channel, the note, the decision linked to it and
 * the snapshot that was kept. Long histories show the latest five and "Show all".
 */
@Component({
  selector: 'app-decision-history-list',
  standalone: true,
  imports: [CommonModule, RouterModule, MatIconModule, DecodeEntitiesPipe, DecisionTextPipe, DecisionPlainTextPipe],
  template: `
    <ol class="history-log" aria-label="History, newest first">
      @for (row of visibleRows; track row.item.id) {
        <li class="history-entry" [class.open]="isOpen(row)" data-testid="history-entry">
          <button type="button" class="entry-toggle" data-testid="history-toggle"
                  [attr.aria-expanded]="isOpen(row)" [attr.aria-controls]="isOpen(row) ? detailsId(row) : null"
                  (click)="toggle(row)">
            <span class="entry-text">
              <span class="entry-what" data-testid="history-summary">
                @if (row.headline.from && row.headline.to) {
                  {{ statusLabel(row.headline.from) }}<span class="arrow" aria-hidden="true">→</span><span class="visually-hidden"> to </span>{{ statusLabel(row.headline.to) }}
                } @else {
                  {{ row.headline.text }}
                }
              </span>
              <span class="entry-meta">
                <span data-testid="history-date">{{ row.item.changed_at | date:'d MMM y' }}</span>
                @if (row.who) {
                  <span class="dot" aria-hidden="true">·</span>
                  <span class="entry-who" data-testid="history-who">{{ row.who }}</span>
                }
                @if (row.note.note || row.note.label) {
                  <span class="note-hint" data-testid="history-note-hint">
                    <mat-icon aria-hidden="true">sticky_note_2</mat-icon><span aria-hidden="true">Note</span><span class="visually-hidden">Has a note</span>
                  </span>
                }
              </span>
            </span>
            <mat-icon class="chevron" aria-hidden="true">{{ isOpen(row) ? 'expand_less' : 'expand_more' }}</mat-icon>
          </button>

          @if (isOpen(row)) {
            <div class="entry-details" [id]="detailsId(row)" data-testid="history-details">
              <dl class="facts">
                <dt>When</dt>
                <dd>{{ row.item.changed_at | date:'d MMM y, HH:mm' }}</dd>
                @if (row.who) {
                  <dt>Who</dt>
                  <dd>{{ row.who }}</dd>
                }
                @if (row.channel) {
                  <dt>Through</dt>
                  <dd data-testid="history-channel">{{ row.channel }}</dd>
                }
                @if (row.summary.fields) {
                  <dt>Changed</dt>
                  <dd data-testid="history-fields">{{ row.summary.fields }}</dd>
                }
                @if (row.summary.related; as related) {
                  <dt>Decision</dt>
                  <dd>
                    @if (related.display_id) {
                      <a [routerLink]="['/', tenant, 'decision', related.id]" data-testid="history-related-link">{{ related.display_id }}</a>
                    } @else {
                      A decision that no longer exists
                    }
                  </dd>
                }
              </dl>
              @if (row.item.details_recorded === false) {
                <p class="not-recorded">The details of this change were not recorded.</p>
              }
              @if (row.note.label || row.note.note) {
                <div class="note" data-testid="history-note">
                  <div class="note-label">Note</div>
                  @if (row.note.label) {
                    <p class="note-text">{{ row.note.label }}</p>
                  }
                  @if (row.note.note) {
                    <p class="note-text">{{ row.note.note }}</p>
                  }
                </div>
              }

              <div class="snapshot history-snapshot" data-testid="history-snapshot">
                <div class="snapshot-caption">{{ row.item.event_type === 'created' ? 'As recorded' : 'Before this change' }}</div>
                <div class="snapshot-title">{{ row.item.title | decodeEntities }}</div>
                <div class="snapshot-chips">
                  <span class="status-chip" [ngClass]="'status-' + row.item.status">
                    <mat-icon aria-hidden="true">{{ statusIcon(row.item.status) }}</mat-icon>{{ statusLabel(row.item.status) }}
                  </span>
                  @if (row.item.decision_type) {
                    <span class="type-chip">{{ row.item.decision_type }}</span>
                  }
                </div>
                @for (key of textKeys; track key) {
                  <div class="snapshot-field">
                    <div class="snapshot-label">{{ copy[key].label }}</div>
                    @if (row.item[key] | decisionPlainText) {
                      <div class="snapshot-value decision-text" [innerHTML]="row.item[key] | decisionText"></div>
                    } @else {
                      <div class="snapshot-value empty">Nothing written.</div>
                    }
                  </div>
                }
              </div>
            </div>
          }
        </li>
      }
    </ol>
    @if (rows.length > collapsedCount) {
      <button type="button" class="show-all" data-testid="history-show-all"
              [attr.aria-expanded]="showAll" (click)="showAll = !showAll">
        {{ showAll ? 'Show the latest ' + collapsedCount : 'Show all ' + rows.length }}
      </button>
    }
  `,
  styles: [`
    :host { display: block; }

    .visually-hidden {
      position: absolute !important;
      width: 1px; height: 1px;
      margin: -1px; padding: 0; border: 0;
      overflow: hidden;
      clip: rect(0 0 0 0);
      white-space: nowrap;
    }

    /* A log, not a conversation: a thin rule with small marks, no cards or avatars */
    .history-log {
      list-style: none;
      margin: 0;
      padding: 0;
    }

    .history-entry {
      position: relative;
      padding-left: 16px;
    }

    .history-entry::before {
      content: '';
      position: absolute;
      left: 3px;
      top: 0;
      bottom: 0;
      border-left: 1px solid #e3e6ea;
    }

    .history-entry:first-child::before { top: 18px; }
    .history-entry:last-child::before { bottom: calc(100% - 18px); }
    .history-entry:only-child::before { display: none; }

    .history-entry::after {
      content: '';
      position: absolute;
      left: 0;
      top: 15px;
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: #fff;
      border: 1px solid #9aa0a6;
      box-sizing: border-box;
    }

    .history-entry.open::after { background: #3f51b5; border-color: #3f51b5; }

    .entry-toggle {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      width: 100%;
      min-height: 44px;
      margin: 0;
      padding: 6px 4px 6px 6px;
      border: 0;
      border-radius: 6px;
      background: none;
      color: inherit;
      font: inherit;
      text-align: left;
      cursor: pointer;
    }

    .entry-toggle:hover { background: #f5f6f8; }
    .entry-toggle:focus-visible { outline: 2px solid #3f51b5; outline-offset: 0; }

    .entry-text {
      display: flex;
      flex-direction: column;
      gap: 1px;
      min-width: 0;
      flex: 1 1 auto;
    }

    .entry-what {
      font-size: 13.5px;
      line-height: 1.4;
      font-weight: 500;
      color: #202124;
      overflow-wrap: anywhere;
    }

    .arrow { margin: 0 4px; color: #5f6368; }

    .entry-meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      column-gap: 4px;
      font-size: 12px;
      line-height: 1.45;
      color: #5f6368;
    }

    .entry-who { overflow-wrap: anywhere; }

    .note-hint {
      display: inline-flex;
      align-items: center;
      gap: 2px;
      margin-left: 4px;
      color: #5f6368;
    }

    .note-hint mat-icon {
      font-size: 14px;
      width: 14px;
      height: 14px;
    }

    .chevron {
      flex: 0 0 auto;
      font-size: 20px;
      width: 20px;
      height: 20px;
      margin-top: 1px;
      color: #80868b;
    }

    .entry-details {
      padding: 2px 6px 14px 6px;
      font-size: 13px;
      line-height: 1.5;
      color: #3c4043;
    }

    .facts {
      display: grid;
      grid-template-columns: max-content minmax(0, 1fr);
      column-gap: 12px;
      row-gap: 2px;
      margin: 0 0 10px;
    }

    .facts dt { color: #5f6368; }
    .facts dd { margin: 0; overflow-wrap: anywhere; }
    .facts a { color: #1a56db; font-weight: 500; }

    .not-recorded { margin: 0 0 10px; color: #5f6368; font-style: italic; }

    .note {
      margin: 0 0 12px;
      padding: 2px 0 2px 10px;
      border-left: 2px solid #c4c9d0;
    }

    .note-label {
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: #5f6368;
    }

    .note-text {
      margin: 2px 0 0;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }

    .snapshot {
      padding: 10px 12px;
      border: 1px solid #e3e6ea;
      border-radius: 6px;
      background: #fbfbfc;
    }

    .snapshot-caption {
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: #5f6368;
      margin-bottom: 4px;
    }

    .snapshot-title {
      font-size: 14px;
      font-weight: 600;
      color: #202124;
      overflow-wrap: anywhere;
    }

    .snapshot-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin: 6px 0 4px;
    }

    .status-chip, .type-chip {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 1px 8px;
      border-radius: 10px;
      font-size: 12px;
      font-weight: 500;
    }

    .status-chip mat-icon { font-size: 14px; width: 14px; height: 14px; }
    .type-chip { background: #eef2ff; color: #3730a3; }

    .snapshot-field { margin-top: 10px; }

    .snapshot-label {
      font-size: 12px;
      font-weight: 600;
      color: #3c4043;
      margin-bottom: 2px;
    }

    .snapshot-value { font-size: 13px; line-height: 1.55; color: #3c4043; }
    .snapshot-value.empty { color: #5f6368; font-style: italic; }

    .show-all {
      display: block;
      min-height: 44px;
      margin: 2px 0 0 12px;
      padding: 0 8px;
      border: 0;
      border-radius: 6px;
      background: none;
      color: #1a56db;
      font: inherit;
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
    }

    .show-all:hover { background: #f5f6f8; text-decoration: underline; }
    .show-all:focus-visible { outline: 2px solid #3f51b5; }

    .status-proposed { background-color: #fff3e0; color: #b45309; }
    .status-accepted { background-color: #e8f5e9; color: #2e7d32; }
    .status-archived { background-color: #eceff1; color: #546e7a; }
    .status-superseded { background-color: #e3f2fd; color: #1565c0; }
  `]
})
export class DecisionHistoryListComponent {
  @Input() set history(value: DecisionHistory[] | null | undefined) {
    this.source = value || [];
    this.rows = this.source.map((item) => ({
      item,
      headline: historyHeadline(item),
      summary: historySummary(item, this.copy),
      note: historyNote(item),
      who: item.changed_by ? (item.changed_by.name || item.changed_by.email || '') : '',
      channel: historyChannelName(item)
    }));
  }
  /** The organisation's own headings for the text fields. */
  @Input() set copy(value: DecisionFormCopy) {
    this.formCopy = value || DECISION_FORM_COPY;
    // The edited-field names use the headings: work the rows out again
    this.history = this.source;
  }
  get copy(): DecisionFormCopy {
    return this.formCopy;
  }
  @Input() tenant = '';

  rows: HistoryRow[] = [];
  showAll = false;
  readonly collapsedCount = HISTORY_COLLAPSED_COUNT;
  readonly textKeys = ['context', 'decision', 'consequences'] as const;
  readonly statusLabel = statusLabel;
  readonly statusIcon = statusIcon;

  /** Open entries by id, so an entry added at the top does not open another one. */
  private readonly openIds = new Set<number>();
  private source: DecisionHistory[] = [];
  private formCopy: DecisionFormCopy = DECISION_FORM_COPY;

  get visibleRows(): HistoryRow[] {
    return this.showAll ? this.rows : this.rows.slice(0, this.collapsedCount);
  }

  isOpen(row: HistoryRow): boolean {
    return this.openIds.has(row.item.id);
  }

  toggle(row: HistoryRow): void {
    if (!this.openIds.delete(row.item.id)) {
      this.openIds.add(row.item.id);
    }
  }

  detailsId(row: HistoryRow): string {
    return `history-details-${row.item.decision_id}-${row.item.id}`;
  }
}
