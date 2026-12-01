import { Component, EventEmitter, Input, Output } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { StatusRules } from '../../models/decision.model';

/**
 * Shown in place of editing the text of a decision whose text is locked: why,
 * and the two ways to change it (reopen it, or record a decision that supersedes it).
 */
@Component({
  selector: 'app-decision-lock-notice',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule, MatTooltipModule],
  template: `
    <div class="lock-notice" role="note" data-testid="text-lock-notice">
      <mat-icon class="lock-icon">lock</mat-icon>
      <div class="lock-body">
        <p class="lock-reason" data-testid="text-lock-reason">{{ rules.text_locked_reason }}</p>
        <p class="lock-detail">The owner, spaces, type and relationships can still be changed.</p>
        @if (!readOnly) {
          <div class="lock-actions">
            @if (canReopen || rules.status === 'accepted') {
              <span [matTooltip]="canReopen ? '' : (rules.cannot_change_status_reason || '')">
                <button mat-stroked-button type="button" data-testid="lock-reopen-button"
                        [disabled]="!canReopen" (click)="reopen.emit()">
                  <mat-icon>lock_open</mat-icon>
                  Reopen
                </button>
              </span>
            }
            <button mat-stroked-button type="button" data-testid="lock-supersede-button" (click)="supersede.emit()">
              <mat-icon>note_add</mat-icon>
              Supersede
            </button>
          </div>
        }
      </div>
    </div>
  `,
  styles: [`
    .lock-notice {
      display: flex;
      align-items: flex-start;
      gap: 12px;
      padding: 12px 16px;
      margin: 0 0 16px;
      border-radius: 8px;
      background: #f1f5f9;
      border: 1px solid #cbd5e1;
      color: #1e293b;
    }

    .lock-icon {
      flex: 0 0 auto;
      color: #475569;
      margin-top: 2px;
    }

    .lock-body {
      flex: 1;
      min-width: 0;
    }

    .lock-reason {
      margin: 0;
      font-size: 14px;
      font-weight: 500;
      line-height: 1.5;
    }

    .lock-detail {
      margin: 2px 0 0;
      font-size: 13px;
      color: #475569;
      line-height: 1.45;
    }

    .lock-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 10px;
    }
  `]
})
export class DecisionLockNoticeComponent {
  @Input({ required: true }) rules!: StatusRules;
  @Input() readOnly = false;
  @Output() reopen = new EventEmitter<void>();
  @Output() supersede = new EventEmitter<void>();

  /** Reopening means moving it back to proposed, which the rules must allow this person. */
  get canReopen(): boolean {
    return this.rules.allowed_statuses.includes('proposed');
  }
}
