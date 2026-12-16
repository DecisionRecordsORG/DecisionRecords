import { Component, Inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { MatDialog, MatDialogModule, MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatRadioModule } from '@angular/material/radio';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable } from 'rxjs';
import { DecisionService } from '../../services/decision.service';
import { Decision, DecisionRefusal, DecisionStatus, StatusRules } from '../../models/decision.model';
import { STATUS_EXPLANATIONS, statusIcon, statusLabel } from './decision-status';

/**
 * What the dialog does:
 * - 'change': choose one of the statuses allowed from here, with a note.
 * - 'undo': undo the replacement (remove the supersedes link from the newer decision), with a note.
 */
export type StatusDialogMode = 'change' | 'undo';

export interface StatusChangeDialogData {
  mode: StatusDialogMode;
  decision: Decision;
  /** Preselect this status (Reopen presets 'proposed'). */
  preset?: DecisionStatus;
}

/** The dialog closes with the decision as the server returned it, or undefined when nothing changed. */
export type StatusChangeDialogResult = { decision: Decision; message: string } | undefined;

export const NOTE_MAX_LENGTH = 500;

/** Open the dialog; the observable gives the updated decision, or undefined on Cancel. */
export function openStatusDialog(dialog: MatDialog, data: StatusChangeDialogData): Observable<StatusChangeDialogResult> {
  return dialog.open(StatusChangeDialogComponent, {
    data,
    width: '520px',
    maxWidth: '95vw',
    autoFocus: 'first-tabbable'
  }).afterClosed();
}

@Component({
  selector: 'app-status-change-dialog',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatDialogModule,
    MatButtonModule,
    MatIconModule,
    MatFormFieldModule,
    MatInputModule,
    MatRadioModule,
    MatProgressSpinnerModule
  ],
  template: `
    <div class="dialog-header">
      <mat-icon>{{ isUndo ? 'undo' : 'published_with_changes' }}</mat-icon>
      <h2 mat-dialog-title>{{ isUndo ? 'Undo the replacement' : 'Change status' }}</h2>
    </div>
    <mat-dialog-content data-testid="status-dialog">
      @if (isUndo) {
        <p class="intro">
          {{ displayId }} is replaced by {{ supersededByText }}.
          Undoing removes that link, and {{ displayId }} gets back the status it had before.
        </p>
      } @else {
        <p class="intro">
          {{ displayId }} is
          <span class="status-chip" [ngClass]="'status-' + rules.status">
            <mat-icon class="status-icon">{{ statusIcon(rules.status) }}</mat-icon>{{ statusLabel(rules.status) }}</span>.
          Choose its new status.
        </p>

        @if (rules.allowed_statuses.length > 0) {
          <mat-radio-group class="status-options" [(ngModel)]="selected" aria-label="New status"
                           data-testid="status-options" [disabled]="saving">
            @for (status of rules.allowed_statuses; track status) {
              <mat-radio-button [value]="status" class="status-option" [attr.data-testid]="'status-option-' + status">
                <span class="option-label">
                  <mat-icon class="option-icon" [ngClass]="'icon-' + status">{{ statusIcon(status) }}</mat-icon>
                  {{ optionLabel(status) }}
                </span>
                <span class="option-explanation">{{ optionExplanation(status) }}</span>
              </mat-radio-button>
            }
          </mat-radio-group>
        } @else {
          <p class="no-options" data-testid="status-no-options">
            {{ rules.cannot_change_status_reason || 'The status cannot be changed from here.' }}
          </p>
        }
      }

      <mat-form-field appearance="outline" class="full-width note-field" subscriptSizing="dynamic">
        <mat-label>{{ noteRequired ? 'Note (required)' : 'Note (optional)' }}</mat-label>
        <textarea matInput rows="3" data-testid="status-note"
                  [(ngModel)]="note" [maxlength]="maxLength" [required]="noteRequired"
                  [disabled]="saving"
                  [placeholder]="isUndo ? 'For example: linked by mistake' : 'For example: agreed at the review on 28 November'"></textarea>
        <mat-hint>{{ noteRequired ? 'Your organisation asks for a reason with every status change.' : 'Say why in a sentence. It is kept in the history.' }}</mat-hint>
        <mat-hint align="end">{{ note.length }} / {{ maxLength }}</mat-hint>
      </mat-form-field>

      @if (error) {
        <div class="refusal" role="alert" data-testid="status-dialog-error">
          <mat-icon>error_outline</mat-icon>
          <span>{{ error }}</span>
        </div>
      }
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-stroked-button type="button" (click)="cancel()" [disabled]="saving">Cancel</button>
      <button mat-flat-button color="primary" type="button" data-testid="status-dialog-submit"
              (click)="submit()" [disabled]="!canSubmit">
        @if (saving) {
          <mat-spinner diameter="18"></mat-spinner>
        }
        {{ isUndo ? 'Undo the replacement' : 'Change status' }}
      </button>
    </mat-dialog-actions>
  `,
  styles: [`
    .dialog-header {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 20px 24px 0;
    }

    .dialog-header mat-icon {
      font-size: 28px;
      width: 28px;
      height: 28px;
      color: #3b82f6;
    }

    .dialog-header h2 {
      margin: 0;
      font-size: 20px;
      font-weight: 600;
      color: #1a1a1a;
      font-family: 'Plus Jakarta Sans', sans-serif;
    }

    mat-dialog-content {
      padding: 16px 24px 8px !important;
    }

    .intro {
      margin: 0 0 12px;
      font-size: 15px;
      line-height: 1.6;
      color: #374151;
    }

    .status-chip {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 13px;
      font-weight: 500;
      padding: 2px 10px;
      border-radius: 20px;
      vertical-align: middle;
    }

    .status-chip .status-icon {
      font-size: 15px;
      width: 15px;
      height: 15px;
    }

    .status-options {
      display: flex;
      flex-direction: column;
      gap: 6px;
      margin-bottom: 16px;
    }

    .status-option {
      padding: 6px 8px;
      border: 1px solid #e5e7eb;
      border-radius: 8px;
    }

    /* The whole row chooses the status, not only the words */
    .status-option ::ng-deep .mdc-form-field {
      width: 100%;
    }

    .status-option ::ng-deep .mdc-form-field > label {
      flex: 1;
      cursor: pointer;
    }

    .option-label {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-weight: 500;
      color: #1a1a1a;
    }

    .option-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
    }

    .icon-proposed { color: #e65100; }
    .icon-accepted { color: #2e7d32; }
    .icon-archived { color: #546e7a; }

    .option-explanation {
      display: block;
      font-size: 13px;
      color: #4b5563;
      line-height: 1.4;
      margin-top: 2px;
    }

    .no-options {
      margin: 0 0 16px;
      padding: 10px 12px;
      border-radius: 8px;
      background: #f3f4f6;
      color: #374151;
      font-size: 14px;
      line-height: 1.5;
    }

    .full-width {
      width: 100%;
    }

    .note-field {
      margin-bottom: 8px;
    }

    .refusal {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 4px 0 8px;
      padding: 10px 12px;
      border-radius: 8px;
      background: #fef2f2;
      border: 1px solid #fecaca;
      color: #991b1b;
      font-size: 14px;
      line-height: 1.5;
    }

    .refusal mat-icon {
      flex: 0 0 auto;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    mat-dialog-actions {
      padding: 16px 24px !important;
      gap: 12px;
      border-top: 1px solid #e5e7eb;
      background: #f9fafb;
    }

    mat-dialog-actions mat-spinner {
      display: inline-block;
      margin-right: 6px;
      vertical-align: middle;
    }

    .status-proposed { background-color: #fff3e0; color: #e65100; }
    .status-accepted { background-color: #e8f5e9; color: #2e7d32; }
    .status-archived { background-color: #eceff1; color: #546e7a; }
    .status-superseded { background-color: #e3f2fd; color: #1565c0; }
  `]
})
export class StatusChangeDialogComponent {
  readonly statusLabel = statusLabel;
  readonly statusIcon = statusIcon;

  rules: StatusRules;
  selected: DecisionStatus | null = null;
  note = '';
  error: string | null = null;
  saving = false;
  // A refusal said a note is needed although the rules had not (the setting changed meanwhile)
  private noteDemanded = false;

  constructor(
    private dialogRef: MatDialogRef<StatusChangeDialogComponent, StatusChangeDialogResult>,
    @Inject(MAT_DIALOG_DATA) public data: StatusChangeDialogData,
    private decisionService: DecisionService
  ) {
    this.rules = data.decision.status_rules as StatusRules;
    const preset = data.preset;
    if (preset && this.rules.allowed_statuses.includes(preset)) {
      this.selected = preset;
    } else if (this.rules.allowed_statuses.length === 1) {
      this.selected = this.rules.allowed_statuses[0];
    }
  }

  get isUndo(): boolean {
    return this.data.mode === 'undo';
  }

  get displayId(): string {
    return this.data.decision.display_id || `ADR-${this.data.decision.id}`;
  }

  get supersededByText(): string {
    return this.rules.superseded_by.map((ref) => ref.display_id).join(', ') || 'another decision';
  }

  get maxLength(): number {
    return this.rules.note_max_length || NOTE_MAX_LENGTH;
  }

  get noteRequired(): boolean {
    return this.rules.note_required || this.noteDemanded;
  }

  get canSubmit(): boolean {
    if (this.saving) {
      return false;
    }
    if (this.noteRequired && !this.note.trim()) {
      return false;
    }
    if (this.note.length > this.maxLength) {
      return false;
    }
    return this.isUndo || !!this.selected;
  }

  /** "Reopen" reads better than "Proposed" when the decision was agreed or retired. */
  optionLabel(status: DecisionStatus): string {
    if (status === 'proposed' && this.rules.status !== 'proposed') {
      return 'Proposed (reopen it)';
    }
    return statusLabel(status);
  }

  optionExplanation(status: DecisionStatus): string {
    return STATUS_EXPLANATIONS[status];
  }

  cancel(): void {
    this.dialogRef.close(undefined);
  }

  submit(): void {
    if (!this.canSubmit) {
      return;
    }
    this.saving = true;
    this.error = null;
    const id = this.data.decision.id;
    if (this.isUndo) {
      this.decisionService.undoSupersede(id, this.note).subscribe({
        next: (response) => this.dialogRef.close({ decision: response.decision, message: response.message }),
        error: (err) => this.refused(err)
      });
      return;
    }
    this.decisionService.changeStatus(id, this.selected as DecisionStatus, this.note).subscribe({
      next: (response) => this.dialogRef.close({ decision: response.decision, message: response.message }),
      error: (err) => this.refused(err)
    });
  }

  /** Show the server's sentence, and refresh what may be chosen when the rules changed under us. */
  private refused(err: HttpErrorResponse): void {
    this.saving = false;
    const refusal = (err?.error || {}) as DecisionRefusal;
    this.error = refusal.error || 'The status could not be changed. Try again, or reload the page.';
    if (refusal.code === 'note_required') {
      this.noteDemanded = true;
      this.rules = { ...this.rules, note_required: true };
    }
    if (err?.status === 403 || err?.status === 409) {
      this.decisionService.getStatusRules(this.data.decision.id).subscribe({
        next: (rules) => {
          this.rules = { ...rules, note_required: rules.note_required || this.noteDemanded };
          if (this.selected && !rules.allowed_statuses.includes(this.selected)) {
            this.selected = null;
          }
        },
        error: () => {}
      });
    }
  }
}
