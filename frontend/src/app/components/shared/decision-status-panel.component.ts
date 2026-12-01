import { Component, EventEmitter, Input, Output } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterModule } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Observable, of } from 'rxjs';
import { Decision, DecisionStatus, StatusRules } from '../../models/decision.model';
import { openStatusDialog } from './status-change-dialog.component';
import { statusIcon, statusLabel } from './decision-status';

/**
 * The status of a decision as people see it on the decision page and in the
 * decision modal: the status, "Change status", and for a superseded decision
 * the decision that supersedes it, with "Undo".
 */
@Component({
  selector: 'app-decision-status-panel',
  standalone: true,
  imports: [CommonModule, RouterModule, MatButtonModule, MatIconModule, MatTooltipModule],
  template: `
    <div class="status-panel" data-testid="status-panel">
      <div class="status-row">
        <span class="status-label">Status</span>
        <span class="status-chip" [ngClass]="'status-' + decision.status" data-testid="decision-status">
          <mat-icon class="status-icon">{{ statusIcon(decision.status) }}</mat-icon>
          {{ statusLabel(decision.status) }}
        </span>

        @if (!readOnly && rules) {
          <span class="change-status-wrapper"
                [matTooltip]="rules.can_change_status ? '' : (rules.cannot_change_status_reason || '')">
            <button mat-stroked-button type="button" data-testid="change-status-button"
                    (click)="changeStatus()" [disabled]="!rules.can_change_status"
                    [attr.aria-describedby]="rules.can_change_status || rules.can_undo_supersede ? null : reasonId">
              <mat-icon>published_with_changes</mat-icon>
              Change status
            </button>
          </span>
        }
      </div>

      @if (rules && rules.superseded_by.length > 0) {
        <div class="superseded-line" data-testid="superseded-line">
          <mat-icon>swap_horiz</mat-icon>
          <span>
            Superseded by
            @for (ref of rules.superseded_by; track ref.id; let last = $last) {
              <a [routerLink]="['/', tenant, 'decision', ref.id]" [attr.title]="ref.title"
                 data-testid="superseded-by-link">{{ ref.display_id }}</a>@if (!last) {, }
            }
          </span>
          @if (!readOnly && rules.can_undo_supersede) {
            <button mat-button color="primary" type="button" class="undo-button"
                    data-testid="undo-supersede-button" (click)="undoSupersede()">
              <mat-icon>undo</mat-icon>
              Undo
            </button>
          }
        </div>
        @if (!readOnly && !rules.can_undo_supersede) {
          <p class="status-reason" [id]="reasonId" data-testid="undo-supersede-who">{{ undoWhoText }}</p>
        }
      }

      @if (rules && rules.superseded_without_link) {
        <p class="status-reason" data-testid="superseded-without-link">
          No decision is linked as its replacement.
        </p>
      }

      @if (!readOnly && rules && rules.superseded_by.length === 0 && !rules.can_change_status && rules.cannot_change_status_reason) {
        <p class="status-reason" [id]="reasonId" data-testid="change-status-reason">
          {{ rules.cannot_change_status_reason }}
        </p>
      }
    </div>
  `,
  styles: [`
    .status-panel {
      display: flex;
      flex-direction: column;
      gap: 8px;
      margin-bottom: 16px;
    }

    .status-row {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }

    .status-label {
      font-size: 12px;
      font-weight: 600;
      color: #666;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }

    .status-chip {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 13px;
      font-weight: 500;
      padding: 6px 12px;
      border-radius: 20px;
    }

    .status-chip .status-icon {
      font-size: 16px;
      width: 16px;
      height: 16px;
    }

    .change-status-wrapper {
      display: inline-block;
    }

    .superseded-line {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
      font-size: 14px;
      color: #1565c0;
    }

    .superseded-line > mat-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
    }

    .superseded-line a {
      color: #1565c0;
      font-weight: 600;
    }

    .undo-button {
      margin-left: 4px;
    }

    .status-reason {
      margin: 0;
      font-size: 13px;
      line-height: 1.45;
      color: #555;
    }

    .status-proposed { background-color: #fff3e0; color: #e65100; }
    .status-accepted { background-color: #e8f5e9; color: #2e7d32; }
    .status-archived { background-color: #eceff1; color: #546e7a; }
    .status-superseded { background-color: #e3f2fd; color: #1565c0; }
  `]
})
export class DecisionStatusPanelComponent {
  private static nextId = 0;

  @Input({ required: true }) decision!: Decision;
  @Input() tenant = '';
  /** A master account sees the status but cannot change it. */
  @Input() readOnly = false;
  /**
   * Called before Change status and Undo open their dialog: the host saves or discards
   * unsaved edits first, as the person chooses, and gives the decision to act on (null:
   * stop). Without it the panel acts on `decision`.
   */
  @Input() beforeAction: (() => Observable<Decision | null>) | null = null;
  /** The decision after a status change or an undone supersede. */
  @Output() decisionChange = new EventEmitter<Decision>();

  readonly statusLabel = statusLabel;
  readonly statusIcon = statusIcon;
  readonly reasonId = `change-status-reason-${DecisionStatusPanelComponent.nextId++}`;

  constructor(private dialog: MatDialog, private snackBar: MatSnackBar) {}

  get rules(): StatusRules | undefined {
    return this.decision?.status_rules;
  }

  /** Who may undo the supersede, for a person who may not (the Undo button would say it otherwise). */
  get undoWhoText(): string {
    const ref = this.rules?.superseded_by[0]?.display_id;
    const who = this.rules?.settings?.status_change_authority === 'owner_and_stewards'
      ? "this decision's owner, an admin or a steward"
      : 'an admin or a steward';
    const how = ref ? ` by removing the link from ${ref}` : '';
    return `Only ${who} can undo this${how}.`;
  }

  /** The decision to act on once the host has dealt with unsaved edits (null: the person cancelled). */
  private ready(): Observable<Decision | null> {
    return this.beforeAction ? this.beforeAction() : of(this.decision);
  }

  changeStatus(preset?: DecisionStatus): void {
    if (!this.rules?.can_change_status) {
      return;
    }
    this.ready().subscribe((decision) => {
      // Saving may have changed what this person may do: the saved decision's rules decide
      if (!decision?.status_rules?.can_change_status) {
        return;
      }
      openStatusDialog(this.dialog, { mode: 'change', decision, preset }).subscribe((result) => {
        if (result) {
          this.snackBar.open(result.message, 'Close', { duration: 4000 });
          this.decisionChange.emit(result.decision);
        }
      });
    });
  }

  undoSupersede(): void {
    this.ready().subscribe((decision) => {
      if (!decision?.status_rules?.can_undo_supersede) {
        return;
      }
      openStatusDialog(this.dialog, { mode: 'undo', decision }).subscribe((result) => {
        if (result) {
          this.snackBar.open(result.message, 'Close', { duration: 4000 });
          this.decisionChange.emit(result.decision);
        }
      });
    });
  }
}
