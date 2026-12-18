import { Component } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable, tap } from 'rxjs';
import { MatDialog, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { SpaceService } from '../../services/space.service';
import { Space } from '../../models/decision.model';

/** The second line under a greyed "New space…" entry, for people who cannot create one. */
export const NEW_SPACE_NOT_ALLOWED = 'Admins and stewards can create spaces.';

/** The longest name the server takes. */
export const SPACE_NAME_MAX_LENGTH = 255;

/**
 * Open the dialog; the observable gives the space as the server created it,
 * or undefined on Cancel.
 *
 * `returnFocusTo`: where focus goes when the dialog closes, created or not.
 * Opened from a menu item, the element focused at opening is the item, which
 * is gone once the menu closes, so the dialog's own focus restoring would
 * leave focus on the page body.
 */
export function openNewSpaceDialog(dialog: MatDialog, returnFocusTo?: () => void): Observable<Space | undefined> {
  const ref = dialog.open<NewSpaceDialogComponent, void, Space>(NewSpaceDialogComponent, {
    width: '480px',
    maxWidth: '95vw',
    autoFocus: 'first-tabbable',
    restoreFocus: !returnFocusTo
  });
  if (!returnFocusTo) {
    return ref.afterClosed();
  }
  return ref.afterClosed().pipe(tap(() => returnFocusTo()));
}

/**
 * The spaces with a newly created one in its place (the default first, then
 * by name, as GET /api/spaces orders them), so the screen can use the new
 * space at once, whether or not the reload of the list that follows works.
 */
export function withNewSpace(spaces: Space[], space: Space): Space[] {
  if (spaces.some(existing => existing.id === space.id)) return spaces;
  return [...spaces, space].sort((a, b) =>
    Number(b.is_default) - Number(a.is_default) || a.name.localeCompare(b.name));
}

/**
 * The small "New space" dialog opened from the decision list's Space menu and
 * from the Spaces field on the decision form. Only admins and stewards reach
 * it; the server decides again (POST /api/spaces). A refusal, such as a name
 * that is taken, is shown here and the dialog stays open.
 */
@Component({
  selector: 'app-new-space-dialog',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatDialogModule,
    MatButtonModule,
    MatIconModule,
    MatFormFieldModule,
    MatInputModule,
    MatProgressSpinnerModule
  ],
  template: `
    <div class="dialog-header">
      <mat-icon aria-hidden="true">folder</mat-icon>
      <h2 mat-dialog-title id="new-space-title">New space</h2>
    </div>
    <form (ngSubmit)="submit()" #spaceForm="ngForm" data-testid="new-space-dialog">
      <mat-dialog-content>
        <mat-form-field appearance="outline" class="full-width" hideRequiredMarker>
          <mat-label>Name</mat-label>
          <input matInput name="name" data-testid="new-space-name" required [pattern]="nonBlank"
                 [(ngModel)]="name" #nameModel="ngModel" [maxlength]="nameMaxLength"
                 [disabled]="saving" (ngModelChange)="error = null" autocomplete="off">
          @if (nameModel.touched && !name.trim()) {
            <mat-error>Enter a name for the space.</mat-error>
          }
        </mat-form-field>

        <mat-form-field appearance="outline" class="full-width" subscriptSizing="dynamic">
          <mat-label>Description</mat-label>
          <textarea matInput name="description" rows="3" data-testid="new-space-description"
                    [(ngModel)]="description" [disabled]="saving"></textarea>
          <mat-hint>What belongs in this space? People and AI agents choose a space by this.</mat-hint>
        </mat-form-field>

        @if (error) {
          <div class="refusal" role="alert" data-testid="new-space-error">
            <mat-icon aria-hidden="true">error_outline</mat-icon>
            <span>{{ error }}</span>
          </div>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" data-testid="new-space-cancel" (click)="cancel()" [disabled]="saving">Cancel</button>
        <button mat-flat-button color="primary" type="submit" data-testid="new-space-submit" [disabled]="!canSubmit">
          @if (saving) {
            <mat-spinner diameter="18"></mat-spinner>
          }
          Create space
        </button>
      </mat-dialog-actions>
    </form>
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
      padding: 0;
      font-size: 20px;
      font-weight: 600;
      color: #1a1a1a;
      font-family: 'Plus Jakarta Sans', sans-serif;
    }

    .dialog-header h2::before {
      display: none;
    }

    mat-dialog-content {
      padding: 20px 24px 8px !important;
    }

    .full-width {
      width: 100%;
    }

    .full-width + .full-width {
      margin-top: 4px;
    }

    .refusal {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 12px 0 4px;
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
  `]
})
export class NewSpaceDialogComponent {
  readonly nameMaxLength = SPACE_NAME_MAX_LENGTH;
  /** A name must have something in it besides spaces. */
  readonly nonBlank = /\S/;

  name = '';
  description = '';
  error: string | null = null;
  saving = false;

  constructor(
    private dialogRef: MatDialogRef<NewSpaceDialogComponent, Space>,
    private spaceService: SpaceService
  ) {}

  get canSubmit(): boolean {
    return !this.saving && this.name.trim().length > 0;
  }

  submit(): void {
    if (!this.canSubmit) return;
    this.saving = true;
    this.error = null;
    // Escape or a click beside the dialog must not close it while the space is being created
    this.dialogRef.disableClose = true;
    const description = this.description.trim();
    this.spaceService.createSpace({
      name: this.name.trim(),
      ...(description ? { description } : {})
    }).subscribe({
      next: (space) => {
        this.saving = false;
        this.dialogRef.close(space);
      },
      error: (err: HttpErrorResponse) => {
        this.saving = false;
        this.dialogRef.disableClose = false;
        const serverMessage = err?.error && typeof err.error === 'object' ? err.error.error : null;
        this.error = typeof serverMessage === 'string' && serverMessage
          ? serverMessage
          : 'The space could not be created. Try again.';
      }
    });
  }

  cancel(): void {
    this.dialogRef.close();
  }
}
