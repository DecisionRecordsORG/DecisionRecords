import { Component, EventEmitter, Input, Output } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { StatusRules } from '../../models/decision.model';

/**
 * Shown in place of editing the text of a decision whose text is locked: why,
 * and the two ways to change it (reopen it, or record a decision that supersedes it).
 */
@Component({
  selector: 'app-decision-lock-notice',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatIconModule],
  template: `
    <div class="lock-notice" role="note" data-testid="text-lock-notice">
      <mat-icon class="lock-icon">lock</mat-icon>
      <div class="lock-body">
        <p class="lock-reason" data-testid="text-lock-reason">{{ rules.text_locked_reason }}</p>
        <p class="lock-detail" data-testid="text-lock-detail">{{ stillChangeable }}</p>
        @if (!readOnly && (showReopen || canSupersede)) {
          <div class="lock-actions">
            @if (showReopen) {
              <button mat-stroked-button type="button" data-testid="lock-reopen-button"
                      [disabled]="!canReopen" (click)="reopen.emit()"
                      [attr.aria-describedby]="canReopen ? null : reopenReasonId">
                <mat-icon>lock_open</mat-icon>
                Reopen
              </button>
            }
            @if (canSupersede) {
              <button mat-stroked-button type="button" data-testid="lock-supersede-button" (click)="supersede.emit()">
                <mat-icon>note_add</mat-icon>
                Replace with a new decision
              </button>
            }
          </div>
          @if (showReopen && !canReopen && rules.cannot_change_status_reason) {
            <p class="lock-detail" [id]="reopenReasonId" data-testid="lock-reopen-reason">
              {{ rules.cannot_change_status_reason }}
            </p>
          }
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
  private static nextId = 0;

  @Input({ required: true }) rules!: StatusRules;
  @Input() readOnly = false;
  @Output() reopen = new EventEmitter<void>();
  @Output() supersede = new EventEmitter<void>();

  readonly reopenReasonId = `lock-reopen-reason-${DecisionLockNoticeComponent.nextId++}`;

  /** Reopening means moving it back to proposed, which the rules must allow this person. */
  get canReopen(): boolean {
    return this.rules.allowed_statuses.includes('proposed');
  }

  /** Reopen is offered for an accepted decision (disabled, with the reason, when this person may not). */
  get showReopen(): boolean {
    return this.canReopen || this.rules.status === 'accepted';
  }

  /** Offered only when the rules say a decision that supersedes this one may be recorded. */
  get canSupersede(): boolean {
    return this.rules.can_supersede === true;
  }

  /** What can still be changed: the owner only when this person may change it. */
  get stillChangeable(): string {
    return this.rules.can_change_owner === false
      ? 'The spaces, type and relationships can still be changed.'
      : 'The owner, spaces, type and relationships can still be changed.';
  }
}
