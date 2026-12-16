import { Component, Input } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterModule } from '@angular/router';
import { MatIconModule } from '@angular/material/icon';
import { DecisionHistory } from '../../models/decision.model';
import { DECISION_FORM_COPY, DecisionFormCopy } from './decision-form-copy';
import { DecodeEntitiesPipe } from './decode-entities';
import { HistorySummary, historyChannelText, historyNote, historySummary, statusIcon, statusLabel } from './decision-status';

interface HistoryRow {
  item: DecisionHistory;
  summary: HistorySummary;
  note: { label: string | null; note: string | null };
  who: string;
  showStatusMove: boolean;
}

/**
 * The entries of a decision's Change History card. Each entry says what happened
 * without expanding (the status move, the fields edited, the other decision),
 * who did it and through which channel, and the reason; expanding shows the
 * snapshot that was kept.
 */
@Component({
  selector: 'app-decision-history-list',
  standalone: true,
  imports: [CommonModule, RouterModule, MatIconModule, DecodeEntitiesPipe],
  template: `
    <div class="history-list">
      @for (row of rows; track row.item.id; let i = $index) {
        <div class="history-entry" [class.expanded]="expandedIndex === i" data-testid="history-entry"
             role="button" tabindex="0" [attr.aria-expanded]="expandedIndex === i"
             (click)="toggle(i)" (keydown.enter)="toggle(i)" (keydown.space)="toggle(i); $event.preventDefault()">
          <div class="history-entry-header">
            <div class="history-entry-date">
              <span class="date-primary">{{ row.item.changed_at | date:'d MMM y' }}</span>
              <span class="date-secondary">{{ row.item.changed_at | date:'HH:mm' }}</span>
            </div>
            <mat-icon class="expand-icon">{{ expandedIndex === i ? 'expand_less' : 'expand_more' }}</mat-icon>
          </div>

          <div class="history-summary">
            <div class="summary-line" data-testid="history-summary">
              <span class="summary-label">{{ row.summary.label }}</span>
              @if (row.summary.related; as related) {
                @if (related.display_id) {
                  <a class="related-link" [routerLink]="['/', tenant, 'decision', related.id]"
                     (click)="$event.stopPropagation()" (keydown.enter)="$event.stopPropagation()"
                     data-testid="history-related-link">{{ related.display_id }}</a>
                } @else {
                  <span class="related-gone">a decision that no longer exists</span>
                }
              }
              @if (row.summary.fields) {
                <span class="summary-fields">{{ row.summary.fields }}</span>
              }
              @if (row.showStatusMove) {
                <span class="status-move">
                  @if (row.summary.from) {
                    <span class="mini-chip" [ngClass]="'status-' + row.summary.from">{{ statusLabel(row.summary.from) }}</span>
                    <span class="arrow" aria-label="to">→</span>
                  }
                  @if (row.summary.to) {
                    <span class="mini-chip" [ngClass]="'status-' + row.summary.to">{{ statusLabel(row.summary.to) }}</span>
                  }
                </span>
              }
            </div>
            @if (row.who) {
              <div class="summary-who" data-testid="history-who">
                <mat-icon>person</mat-icon>
                <span>{{ row.who }}</span>
              </div>
            }
            @if (row.note.label) {
              <div class="summary-note-label">{{ row.note.label }}</div>
            }
            @if (row.note.note) {
              <div class="summary-note" data-testid="history-note">“{{ row.note.note | decodeEntities }}”</div>
            }
          </div>

          @if (expandedIndex === i) {
            <div class="history-entry-content">
              <div class="history-snapshot">
                <div class="snapshot-caption">{{ row.item.event_type === 'created' ? 'As created' : 'Before this change' }}</div>
                <div class="snapshot-header">
                  <h4 class="snapshot-title">{{ row.item.title | decodeEntities }}</h4>
                  @if (row.item.decision_type) {
                    <span class="decision-type-chip">{{ row.item.decision_type }}</span>
                  }
                  <div class="status-chip" [ngClass]="'status-' + row.item.status">
                    <mat-icon class="status-icon">{{ statusIcon(row.item.status) }}</mat-icon>
                    {{ statusLabel(row.item.status) }}
                  </div>
                </div>

                <div class="snapshot-field">
                  <div class="snapshot-label">
                    <mat-icon>description</mat-icon>
                    {{ copy.context.label }}
                  </div>
                  <div class="snapshot-value">{{ (row.item.context | decodeEntities) || '(empty)' }}</div>
                </div>

                <div class="snapshot-field">
                  <div class="snapshot-label">
                    <mat-icon>gavel</mat-icon>
                    {{ copy.decision.label }}
                  </div>
                  <div class="snapshot-value">{{ (row.item.decision | decodeEntities) || '(empty)' }}</div>
                </div>

                <div class="snapshot-field">
                  <div class="snapshot-label">
                    <mat-icon>trending_up</mat-icon>
                    {{ copy.consequences.label }}
                  </div>
                  <div class="snapshot-value">{{ (row.item.consequences | decodeEntities) || '(empty)' }}</div>
                </div>
              </div>
            </div>
          }
        </div>
      }
    </div>
  `,
  styles: [`
    .history-list {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .history-entry {
      background: #f8f9fa;
      border-radius: 10px;
      overflow: hidden;
      cursor: pointer;
      transition: all 0.2s ease;
      border: 2px solid transparent;
    }

    .history-entry:hover {
      background: #f0f4f8;
      border-color: #e3f2fd;
    }

    .history-entry:focus-visible {
      outline: none;
      border-color: #1976d2;
    }

    .history-entry.expanded {
      background: #fff;
      border-color: #1976d2;
      box-shadow: 0 4px 12px rgba(25, 118, 210, 0.15);
    }

    .history-entry-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 12px 16px 4px;
    }

    .history-entry-date {
      display: flex;
      align-items: baseline;
      gap: 8px;
    }

    .date-primary {
      font-size: 14px;
      font-weight: 600;
      color: #1a1a1a;
    }

    .date-secondary {
      font-size: 12px;
      color: #757575;
    }

    .expand-icon {
      color: #9e9e9e;
    }

    .history-entry.expanded .expand-icon {
      color: #1976d2;
    }

    .history-summary {
      padding: 0 16px 12px;
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
    }

    .summary-line {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
      font-size: 13px;
      color: #333;
    }

    .summary-label {
      font-weight: 600;
      color: #1a1a1a;
    }

    .summary-fields {
      color: #444;
      overflow-wrap: anywhere;
    }

    .related-link {
      color: #1565c0;
      font-weight: 600;
    }

    .related-gone {
      color: #666;
      font-style: italic;
    }

    .status-move {
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }

    .mini-chip {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 12px;
      font-size: 12px;
      font-weight: 500;
    }

    .arrow {
      color: #757575;
    }

    .summary-who {
      display: flex;
      align-items: center;
      gap: 4px;
      font-size: 12px;
      color: #555;
      overflow-wrap: anywhere;
    }

    .summary-who mat-icon {
      font-size: 14px;
      width: 14px;
      height: 14px;
      color: #888;
      flex: 0 0 auto;
    }

    .summary-note-label {
      font-size: 12px;
      color: #555;
    }

    .summary-note {
      font-size: 13px;
      color: #5d4037;
      font-style: italic;
      line-height: 1.45;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }

    .history-entry-content {
      padding: 0 16px 16px 16px;
      border-top: 1px solid #e9ecef;
    }

    .history-snapshot {
      padding-top: 12px;
    }

    .snapshot-caption {
      font-size: 11px;
      font-weight: 600;
      color: #666;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      margin-bottom: 8px;
    }

    .snapshot-header {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 16px;
      margin-bottom: 16px;
      padding-bottom: 12px;
      border-bottom: 1px solid #eee;
    }

    .snapshot-title {
      margin: 0;
      font-size: 15px;
      font-weight: 600;
      color: #1a1a1a;
      flex: 1;
      overflow-wrap: anywhere;
    }

    .status-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      font-weight: 500;
      padding: 6px 12px;
      border-radius: 20px;
      flex-shrink: 0;
    }

    .status-chip .status-icon {
      font-size: 16px;
      width: 16px;
      height: 16px;
    }

    .decision-type-chip {
      display: inline-block;
      padding: 3px 10px;
      border-radius: 12px;
      background: #eef2ff;
      color: #3730a3;
      font-size: 12px;
      font-weight: 500;
    }

    .snapshot-field {
      margin-bottom: 12px;
      background: #f8f9fa;
      border-radius: 8px;
      padding: 12px 14px;
    }

    .snapshot-field:last-child {
      margin-bottom: 0;
    }

    .snapshot-label {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 11px;
      font-weight: 600;
      color: #666;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      margin-bottom: 6px;
    }

    .snapshot-label mat-icon {
      font-size: 14px;
      width: 14px;
      height: 14px;
      color: #9e9e9e;
    }

    .snapshot-value {
      font-size: 13px;
      color: #333;
      line-height: 1.6;
      white-space: pre-wrap;
      word-break: break-word;
    }

    .status-proposed { background-color: #fff3e0 !important; color: #e65100 !important; }
    .status-accepted { background-color: #e8f5e9 !important; color: #2e7d32 !important; }
    .status-archived { background-color: #eceff1 !important; color: #546e7a !important; }
    .status-superseded { background-color: #e3f2fd !important; color: #1565c0 !important; }
  `]
})
export class DecisionHistoryListComponent {
  @Input() set history(value: DecisionHistory[] | null | undefined) {
    this.rows = (value || []).map((item) => {
      const summary = historySummary(item, this.copy);
      return {
        item,
        summary,
        note: historyNote(item),
        who: this.whoOf(item),
        showStatusMove: this.showStatusMove(item, summary)
      };
    });
    if (value !== this.source) {
      // A new entry may have been added at the top: nothing stays expanded by position
      this.expandedIndex = null;
    }
    this.source = value || [];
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

  expandedIndex: number | null = null;
  rows: HistoryRow[] = [];
  private source: DecisionHistory[] = [];
  private formCopy: DecisionFormCopy = DECISION_FORM_COPY;

  readonly statusLabel = statusLabel;
  readonly statusIcon = statusIcon;

  toggle(index: number): void {
    this.expandedIndex = this.expandedIndex === index ? null : index;
  }

  /** Who, and the channel when it is not the web app: "Dana Okafor · via Slack". */
  whoOf(entry: DecisionHistory): string {
    const name = entry.changed_by ? (entry.changed_by.name || entry.changed_by.email) : '';
    return [name, historyChannelText(entry)].filter(Boolean).join(' · ');
  }

  /** A status move is shown with both statuses; a creation shows the status it was created with. */
  showStatusMove(entry: DecisionHistory, summary: HistorySummary): boolean {
    if (entry.event_type === 'created') {
      return !!summary.to;
    }
    return !!summary.from || !!summary.to;
  }
}
