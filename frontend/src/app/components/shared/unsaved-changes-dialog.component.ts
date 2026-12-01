import { Component } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatIconModule } from '@angular/material/icon';
import { Observable } from 'rxjs';
import { map } from 'rxjs/operators';

/** What the person chose: save the edits first, throw them away, or do nothing. */
export type UnsavedChangesChoice = 'save' | 'discard' | 'cancel';

/**
 * Asked before an action that would replace what is in the form (Change status,
 * Undo, Reopen, Supersede) while the form has edits that are not saved: the
 * edits are never overwritten or dropped without the person choosing.
 */
@Component({
  selector: 'app-unsaved-changes-dialog',
  standalone: true,
  imports: [MatDialogModule, MatButtonModule, MatIconModule],
  template: `
    <div class="dialog-header">
      <mat-icon>edit_note</mat-icon>
      <h2 mat-dialog-title>Unsaved changes</h2>
    </div>
    <mat-dialog-content>
      <p data-testid="unsaved-changes-message">You have unsaved changes. Save them or discard them first.</p>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-stroked-button type="button" data-testid="unsaved-changes-cancel" (click)="close('cancel')">
        Cancel
      </button>
      <button mat-stroked-button color="warn" type="button" data-testid="unsaved-changes-discard"
              (click)="close('discard')">
        Discard
      </button>
      <button mat-flat-button color="primary" type="button" data-testid="unsaved-changes-save"
              (click)="close('save')">
        Save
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
      color: #3b82f6;
    }

    .dialog-header h2 {
      margin: 0;
      font-size: 20px;
      font-weight: 600;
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
    }
  `]
})
export class UnsavedChangesDialogComponent {
  constructor(private dialogRef: MatDialogRef<UnsavedChangesDialogComponent, UnsavedChangesChoice>) {}

  close(choice: UnsavedChangesChoice): void {
    this.dialogRef.close(choice);
  }
}

/** Ask whether to save or discard unsaved edits; closing the dialog any other way is Cancel. */
export function openUnsavedChangesDialog(dialog: MatDialog): Observable<UnsavedChangesChoice> {
  return dialog.open<UnsavedChangesDialogComponent, void, UnsavedChangesChoice>(UnsavedChangesDialogComponent, {
    width: '460px',
    maxWidth: '95vw',
    autoFocus: 'dialog'
  }).afterClosed().pipe(map((choice) => choice ?? 'cancel'));
}
