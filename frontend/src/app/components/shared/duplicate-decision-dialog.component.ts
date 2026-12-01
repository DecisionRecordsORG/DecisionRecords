import { Component, Inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatDialog, MatDialogModule, MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { Observable } from 'rxjs';
import { DecisionRefusal } from '../../models/decision.model';

export interface DuplicateDecisionDialogData {
  existingId: number;
  existingDisplayId: string;
}

/** 'open': go to the existing decision; 'create': create this one anyway; undefined: go back to the form. */
export type DuplicateDecisionChoice = 'open' | 'create' | undefined;

/** The refusal of a create because the same title was created a moment ago, or null. */
export function duplicateRefusal(error: unknown): DuplicateDecisionDialogData | null {
  const refusal = (error as { error?: DecisionRefusal } | null)?.error;
  if (refusal?.code !== 'duplicate' || typeof refusal.existing_id !== 'number') {
    return null;
  }
  return {
    existingId: refusal.existing_id,
    existingDisplayId: refusal.existing_display_id || `ADR-${refusal.existing_id}`
  };
}

export function openDuplicateDialog(dialog: MatDialog, data: DuplicateDecisionDialogData): Observable<DuplicateDecisionChoice> {
  return dialog.open(DuplicateDecisionDialogComponent, {
    data, width: '480px', maxWidth: '95vw', ariaLabelledBy: 'duplicate-dialog-title'
  }).afterClosed();
}

@Component({
  selector: 'app-duplicate-decision-dialog',
  standalone: true,
  imports: [CommonModule, MatDialogModule, MatButtonModule, MatIconModule],
  template: `
    <div class="dialog-header">
      <mat-icon>content_copy</mat-icon>
      <!-- Not mat-dialog-title: that keeps the title on one line and cuts it off -->
      <h2 id="duplicate-dialog-title" data-testid="duplicate-dialog-title">
        {{ data.existingDisplayId }} with this title was created a moment ago
      </h2>
    </div>
    <mat-dialog-content data-testid="duplicate-dialog">
      <p>
        It may be the same decision, saved twice. Open it to check, or create this one anyway
        if it is a different decision.
      </p>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" (click)="choose(undefined)">Back to the form</button>
      <button mat-stroked-button type="button" data-testid="duplicate-create-anyway" (click)="choose('create')">
        Create anyway
      </button>
      <button mat-flat-button color="primary" type="button" data-testid="duplicate-open-it" (click)="choose('open')">
        Open it
      </button>
    </mat-dialog-actions>
  `,
  styles: [`
    .dialog-header {
      display: flex;
      align-items: flex-start;
      gap: 12px;
      padding: 20px 24px 0;
    }

    .dialog-header mat-icon {
      flex: 0 0 auto;
      font-size: 28px;
      width: 28px;
      height: 28px;
      color: #3b82f6;
    }

    .dialog-header h2 {
      margin: 0;
      padding: 0;
      font-size: 18px;
      line-height: 1.4;
      font-weight: 600;
      color: #1a1a1a;
      font-family: 'Plus Jakarta Sans', sans-serif;
    }

    mat-dialog-content {
      padding: 12px 24px 20px !important;
    }

    mat-dialog-content p {
      margin: 0;
      font-size: 15px;
      line-height: 1.6;
      color: #374151;
    }

    mat-dialog-actions {
      padding: 16px 24px !important;
      gap: 8px;
      border-top: 1px solid #e5e7eb;
      background: #f9fafb;
    }
  `]
})
export class DuplicateDecisionDialogComponent {
  constructor(
    private dialogRef: MatDialogRef<DuplicateDecisionDialogComponent, DuplicateDecisionChoice>,
    @Inject(MAT_DIALOG_DATA) public data: DuplicateDecisionDialogData
  ) {}

  choose(choice: DuplicateDecisionChoice): void {
    this.dialogRef.close(choice);
  }
}
