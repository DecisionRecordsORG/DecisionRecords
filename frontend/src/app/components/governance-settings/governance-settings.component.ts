import { Component, OnInit } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { HttpErrorResponse } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatRadioModule } from '@angular/material/radio';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { AdminService } from '../../services/admin.service';
import { AcceptedTextPolicy, GovernanceSettings, StatusChangeAuthority } from '../../models/decision.model';

interface Choice<T> {
  value: T;
  label: string;
  explanation: string;
  recommended?: boolean;
}

/**
 * "Governance" in Organisation settings (admins only): who may change a
 * decision's status, whether a reason is required, and whether agreed
 * decisions are locked. The server checks every rule; this page sets them.
 */
@Component({
  selector: 'app-governance-settings',
  standalone: true,
  imports: [
    CommonModule,
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatRadioModule,
    MatSlideToggleModule,
    MatSnackBarModule
  ],
  template: `
    <mat-card class="config-card" data-testid="governance-card">
      <mat-card-header>
        <mat-card-title>
          <mat-icon>gavel</mat-icon>
          Decision rules
        </mat-card-title>
      </mat-card-header>
      <mat-card-content>
        <p class="intro">
          These rules apply in the web app, Slack, Teams and AI clients alike. Every status change is kept in
          the decision's change history.
        </p>
        <p class="recommendation" data-testid="governance-recommendation">
          <mat-icon>verified</mat-icon>
          <span>
            For organisations that record approvals (for example with the Controlled change or Investment and
            approval templates), we recommend: the owner, admins and stewards; a reason for every status change;
            and agreed decisions locked. Then "Accepted" means someone with the right to decide agreed, and the
            text is what they agreed to.
          </span>
        </p>

        @if (loading) {
          <div class="loading"><mat-spinner diameter="40"></mat-spinner></div>
        } @else if (loadError) {
          <p class="error" role="alert" data-testid="governance-error">{{ loadError }}</p>
        } @else if (settings) {
          <section class="setting" aria-labelledby="governance-authority-title">
            <h3 id="governance-authority-title">Who may change a decision's status</h3>
            <p class="setting-hint">
              This covers accepting, archiving and reopening a decision, creating one directly as accepted,
              and linking or unlinking a decision that supersedes it. Anyone in the organisation can still
              propose decisions and comment.
            </p>
            <mat-radio-group class="choices" [(ngModel)]="settings.status_change_authority"
                             aria-labelledby="governance-authority-title" data-testid="governance-authority">
              @for (choice of authorityChoices; track choice.value) {
                <mat-radio-button [value]="choice.value" class="choice"
                                  [attr.data-testid]="'governance-authority-' + choice.value">
                  <span class="choice-label">
                    {{ choice.label }}
                    @if (choice.recommended) {
                      <span class="recommended">Recommended for approvals</span>
                    }
                  </span>
                  <span class="choice-explanation">{{ choice.explanation }}</span>
                </mat-radio-button>
              }
            </mat-radio-group>
          </section>

          <section class="setting" aria-labelledby="governance-note-title">
            <h3 id="governance-note-title">Require a reason for every status change</h3>
            <mat-slide-toggle [(ngModel)]="settings.status_change_note_required" data-testid="governance-note-required"
                              aria-labelledby="governance-note-title">
              {{ settings.status_change_note_required ? 'Required' : 'Optional' }}
            </mat-slide-toggle>
            <span class="recommended inline">Recommended for approvals: required</span>
            <p class="setting-hint">
              When it is required, people must say in a sentence why the status changes, for example
              "Agreed at the review on 28 November". AI clients always have to give a reason.
            </p>
          </section>

          <section class="setting" aria-labelledby="governance-text-title">
            <h3 id="governance-text-title">Agreed decisions</h3>
            <mat-radio-group class="choices" [(ngModel)]="settings.accepted_text_policy"
                             aria-labelledby="governance-text-title" data-testid="governance-text-policy">
              @for (choice of textChoices; track choice.value) {
                <mat-radio-button [value]="choice.value" class="choice"
                                  [attr.data-testid]="'governance-text-' + choice.value">
                  <span class="choice-label">
                    {{ choice.label }}
                    @if (choice.recommended) {
                      <span class="recommended">Recommended for approvals</span>
                    }
                  </span>
                  <span class="choice-explanation">{{ choice.explanation }}</span>
                </mat-radio-button>
              }
            </mat-radio-group>
          </section>
        }
      </mat-card-content>
      @if (settings && !loadError) {
        <mat-card-actions>
          <button mat-flat-button color="primary" data-testid="governance-save"
                  (click)="save()" [disabled]="saving || !hasChanges">
            <mat-spinner diameter="20" *ngIf="saving"></mat-spinner>
            <mat-icon *ngIf="!saving">save</mat-icon>
            <span *ngIf="!saving">Save decision rules</span>
          </button>
        </mat-card-actions>
      }
    </mat-card>
  `,
  styles: [`
    .intro {
      margin: 0 0 12px;
      color: #374151;
      line-height: 1.5;
    }

    .recommendation {
      display: flex;
      align-items: flex-start;
      gap: 10px;
      margin: 0 0 20px;
      padding: 12px 14px;
      border-radius: 8px;
      background: #eff6ff;
      border: 1px solid #bfdbfe;
      color: #1e3a8a;
      font-size: 14px;
      line-height: 1.5;
    }

    .recommendation mat-icon {
      flex: 0 0 auto;
      color: #2563eb;
    }

    .setting {
      padding: 16px 0;
      border-top: 1px solid #e5e7eb;
    }

    .setting h3 {
      margin: 0 0 6px;
      font-size: 15px;
      font-weight: 600;
      color: #1a1a1a;
    }

    .setting-hint {
      margin: 8px 0 0;
      font-size: 13px;
      color: #4b5563;
      line-height: 1.5;
    }

    .setting h3 + .setting-hint {
      margin: 0 0 12px;
    }

    .choices {
      display: flex;
      flex-direction: column;
      gap: 8px;
    }

    .choice {
      padding: 6px 8px;
      border: 1px solid #e5e7eb;
      border-radius: 8px;
    }

    /* The whole row chooses the option, not only the words */
    .choice ::ng-deep .mdc-form-field {
      width: 100%;
    }

    .choice ::ng-deep .mdc-form-field > label {
      flex: 1;
      cursor: pointer;
    }

    .choice-label {
      display: inline-flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      font-weight: 500;
      color: #1a1a1a;
    }

    .choice-explanation {
      display: block;
      margin-top: 2px;
      font-size: 13px;
      color: #4b5563;
      line-height: 1.45;
    }

    .recommended {
      display: inline-block;
      padding: 2px 8px;
      border-radius: 10px;
      background: #e8f5e9;
      color: #1b5e20;
      font-size: 12px;
      font-weight: 500;
    }

    .recommended.inline {
      margin-left: 12px;
    }

    .loading {
      display: flex;
      justify-content: center;
      padding: 24px;
    }

    .error {
      color: #c62828;
    }

    button mat-spinner {
      display: inline-block;
      margin-right: 8px;
    }
  `]
})
export class GovernanceSettingsComponent implements OnInit {
  readonly authorityChoices: Choice<StatusChangeAuthority>[] = [
    {
      value: 'members',
      label: 'Every member',
      explanation: 'Anyone in the organisation can accept, archive or reopen any decision. This is how it works by default.'
    },
    {
      value: 'owner_and_stewards',
      label: "The decision's owner, admins and stewards",
      explanation: 'The person named as owner of a decision can change its status, as can admins and stewards. '
        + 'The owner is assigned by an admin or a steward.',
      recommended: true
    },
    {
      value: 'stewards',
      label: 'Admins and stewards only',
      explanation: 'Only admins and stewards can change a status. Others propose, and ask one of them.'
    }
  ];

  readonly textChoices: Choice<AcceptedTextPolicy>[] = [
    {
      value: 'editable',
      label: 'Editable',
      explanation: 'The text of a decision can be edited whatever its status. Each edit is kept in the change history.'
    },
    {
      value: 'locked',
      label: 'Locked',
      explanation: 'Once a decision is accepted, archived or superseded, its title, context, decision and consequences '
        + 'cannot be edited. To change an accepted decision, reopen it (set it back to proposed), edit it and accept it '
        + 'again, or record a new decision that supersedes it. The owner, spaces, type and relationships stay editable.',
      recommended: true
    }
  ];

  loading = true;
  saving = false;
  loadError: string | null = null;
  settings: GovernanceSettings | null = null;
  private saved: GovernanceSettings | null = null;

  constructor(private adminService: AdminService, private snackBar: MatSnackBar) {}

  ngOnInit(): void {
    this.adminService.getGovernance().subscribe({
      next: (response) => {
        this.apply(response.settings);
        this.loading = false;
      },
      error: (err: HttpErrorResponse) => {
        this.loading = false;
        this.loadError = err?.error?.error || 'The decision rules could not be loaded. Reload the page to try again.';
      }
    });
  }

  get hasChanges(): boolean {
    if (!this.settings || !this.saved) {
      return false;
    }
    return this.changedFields().length > 0;
  }

  save(): void {
    if (!this.settings || !this.hasChanges) {
      return;
    }
    const update: Partial<GovernanceSettings> = {};
    for (const name of this.changedFields()) {
      (update as any)[name] = this.settings[name];
    }
    this.saving = true;
    this.adminService.updateGovernance(update).subscribe({
      next: (response) => {
        this.saving = false;
        this.apply(response.settings);
        this.snackBar.open(response.message || 'Decision rules saved', 'Close', { duration: 3000 });
      },
      error: (err: HttpErrorResponse) => {
        this.saving = false;
        this.snackBar.open(err?.error?.error || 'The decision rules could not be saved. Try again.', 'Close',
                           { duration: 5000 });
      }
    });
  }

  private changedFields(): (keyof GovernanceSettings)[] {
    const names: (keyof GovernanceSettings)[] =
      ['status_change_authority', 'status_change_note_required', 'accepted_text_policy'];
    return names.filter((name) => this.settings![name] !== this.saved![name]);
  }

  private apply(settings: GovernanceSettings): void {
    this.settings = { ...settings };
    this.saved = { ...settings };
  }
}
