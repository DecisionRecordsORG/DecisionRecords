import { Component, HostListener, OnInit } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { FormBuilder, FormGroup, Validators, ReactiveFormsModule, FormsModule } from '@angular/forms';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatExpansionModule } from '@angular/material/expansion';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatAutocompleteModule } from '@angular/material/autocomplete';
import { CreateDecisionRequest, DecisionRelationshipInput, DecisionService, UpdateDecisionRequest } from '../../services/decision.service';
import { AuthService } from '../../services/auth.service';
import { SpaceService } from '../../services/space.service';
import { CreationRules, Decision, DecisionReference, DecisionRefusal, DecisionRelationshipCatalog, Space, TenantMember, User } from '../../models/decision.model';
import { ConfirmDialogComponent } from '../shared/confirm-dialog.component';
import { DecisionStatusPanelComponent } from '../shared/decision-status-panel.component';
import { DecisionLockNoticeComponent } from '../shared/decision-lock-notice.component';
import { DecisionHistoryListComponent } from '../shared/decision-history-list.component';
import { openStatusDialog } from '../shared/status-change-dialog.component';
import { openUnsavedChangesDialog } from '../shared/unsaved-changes-dialog.component';
import { duplicateRefusal, openDuplicateDialog } from '../shared/duplicate-decision-dialog.component';
import { HasUnsavedChanges } from '../../guards/unsaved-changes.guard';
import { buildDecisionDeleteMessage } from '../shared/decision-delete-message';
import { DECISION_FORM_COPY, DecisionFormCopy } from '../shared/decision-form-copy';
import { DecisionTemplate, DecisionTemplateService, decisionTypeOptions, formCopyFor } from '../../services/decision-template.service';
import { Observable, of } from 'rxjs';
import { map, startWith, debounceTime, switchMap, catchError } from 'rxjs/operators';

/** The fields an organisation's "locked" setting keeps from being edited. */
const TEXT_FIELDS = ['title', 'context', 'decision', 'consequences'] as const;

@Component({
  selector: 'app-decision-detail',
  standalone: true,
  imports: [
    CommonModule,
    RouterModule,
    ReactiveFormsModule,
    FormsModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatButtonModule,
    MatIconModule,
    MatExpansionModule,
    MatProgressSpinnerModule,
    MatSnackBarModule,
    MatDialogModule,
    MatTooltipModule,
    MatAutocompleteModule,
    ConfirmDialogComponent,
    DecisionStatusPanelComponent,
    DecisionLockNoticeComponent,
    DecisionHistoryListComponent
  ],
  template: `
    <div class="decision-detail-container">
      <div class="header">
        <button mat-button [routerLink]="['/', tenant]">
          <mat-icon>arrow_back</mat-icon>
          Back to Decisions
        </button>
        <h1>{{ isNew ? 'New Decision' : (decision?.display_id || 'ADR-' + decision?.id) }}</h1>
      </div>

      @if (isLoading) {
        <div class="loading-container">
          <mat-spinner></mat-spinner>
        </div>
      } @else {
        <div class="content-grid">
          <mat-card class="main-card" appearance="outlined">
            <mat-card-header>
              <mat-card-title class="main-card-title">
                <mat-icon>edit_note</mat-icon>
                {{ isNew ? 'New Decision' : 'Edit Decision' }}
              </mat-card-title>
            </mat-card-header>
            <mat-card-content>
              @if (!isNew && decision?.status_rules) {
                <app-decision-status-panel [decision]="decision!" [tenant]="tenant"
                                           [readOnly]="authService.isMasterAccount"
                                           [beforeAction]="resolveUnsavedChanges"
                                           (decisionChange)="onDecisionChanged($event)"></app-decision-status-panel>
              }
              @if (isNew && supersedesTarget) {
                <p class="supersede-notice" data-testid="supersede-notice">
                  <mat-icon>swap_horiz</mat-icon>
                  <span>
                    This new decision supersedes {{ supersedesTarget.display_id || ('ADR-' + supersedesTarget.id) }}
                    ({{ supersedesTarget.title }}). When you create it, {{ supersedesTarget.display_id || ('ADR-' + supersedesTarget.id) }}
                    becomes superseded.
                  </span>
                </p>
              }
              @if (textLocked) {
                <app-decision-lock-notice [rules]="decision!.status_rules!"
                                          [readOnly]="authService.isMasterAccount"
                                          (reopen)="reopen()" (supersede)="startSupersede()"></app-decision-lock-notice>
              }
              @if (lockedTextUnsaved) {
                <div class="locked-text-unsaved" role="alert" data-testid="locked-text-unsaved">
                  <mat-icon>warning</mat-icon>
                  <div>
                    <p>
                      Your changes to the text were not saved and cannot be saved now:
                      {{ decision?.status_rules?.text_locked_reason }}
                      They are still shown below. Copy anything you want to keep, then put back the saved text.
                    </p>
                    <button mat-stroked-button type="button" data-testid="discard-text-changes-button"
                            (click)="discardTextChanges()">
                      <mat-icon>undo</mat-icon>
                      Put back the saved text
                    </button>
                  </div>
                </div>
              }
              <form [formGroup]="form" (ngSubmit)="onSubmit()">
                <div class="form-section">
                  <div class="form-row">
                    <mat-form-field appearance="outline" class="title-field">
                      <mat-label>{{ copy.title.label }}</mat-label>
                      <input matInput formControlName="title" [readonly]="textLocked" [placeholder]="copy.title.placeholder">
                      @if (!textLocked) {
                        <mat-hint>{{ copy.title.hint }}</mat-hint>
                      }
                      @if (form.get('title')?.hasError('required')) {
                        <mat-error>{{ copy.title.label }} is required</mat-error>
                      }
                    </mat-form-field>

                    @if (isNew) {
                      <!-- A new decision starts as proposed or accepted; later changes go through Change status -->
                      <mat-form-field appearance="outline" class="status-field">
                        <mat-label>Status</mat-label>
                        <mat-select formControlName="status" data-testid="create-status-select">
                          <mat-option value="proposed" matTooltip="Under discussion, not yet agreed">
                            <mat-icon>pending</mat-icon> Proposed
                          </mat-option>
                          <mat-option value="accepted" [disabled]="!canCreateAccepted"
                                      [matTooltip]="canCreateAccepted ? 'Agreed and in effect' : acceptedRefusal">
                            <mat-icon>check_circle</mat-icon> Accepted
                          </mat-option>
                        </mat-select>
                        @if (!canCreateAccepted) {
                          <mat-hint data-testid="create-accepted-hint">Only proposed: {{ acceptedRefusalShort }}</mat-hint>
                        }
                      </mat-form-field>
                    }
                  </div>
                </div>

                <mat-form-field appearance="outline" class="full-width">
                  <mat-label>{{ copy.context.label }}</mat-label>
                  <textarea matInput formControlName="context" rows="6" [readonly]="textLocked"
                            [placeholder]="copy.context.placeholder"></textarea>
                  @if (!textLocked) {
                    <mat-hint>{{ copy.context.hint }}</mat-hint>
                  }
                  @if (form.get('context')?.hasError('required')) {
                    <mat-error>{{ copy.context.label }} is required</mat-error>
                  }
                </mat-form-field>

                <mat-form-field appearance="outline" class="full-width">
                  <mat-label>{{ copy.decision.label }}</mat-label>
                  <textarea matInput formControlName="decision" rows="6" [readonly]="textLocked"
                            [placeholder]="copy.decision.placeholder"></textarea>
                  @if (!textLocked) {
                    <mat-hint>{{ copy.decision.hint }}</mat-hint>
                  }
                  @if (form.get('decision')?.hasError('required')) {
                    <mat-error>{{ copy.decision.label }} is required</mat-error>
                  }
                </mat-form-field>

                <mat-form-field appearance="outline" class="full-width">
                  <mat-label>{{ copy.consequences.label }}</mat-label>
                  <textarea matInput formControlName="consequences" rows="6" [readonly]="textLocked"
                            [placeholder]="copy.consequences.placeholder"></textarea>
                  @if (!textLocked) {
                    <mat-hint>{{ copy.consequences.hint }}</mat-hint>
                  }
                  @if (form.get('consequences')?.hasError('required')) {
                    <mat-error>{{ copy.consequences.label }} is required</mat-error>
                  }
                </mat-form-field>

                @if (templateCaution) {
                  <p class="template-caution" data-testid="template-caution">
                    <mat-icon>info</mat-icon>
                    <span>{{ templateCaution }}</span>
                  </p>
                }

                @if (decisionTypeOptions.length > 0) {
                  <mat-form-field appearance="outline" class="full-width">
                    <mat-label>Decision type (optional)</mat-label>
                    <mat-select data-testid="decision-type-select"
                                [(ngModel)]="selectedDecisionType" [ngModelOptions]="{standalone: true}"
                                [disabled]="authService.isMasterAccount">
                      <mat-option [value]="null">-- None --</mat-option>
                      @for (type of decisionTypeOptions; track type) {
                        <mat-option [value]="type">{{ type }}</mat-option>
                      }
                    </mat-select>
                    <mat-icon matPrefix>label</mat-icon>
                    <mat-hint>The kind of decision this is, from your organisation's decision template</mat-hint>
                  </mat-form-field>
                }

                <!-- Spaces Section -->
                @if (spaces.length > 0) {
                  <mat-form-field appearance="outline" class="full-width">
                    <mat-label>Spaces</mat-label>
                    <mat-select [(ngModel)]="selectedSpaceIds" [ngModelOptions]="{standalone: true}" multiple [disabled]="authService.isMasterAccount">
                      @for (space of spaces; track space.id) {
                        <mat-option [value]="space.id">
                          {{ space.name }}
                          @if (space.is_default) {
                            <span class="default-space-badge">(Default)</span>
                          }
                        </mat-option>
                      }
                    </mat-select>
                    <mat-icon matPrefix>folder</mat-icon>
                    <mat-hint>Select one or more spaces for this decision</mat-hint>
                  </mat-form-field>
                }

                <!-- Decision Owner Section -->
                <div class="owner-section">
                  <h4>Decision Owner</h4>
                  <p class="owner-hint">The person who made this decision (may differ from who logged it)</p>
                  <div class="owner-fields">
                    <mat-form-field appearance="outline" class="owner-select-field">
                      <mat-label>Select team member</mat-label>
                      <mat-select [(ngModel)]="selectedOwnerId" [ngModelOptions]="{standalone: true}"
                                  [disabled]="authService.isMasterAccount || ownerLocked" data-testid="owner-select">
                        <mat-option [value]="null">-- None --</mat-option>
                        @for (member of tenantMembers; track member.id) {
                          <mat-option [value]="member.id">
                            {{ member.name }}
                          </mat-option>
                        }
                      </mat-select>
                      <mat-icon matPrefix>person</mat-icon>
                    </mat-form-field>
                    <span class="or-divider">or</span>
                    <mat-form-field appearance="outline" class="owner-email-field">
                      <mat-label>External owner email</mat-label>
                      <input matInput [(ngModel)]="ownerEmail" [ngModelOptions]="{standalone: true}"
                             placeholder="someone@external.com" type="email"
                             [disabled]="authService.isMasterAccount || ownerLocked" data-testid="owner-email-input">
                      <mat-icon matPrefix>email</mat-icon>
                      <mat-hint>For owners outside your organization</mat-hint>
                    </mat-form-field>
                  </div>
                  @if (ownerLocked) {
                    <p class="owner-hint owner-locked" data-testid="owner-locked-reason">
                      <mat-icon>lock</mat-icon> {{ ownerLockedReason }}
                    </p>
                  }
                </div>

                <div class="owner-section">
                  <h4>Decision Relationships</h4>
                  <p class="owner-hint">Use <strong>Supersedes</strong> to replace an older decision and move it into superseded status.</p>
                  @if (getRelationshipTypeOptions().length === 0) {
                    <p class="owner-hint">No relationship classes are enabled for this tenant yet.</p>
                  } @else {
                    <div class="relationship-editor-list">
                      @for (relationship of editableRelationships; track $index; let i = $index) {
                        <div class="relationship-editor-row">
                          <mat-form-field appearance="outline" class="full-width">
                            <mat-label>Relationship</mat-label>
                            <mat-select [(ngModel)]="relationship.relationship_type" [ngModelOptions]="{standalone: true}">
                              @for (relationshipType of getRelationshipTypeOptions(); track relationshipType.key) {
                                <mat-option [value]="relationshipType.key">{{ relationshipType.label }}</mat-option>
                              }
                            </mat-select>
                          </mat-form-field>

                          <mat-form-field appearance="outline" class="full-width">
                            <mat-label>Decision</mat-label>
                            <mat-select [(ngModel)]="relationship.target_decision_id" [ngModelOptions]="{standalone: true}">
                              @for (reference of getRelationshipDecisionOptions(); track reference.id) {
                                <mat-option [value]="reference.id">
                                  {{ reference.display_id || ('ADR-' + reference.id) }} · {{ reference.title }}
                                </mat-option>
                              }
                            </mat-select>
                          </mat-form-field>

                          <mat-form-field appearance="outline" class="full-width">
                            <mat-label>Notes (optional)</mat-label>
                            <input matInput [(ngModel)]="relationship.notes" [ngModelOptions]="{standalone: true}">
                          </mat-form-field>

                          <button mat-icon-button color="warn" type="button" (click)="removeRelationship(i)" matTooltip="Remove relationship">
                            <mat-icon>delete</mat-icon>
                          </button>
                        </div>
                      }
                    </div>

                    <button mat-stroked-button type="button" (click)="addRelationship()" [disabled]="authService.isMasterAccount">
                      <mat-icon>add_link</mat-icon>
                      Add Relationship
                    </button>
                  }
                </div>

                @if (!isNew) {
                  <mat-form-field appearance="outline" class="full-width">
                    <mat-label>Change Reason (optional)</mat-label>
                    <input matInput formControlName="change_reason" placeholder="Why are you making this change?">
                  </mat-form-field>
                }

                @if (!authService.isMasterAccount) {
                  <div class="form-actions">
                    <button mat-raised-button color="primary" type="submit"
                            [disabled]="form.invalid || isSaving">
                      <mat-spinner diameter="20" *ngIf="isSaving"></mat-spinner>
                      <mat-icon *ngIf="!isSaving">save</mat-icon>
                      <span *ngIf="!isSaving">{{ isNew ? 'Create Decision' : 'Save Changes' }}</span>
                    </button>

                    @if (!isNew && authService.canDeleteDecisions) {
                      <button mat-raised-button color="warn" type="button" (click)="confirmDelete()">
                        <mat-icon>delete</mat-icon>
                        Delete
                      </button>
                    }
                  </div>
                } @else {
                  <div class="read-only-notice">
                    <mat-icon>info</mat-icon>
                    Master accounts can view but not modify decisions
                  </div>
                }
              </form>
            </mat-card-content>
          </mat-card>

          @if (!isNew && decision) {
            <div class="side-panel">
              <mat-card class="meta-card" appearance="outlined">
                <mat-card-header>
                  <mat-card-title class="meta-card-title">
                    <mat-icon>info</mat-icon>
                    Details
                  </mat-card-title>
                </mat-card-header>
                <mat-card-content>
                  <div class="meta-item">
                    <div class="meta-icon-row">
                      <mat-icon class="meta-icon">calendar_today</mat-icon>
                      <span class="meta-label">Created</span>
                    </div>
                    <span class="meta-value">{{ decision.created_at | date:'MMM d, yyyy' }}</span>
                    <span class="meta-time">{{ decision.created_at | date:'h:mm a' }}</span>
                    @if (decision.created_by) {
                      <div class="meta-user">
                        <mat-icon>person</mat-icon>
                        {{ decision.created_by.name || decision.created_by.email }}
                      </div>
                    }
                  </div>
                  <div class="meta-item">
                    <div class="meta-icon-row">
                      <mat-icon class="meta-icon">update</mat-icon>
                      <span class="meta-label">Last Updated</span>
                    </div>
                    <span class="meta-value">{{ decision.updated_at | date:'MMM d, yyyy' }}</span>
                    <span class="meta-time">{{ decision.updated_at | date:'h:mm a' }}</span>
                    @if (decision.updated_by) {
                      <div class="meta-user">
                        <mat-icon>person</mat-icon>
                        {{ decision.updated_by.name || decision.updated_by.email }}
                      </div>
                    }
                  </div>
                  @if (decision.domain) {
                    <div class="meta-item">
                      <div class="meta-icon-row">
                        <mat-icon class="meta-icon">domain</mat-icon>
                        <span class="meta-label">Domain</span>
                      </div>
                      <span class="meta-value">{{ decision.domain }}</span>
                    </div>
                  }
                </mat-card-content>
              </mat-card>

              <mat-card class="meta-card" appearance="outlined">
                <mat-card-header>
                  <mat-card-title class="meta-card-title">
                    <mat-icon>account_tree</mat-icon>
                    Relationships
                  </mat-card-title>
                </mat-card-header>
                <mat-card-content>
                  @if (hasRelationshipSummary()) {
                    @if (getOutgoingRelationships().length > 0) {
                      <div class="relationship-summary-group">
                        <div class="relationship-summary-title">Outgoing</div>
                        <div class="relationship-summary-list">
                          @for (relationship of getOutgoingRelationships(); track relationship.id) {
                            <div class="relationship-summary-item">
                              <div class="relationship-summary-label">{{ relationship.label }}</div>
                              <div class="relationship-summary-target">
                                {{ relationship.counterpart?.display_id || ('ADR-' + relationship.counterpart?.id) }} · {{ relationship.counterpart?.title }}
                              </div>
                            </div>
                          }
                        </div>
                      </div>
                    }

                    @if (getIncomingRelationships().length > 0) {
                      <div class="relationship-summary-group">
                        <div class="relationship-summary-title">Incoming</div>
                        <div class="relationship-summary-list">
                          @for (relationship of getIncomingRelationships(); track relationship.id) {
                            <div class="relationship-summary-item">
                              <div class="relationship-summary-label">{{ relationship.label }}</div>
                              <div class="relationship-summary-target">
                                {{ relationship.counterpart?.display_id || ('ADR-' + relationship.counterpart?.id) }} · {{ relationship.counterpart?.title }}
                              </div>
                            </div>
                          }
                        </div>
                      </div>
                    }
                  } @else {
                    <p class="owner-hint">No relationships recorded.</p>
                  }
                </mat-card-content>
              </mat-card>

              @if (decision.history && decision.history.length > 0) {
                <mat-card class="history-card" appearance="outlined">
                  <mat-card-header>
                    <mat-card-title class="history-card-title">
                      <mat-icon>history</mat-icon>
                      Change History
                      <span class="history-count">{{ decision.history.length }}</span>
                    </mat-card-title>
                  </mat-card-header>
                  <mat-card-content>
                    <app-decision-history-list [history]="decision.history" [copy]="copy"
                                               [tenant]="tenant"></app-decision-history-list>
                  </mat-card-content>
                </mat-card>
              }
            </div>
          }
        </div>
      }
    </div>
  `,
  styles: [`
    .decision-detail-container {
      padding: 24px;
      max-width: 1400px;
      margin: 0 auto;
    }

    .header {
      margin-bottom: 24px;
    }

    .header h1 {
      margin: 8px 0 0 0;
      font-size: 28px;
    }

    .loading-container {
      display: flex;
      justify-content: center;
      padding: 48px;
    }

    .content-grid {
      display: grid;
      grid-template-columns: 1fr 350px;
      gap: 24px;
    }

    @media (max-width: 1000px) {
      .content-grid {
        grid-template-columns: 1fr;
      }
    }

    .main-card {
      border-radius: 12px;
    }

    .main-card-title {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 16px !important;
      font-weight: 500 !important;
      color: #1a1a1a;
    }

    .main-card-title mat-icon {
      color: #1976d2;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    .main-card mat-card-content {
      padding-top: 8px;
    }

    .form-section {
      margin-bottom: 8px;
    }

    .form-row {
      display: flex;
      gap: 16px;
      align-items: flex-start;
    }

    .title-field {
      flex: 1;
    }

    .status-field {
      width: 180px;
      flex-shrink: 0;
    }

    .full-width {
      width: 100%;
    }

    mat-form-field {
      margin-bottom: 16px;
    }

    ::ng-deep .main-card .mat-mdc-form-field-subscript-wrapper {
      margin-bottom: 4px;
    }

    .form-actions {
      display: flex;
      gap: 16px;
      margin-top: 24px;
    }

    .read-only-notice {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 16px;
      background: #fff3e0;
      color: #e65100;
      border-radius: 4px;
      margin-top: 24px;
    }

    .side-panel {
      display: flex;
      flex-direction: column;
      gap: 20px;
    }

    /* Meta Card Styles */
    .meta-card {
      border-radius: 12px;
    }

    .meta-card-title {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 16px !important;
      font-weight: 500 !important;
      color: #1a1a1a;
    }

    .meta-card-title mat-icon {
      color: #1976d2;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    .meta-card mat-card-content {
      padding-top: 8px;
    }

    .meta-item {
      padding: 16px;
      background: #f8f9fa;
      border-radius: 10px;
      margin-bottom: 12px;
    }

    .meta-item:last-child {
      margin-bottom: 0;
    }

    .meta-icon-row {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 8px;
    }

    .meta-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
      color: #757575;
    }

    .meta-label {
      font-size: 12px;
      font-weight: 600;
      color: #666;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }

    .meta-value {
      display: block;
      font-size: 15px;
      font-weight: 600;
      color: #1a1a1a;
      margin-bottom: 2px;
    }

    .meta-time {
      display: block;
      font-size: 13px;
      color: #888;
    }

    .meta-user {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 13px;
      color: #555;
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px solid #e9ecef;
    }

    .meta-user mat-icon {
      font-size: 16px;
      width: 16px;
      height: 16px;
      color: #888;
    }

    /* History Card Styles */
    .history-card {
      border-radius: 12px;
    }

    .history-card-title {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 16px !important;
      font-weight: 500 !important;
      color: #1a1a1a;
    }

    .history-card-title mat-icon {
      color: #1976d2;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    .history-count {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: 24px;
      height: 24px;
      padding: 0 8px;
      background: linear-gradient(135deg, #e3f2fd 0%, #bbdefb 100%);
      border-radius: 12px;
      font-size: 13px;
      font-weight: 600;
      color: #1565c0;
      margin-left: auto;
    }

    .locked-text-unsaved {
      display: flex;
      align-items: flex-start;
      gap: 12px;
      padding: 12px 16px;
      margin: 0 0 16px;
      border-radius: 8px;
      background: #fff7ed;
      border: 1px solid #fdba74;
      color: #7c2d12;
    }

    .locked-text-unsaved p {
      margin: 0 0 8px;
      font-size: 14px;
      line-height: 1.5;
    }

    .supersede-notice {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 0 0 16px;
      padding: 10px 12px;
      border-radius: 8px;
      background: #e3f2fd;
      color: #0d47a1;
      font-size: 14px;
      line-height: 1.45;
    }

    .supersede-notice mat-icon {
      flex: 0 0 auto;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    .default-space-badge {
      font-size: 11px;
      color: #888;
      margin-left: 4px;
    }

    .owner-section {
      margin-top: 16px;
      padding: 16px;
      background: #f5f5f5;
      border-radius: 8px;
    }

    .owner-section h4 {
      margin: 0 0 4px 0;
      font-size: 14px;
      font-weight: 500;
    }

    .template-caution {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 0 0 16px;
      padding: 10px 12px;
      border-radius: 8px;
      background: #fffbeb;
      border: 1px solid #fde68a;
      color: #78350f;
      font-size: 13px;
      line-height: 1.45;
    }

    .template-caution mat-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
      flex: 0 0 auto;
      margin-top: 1px;
    }

    .owner-hint {
      margin: 0 0 12px 0;
      font-size: 12px;
      color: #666;
    }

    .owner-locked {
      display: flex;
      align-items: center;
      gap: 6px;
      color: #555;
    }

    .owner-locked mat-icon {
      font-size: 16px;
      width: 16px;
      height: 16px;
    }

    .owner-fields {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }

    .owner-select-field {
      flex: 1;
      min-width: 200px;
    }

    .owner-email-field {
      flex: 1;
      min-width: 200px;
    }

    .or-divider {
      color: #888;
      font-size: 12px;
      font-style: italic;
    }

    .relationship-editor-list,
    .relationship-summary-list {
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .relationship-editor-row {
      display: grid;
      grid-template-columns: 1fr;
      gap: 8px;
      padding: 12px;
      border: 1px solid #e0e0e0;
      border-radius: 8px;
      background: #fafafa;
      margin-bottom: 12px;
    }

    .relationship-summary-group + .relationship-summary-group {
      margin-top: 16px;
    }

    .relationship-summary-title {
      margin-bottom: 8px;
      font-size: 12px;
      font-weight: 600;
      color: #666;
      text-transform: uppercase;
    }

    .relationship-summary-item {
      padding: 10px 12px;
      border-radius: 8px;
      background: #f8f9fa;
    }

    .relationship-summary-label {
      font-size: 12px;
      font-weight: 600;
      color: #1565c0;
      margin-bottom: 4px;
    }

    .relationship-summary-target {
      font-size: 13px;
      color: #333;
      line-height: 1.4;
    }
  `]
})
export class DecisionDetailComponent implements OnInit, HasUnsavedChanges {
  // Headings and prompts come from the tenant's decision template; General until it has loaded
  copy: DecisionFormCopy = DECISION_FORM_COPY;
  template: DecisionTemplate | null = null;
  selectedDecisionType: string | null = null;
  decision: Decision | null = null;
  form: FormGroup;
  isNew = false;
  isLoading = true;
  isSaving = false;
  tenant = '';

  // Creating: the statuses this person may create with, from the server (unknown until loaded)
  private creationRules: CreationRules | null = null;
  private acceptedRefusedByServer: string | null = null;
  private ownerRefusedByServer: string | null = null;
  // Creating a decision that supersedes another (?supersedes=<id>, from "Supersede")
  supersedesId: number | null = null;

  // Spaces
  spaces: Space[] = [];
  selectedSpaceIds: number[] = [];

  // Decision owner
  tenantMembers: TenantMember[] = [];
  selectedOwnerId: number | null = null;
  ownerEmail: string = '';

  // Decision relationships
  relationshipCatalog: DecisionRelationshipCatalog | null = null;
  decisionReferences: DecisionReference[] = [];
  editableRelationships: Array<{ target_decision_id: number | null; relationship_type: string; notes: string }> = [];

  // Unsaved-changes tracking: snapshot of the input as last loaded or saved (null until loaded)
  private savedState: string | null = null;

  constructor(
    private route: ActivatedRoute,
    private router: Router,
    private fb: FormBuilder,
    private decisionService: DecisionService,
    public authService: AuthService,
    private spaceService: SpaceService,
    private snackBar: MatSnackBar,
    private dialog: MatDialog,
    private templateService: DecisionTemplateService
  ) {
    this.form = this.fb.group({
      title: ['', Validators.required],
      status: ['proposed', Validators.required],
      context: [''],  // Optional - users can add details later
      decision: [''],  // Optional - users can add details later
      consequences: [''],  // Optional - users can add details later
      change_reason: ['']
    });
  }

  ngOnInit(): void {
    // Get tenant from route params
    this.tenant = this.route.snapshot.paramMap.get('tenant') || '';

    // Load spaces
    this.loadSpaces();

    // Load tenant members for owner selection
    this.loadTenantMembers();
    this.loadRelationshipCatalog();
    this.loadDecisionReferences();
    if (!this.authService.isMasterAccount) {
      this.loadTemplate();
    }

    const id = this.route.snapshot.params['id'];
    // Check if this is a new decision - either no id param (route is /decision/new) or id is undefined
    if (!id || id === 'new') {
      this.isNew = true;
      this.isLoading = false;
      if (this.authService.isMasterAccount) {
        this.form.disable();
      }
      // "Supersede" on a locked decision opens this form with the supersedes link filled in
      const supersedes = Number(this.route.snapshot.queryParamMap?.get('supersedes'));
      if (Number.isInteger(supersedes) && supersedes > 0) {
        this.supersedesId = supersedes;
        this.editableRelationships = [{ target_decision_id: supersedes, relationship_type: 'supersedes', notes: '' }];
      }
      // A new decision starts from the empty form (with the link "Supersede" asked for)
      this.markSaved();
      this.loadCreationRules();
    } else {
      this.loadDecision(+id);
    }
  }

  /** The title, context, decision and consequences cannot be edited (the organisation locks agreed decisions). */
  get textLocked(): boolean {
    return !this.isNew && !!this.decision?.status_rules?.text_locked;
  }

  get currentUser(): User | undefined {
    return this.authService.currentUser?.user as User | undefined;
  }

  /** Whether "Accepted" may be chosen when creating (until the server has said, it may: its refusal is shown). */
  get canCreateAccepted(): boolean {
    if (this.acceptedRefusedByServer) {
      return false;
    }
    return !this.creationRules || this.creationRules.allowed_statuses.includes('accepted');
  }

  get acceptedRefusal(): string {
    return this.acceptedRefusedByServer
      || this.creationRules?.cannot_create_reasons?.accepted
      || 'You cannot create a decision as accepted in this organisation.';
  }

  get acceptedRefusalShort(): string {
    return 'admins and stewards may record it as accepted.';
  }

  /**
   * The owner cannot be set by this person (the organisation's "who may change the status"
   * setting): when creating, only admins and stewards name the owner under
   * owner_and_stewards; afterwards, status_rules says whether this person may change it.
   */
  get ownerLocked(): boolean {
    if (this.isNew) {
      return !!this.ownerRefusedByServer || this.creationRules?.can_set_owner === false;
    }
    return this.decision?.status_rules?.can_change_owner === false;
  }

  get ownerLockedReason(): string {
    if (this.isNew) {
      return this.ownerRefusedByServer
        || this.creationRules?.cannot_set_owner_reason
        || 'In this organisation an admin or a steward assigns the owner.';
    }
    return this.decision?.status_rules?.cannot_change_owner_reason
      || 'In this organisation only some people may change the owner.';
  }

  /** The decision a new decision will supersede, when the form was opened from "Supersede". */
  get supersedesTarget(): DecisionReference | null {
    if (!this.supersedesId) {
      return null;
    }
    const stillLinked = this.editableRelationships.some(
      (relationship) => relationship.relationship_type === 'supersedes' && relationship.target_decision_id === this.supersedesId
    );
    if (!stillLinked) {
      return null;
    }
    return this.decisionReferences.find((reference) => reference.id === this.supersedesId) || null;
  }

  /** The template's types, plus this decision's own type when the template does not list it. */
  get decisionTypeOptions(): string[] {
    return decisionTypeOptions(this.template, this.decision?.decision_type);
  }

  get templateCaution(): string | null {
    return this.template?.caution || null;
  }

  /** The form works without it: on failure the General headings stay and no types are offered. */
  loadTemplate(): void {
    this.templateService.getTenantTemplate().subscribe({
      next: (tenantTemplate) => {
        this.template = tenantTemplate.template;
        this.copy = formCopyFor(tenantTemplate.template);
      },
      error: () => {}
    });
  }

  loadTenantMembers(): void {
    // Available to every tenant member (the admin user list is admin-only)
    this.decisionService.getTenantMembers().subscribe({
      next: (members) => {
        this.tenantMembers = members;
      },
      error: (err) => {
        console.error('Failed to load tenant members', err);
      }
    });
  }

  loadSpaces(): void {
    this.spaceService.getSpaces().subscribe({
      next: (spaces) => {
        this.spaces = spaces;
        // For new decisions, pre-select the default space
        if (this.isNew && this.selectedSpaceIds.length === 0) {
          const defaultSpace = spaces.find(s => s.is_default);
          if (defaultSpace) {
            // The preselected default space is not something the user entered
            const untouched = !this.hasUnsavedChanges();
            this.selectedSpaceIds = [defaultSpace.id];
            if (untouched) {
              this.markSaved();
            }
          }
        }
      },
      error: (err) => {
        console.error('Failed to load spaces', err);
      }
    });
  }

  loadRelationshipCatalog(): void {
    this.decisionService.getDecisionRelationshipCatalog().pipe(
      catchError(() => of({ packs: [], types: [] } as DecisionRelationshipCatalog))
    ).subscribe({
      next: (catalog) => {
        this.relationshipCatalog = catalog;
      }
    });
  }

  loadDecisionReferences(): void {
    this.decisionService.getDecisionReferences().pipe(
      catchError(() => of([]))
    ).subscribe({
      next: (references) => {
        this.decisionReferences = references;
      }
    });
  }

  /** Creating: the server says which statuses this person may create a decision with. */
  private loadCreationRules(): void {
    if (!this.isNew || this.authService.isMasterAccount) {
      return;
    }
    this.decisionService.getCreationRules().pipe(
      catchError(() => of(null))
    ).subscribe((rules) => {
      this.creationRules = rules;
      this.keepStatusChoosable();
      this.keepOwnerSettable();
    });
  }

  /** Creating without the right to name the owner: no owner is chosen or sent. */
  private keepOwnerSettable(): void {
    if (this.isNew && this.ownerLocked) {
      this.selectedOwnerId = null;
      this.ownerEmail = '';
    }
  }

  /** If "Accepted" was chosen and may not be, go back to "Proposed". */
  private keepStatusChoosable(): void {
    if (this.isNew && this.form.get('status')?.value === 'accepted' && !this.canCreateAccepted) {
      this.form.get('status')?.setValue('proposed');
    }
  }

  /**
   * The text is shown read-only while it is locked, with the stored text. Text the person
   * typed is never replaced without their choice: when the form holds text that differs
   * from the stored text (a save was refused because the decision was locked meanwhile),
   * it stays, with a notice, until they choose to put back the saved text (`force`).
   */
  private applyTextLock(force = false): void {
    if (this.authService.isMasterAccount || !this.decision || !this.textLocked) {
      return;
    }
    if (this.lockedTextUnsaved && !force) {
      return;
    }
    for (const name of TEXT_FIELDS) {
      this.form.get(name)?.setValue((this.decision as any)[name] ?? '', { emitEvent: false });
    }
  }

  /** The text is locked and the form holds text that differs from the stored text. */
  get lockedTextUnsaved(): boolean {
    if (!this.textLocked || !this.decision || this.authService.isMasterAccount) {
      return false;
    }
    return TEXT_FIELDS.some((name) => (this.form.get(name)?.value ?? '') !== ((this.decision as any)[name] ?? ''));
  }

  /** "Put back the saved text": the person chose to drop text that cannot be saved. */
  discardTextChanges(): void {
    this.applyTextLock(true);
  }

  /** After Change status, Undo or Reopen: the decision as the server returned it. */
  onDecisionChanged(decision: Decision): void {
    const unsaved = this.hasUnsavedChanges();
    this.decision = { ...this.decision, ...decision };
    this.form.get('status')?.setValue(decision.status, { emitEvent: false });
    this.applyTextLock();
    if (!unsaved) {
      this.markSaved();
    }
  }

  /**
   * Before Change status, Undo, Reopen or Supersede: edits that are not saved are saved or
   * discarded first, as the person chooses ("You have unsaved changes. Save them or
   * discard them first."). Gives the decision to act on, or null when the person
   * cancelled or the save failed. An arrow function, so the status panel can call it.
   */
  resolveUnsavedChanges = (): Observable<Decision | null> => {
    if (!this.decision) {
      return of(null);
    }
    if (!this.hasUnsavedChanges()) {
      return of(this.decision);
    }
    return openUnsavedChangesDialog(this.dialog).pipe(
      switchMap((choice) => {
        if (choice === 'save') {
          return this.saveEdits();
        }
        if (choice === 'discard') {
          this.discardChanges();
          return of(this.decision);
        }
        return of(null);
      })
    );
  };

  /** "Reopen" on a locked decision: the status dialog with Proposed chosen. */
  reopen(): void {
    this.resolveUnsavedChanges().subscribe((decision) => {
      if (!decision?.status_rules) {
        return;
      }
      openStatusDialog(this.dialog, { mode: 'change', decision, preset: 'proposed' }).subscribe((result) => {
        if (result) {
          this.snackBar.open(result.message, 'Close', { duration: 4000 });
          this.onDecisionChanged(result.decision);
        }
      });
    });
  }

  /** "Supersede" on a locked decision: a new decision, with the supersedes link to this one filled in. */
  startSupersede(): void {
    this.resolveUnsavedChanges().subscribe((decision) => {
      if (!decision) {
        return;
      }
      this.router.navigate(['/', this.tenant, 'decision', 'new'], { queryParams: { supersedes: decision.id } });
    });
  }

  getRelationshipTypeOptions() {
    return this.relationshipCatalog?.types || [];
  }

  getRelationshipDecisionOptions(): DecisionReference[] {
    return this.decisionReferences.filter((reference) => reference.id !== this.decision?.id);
  }

  getOutgoingRelationships() {
    return this.decision?.outgoing_relationships || [];
  }

  getIncomingRelationships() {
    return this.decision?.incoming_relationships || [];
  }

  hasRelationshipSummary(): boolean {
    return this.getOutgoingRelationships().length > 0 || this.getIncomingRelationships().length > 0;
  }

  addRelationship(): void {
    this.editableRelationships.push({
      target_decision_id: null,
      relationship_type: this.getRelationshipTypeOptions()[0]?.key || '',
      notes: ''
    });
  }

  removeRelationship(index: number): void {
    this.editableRelationships.splice(index, 1);
  }

  buildRelationshipPayload() {
    return this.editableRelationships
      .filter((relationship) => relationship.relationship_type || relationship.target_decision_id || relationship.notes)
      .map((relationship) => ({
        target_decision_id: relationship.target_decision_id,
        relationship_type: relationship.relationship_type,
        notes: relationship.notes || undefined
      }));
  }

  validateEditableRelationships(): string | null {
    const seen = new Set<string>();

    for (const relationship of this.editableRelationships) {
      if (!relationship.relationship_type && !relationship.target_decision_id && !relationship.notes) {
        continue;
      }
      if (!relationship.relationship_type || !relationship.target_decision_id) {
        return 'Each relationship needs both a relationship type and a target decision.';
      }

      const key = `${relationship.relationship_type}:${relationship.target_decision_id}`;
      if (seen.has(key)) {
        return 'Duplicate decision relationships are not allowed.';
      }
      seen.add(key);
    }

    return null;
  }

  loadDecision(id: number): void {
    this.decisionService.getDecision(id).subscribe({
      next: (decision) => {
        this.decision = decision;
        this.resetFormToDecision(decision);
        if (this.authService.isMasterAccount) {
          this.form.disable();
        }
        this.isLoading = false;
      },
      error: () => {
        this.snackBar.open('Decision not found', 'Close', { duration: 3000 });
        this.router.navigate(['/']);
      }
    });
  }

  /** Everything the form holds, as the stored decision has it; nothing left unsaved. */
  private resetFormToDecision(decision: Decision): void {
    this.form.patchValue({
      title: decision.title,
      status: decision.status,
      context: decision.context,
      decision: decision.decision,
      consequences: decision.consequences,
      change_reason: ''
    }, { emitEvent: false });
    this.selectedSpaceIds = decision.spaces?.map(s => s.id) || [];
    this.selectedOwnerId = decision.owner_id || null;
    this.ownerEmail = decision.owner_email || '';
    this.selectedDecisionType = decision.decision_type || null;
    this.editableRelationships = (decision.outgoing_relationships || []).map((relationship) => ({
      target_decision_id: relationship.counterpart?.id ?? null,
      relationship_type: relationship.relationship_type,
      notes: relationship.notes || ''
    }));
    this.applyTextLock(true);
    this.markSaved();
  }

  /** Discard: every unsaved edit is replaced by what is stored. */
  private discardChanges(): void {
    if (this.decision) {
      this.resetFormToDecision(this.decision);
    }
  }

  onSubmit(): void {
    if (this.form.invalid || this.authService.isMasterAccount) return;

    const relationshipValidationError = this.validateEditableRelationships();
    if (relationshipValidationError) {
      this.snackBar.open(relationshipValidationError, 'Close', { duration: 4000 });
      return;
    }

    if (this.isNew) {
      this.isSaving = true;
      this.create(false);
    } else {
      this.saveEdits().subscribe();
    }
  }

  /**
   * Save the edits to an existing decision. Emits the saved decision, or null when nothing
   * was saved (the refusal is shown). Used by Save and by "Save" in the unsaved-changes question.
   */
  private saveEdits(): Observable<Decision | null> {
    if (!this.decision || this.authService.isMasterAccount) {
      return of(null);
    }
    if (this.form.invalid) {
      this.snackBar.open(`${this.copy.title.label} is required.`, 'Close', { duration: 4000 });
      return of(null);
    }
    const relationshipValidationError = this.validateEditableRelationships();
    if (relationshipValidationError) {
      this.snackBar.open(relationshipValidationError, 'Close', { duration: 4000 });
      return of(null);
    }
    if (this.lockedTextUnsaved) {
      // Saving now would drop the typed text without the person choosing to
      this.snackBar.open('Your text changes cannot be saved. Copy anything you want to keep, then put back the saved text.',
        'Close', { duration: 6000 });
      return of(null);
    }
    this.isSaving = true;
    const formValue = this.form.value;
    {
      const update: UpdateDecisionRequest = {
        space_ids: this.selectedSpaceIds,
        decision_type: this.selectedDecisionType || null,
        // validateEditableRelationships() made sure every row has a target
        relationships: this.buildRelationshipPayload() as DecisionRelationshipInput[]
      };
      // The owner is left out when this person may not change it (absent means unchanged)
      if (!this.ownerLocked) {
        update.owner_id = this.selectedOwnerId;
        update.owner_email = this.ownerEmail || undefined;
      }
      // The status is not edited here (Change status does that); locked text is not sent
      if (!this.textLocked) {
        update.title = formValue.title;
        update.context = formValue.context;
        update.decision = formValue.decision;
        update.consequences = formValue.consequences;
      }
      if (formValue.change_reason) {
        update.change_reason = formValue.change_reason;
      }

      return this.decisionService.updateDecision(this.decision.id, update).pipe(
        map((decision) => {
          this.decision = decision;
          // The form shows what was stored (the server may have cleaned up the text)
          this.resetFormToDecision(decision);
          this.isSaving = false;
          this.snackBar.open('Decision updated successfully', 'Close', { duration: 3000 });
          return decision as Decision | null;
        }),
        catchError((err) => {
          this.isSaving = false;
          const refusal = (err?.error || {}) as DecisionRefusal;
          this.snackBar.open(refusal.error || 'Failed to update decision', 'Close', { duration: 6000 });
          if (refusal.code === 'not_permitted' && refusal.action === 'change_owner' && this.decision) {
            // Not allowed to change the owner: put the stored owner back and lock the field,
            // keeping every other edit so the next Save goes through
            this.selectedOwnerId = this.decision.owner_id || null;
            this.ownerEmail = this.decision.owner_email || '';
            this.decision = {
              ...this.decision,
              status_rules: this.decision.status_rules
                ? { ...this.decision.status_rules, can_change_owner: false, cannot_change_owner_reason: refusal.error }
                : this.decision.status_rules
            };
          }
          if ((refusal.code === 'text_locked' || refusal.code === 'not_permitted') && this.decision) {
            // The organisation's rules (or the status) changed meanwhile: show them. Typed
            // text that can no longer be saved stays, with a notice (applyTextLock keeps it).
            this.decisionService.getStatusRules(this.decision.id).subscribe({
              next: (rules) => {
                this.decision = { ...this.decision!, status: rules.status, status_rules: rules };
                this.applyTextLock();
              },
              error: () => {}
            });
          }
          return of(null);
        })
      );
    }
  }

  /** Create the decision; a duplicate refusal asks whether to open the existing one or create anyway. */
  private create(allowDuplicate: boolean): void {
    const formValue = this.form.value;
    const request: CreateDecisionRequest = {
      title: formValue.title,
      context: formValue.context,
      decision: formValue.decision,
      status: formValue.status === 'accepted' ? 'accepted' : 'proposed',
      consequences: formValue.consequences,
      space_ids: this.selectedSpaceIds,
      decision_type: this.selectedDecisionType || null,
      relationships: this.buildRelationshipPayload() as DecisionRelationshipInput[]
    };
    // An owner is sent only by someone who may name it (otherwise an admin or a steward assigns it)
    if (!this.ownerLocked) {
      request.owner_id = this.selectedOwnerId;
      request.owner_email = this.ownerEmail || undefined;
    }
    if (allowDuplicate) {
      request.allow_duplicate = true;
    }
    this.isSaving = true;
    this.decisionService.createDecision(request).subscribe({
      next: (decision) => {
        this.snackBar.open('Decision created successfully', 'Close', { duration: 3000 });
        // Saved: leaving this page must not ask about unsaved changes
        this.savedState = null;
        this.router.navigate(['/', this.tenant, 'decision', decision.id]);
      },
      error: (err) => {
        this.isSaving = false;
        const duplicate = duplicateRefusal(err);
        if (duplicate) {
          openDuplicateDialog(this.dialog, duplicate).subscribe((choice) => {
            if (choice === 'create') {
              this.create(true);
            } else if (choice === 'open') {
              // The existing decision is what the person wanted: nothing here to keep
              this.savedState = null;
              this.router.navigate(['/', this.tenant, 'decision', duplicate.existingId]);
            }
          });
          return;
        }
        const refusal = (err?.error || {}) as DecisionRefusal;
        if (refusal.code === 'not_permitted' && refusal.action === 'change_owner') {
          // Not allowed to name the owner: clear and lock the owner fields, keep the rest
          this.ownerRefusedByServer = refusal.error;
          this.selectedOwnerId = null;
          this.ownerEmail = '';
        } else if (refusal.code === 'not_permitted' && request.status === 'accepted') {
          // Not allowed to record it as accepted here: offer proposed, and say why
          this.acceptedRefusedByServer = refusal.error;
          this.form.get('status')?.setValue('proposed');
        }
        this.snackBar.open(refusal.error || 'Failed to create decision', 'Close', { duration: 6000 });
      }
    });
  }

  confirmDelete(): void {
    const dialogRef = this.dialog.open(ConfirmDialogComponent, {
      data: {
        title: 'Delete Decision',
        message: buildDecisionDeleteMessage(this.decision?.display_id || 'ADR-' + this.decision?.id),
        confirmText: 'Delete',
        cancelText: 'Cancel'
      }
    });

    dialogRef.afterClosed().subscribe(result => {
      if (result) {
        this.deleteDecision();
      }
    });
  }

  deleteDecision(): void {
    if (!this.decision) return;

    this.decisionService.deleteDecision(this.decision.id).subscribe({
      next: () => {
        this.snackBar.open('Decision deleted successfully', 'Close', { duration: 3000 });
        // Nothing left to save: leaving this page must not ask about unsaved changes
        this.savedState = null;
        this.router.navigate(['/']);
      },
      error: (err) => {
        this.snackBar.open(err.error?.error || 'Failed to delete decision', 'Close', { duration: 3000 });
      }
    });
  }

  /**
   * Everything the user can enter on this form, as one comparable value.
   * Owner, spaces and relationship rows are standalone ngModel fields, so
   * `form.dirty` alone does not notice changes to them.
   */
  private captureState(): string {
    const value = this.form.getRawValue();
    return JSON.stringify({
      title: value.title ?? '',
      status: value.status ?? '',
      context: value.context ?? '',
      decision: value.decision ?? '',
      consequences: value.consequences ?? '',
      change_reason: value.change_reason ?? '',
      space_ids: [...this.selectedSpaceIds].sort((a, b) => a - b),
      owner_id: this.selectedOwnerId ?? null,
      owner_email: this.ownerEmail || '',
      decision_type: this.selectedDecisionType || null,
      // A row with no target and no notes holds nothing the user would miss
      relationships: this.editableRelationships
        .filter((relationship) => relationship.target_decision_id || relationship.notes)
        .map((relationship) => ({
          target_decision_id: relationship.target_decision_id ?? null,
          relationship_type: relationship.relationship_type || '',
          notes: relationship.notes || ''
        }))
    });
  }

  /** Record the current input as the saved state: nothing would be lost by leaving now. */
  private markSaved(): void {
    this.savedState = this.captureState();
  }

  /** True when leaving now would lose something the user entered. */
  hasUnsavedChanges(): boolean {
    if (this.authService.isMasterAccount || this.savedState === null) {
      return false;
    }
    return this.captureState() !== this.savedState;
  }

  @HostListener('window:beforeunload', ['$event'])
  onBeforeUnload(event: BeforeUnloadEvent): void {
    if (this.hasUnsavedChanges()) {
      event.preventDefault();
      event.returnValue = '';
    }
  }

  /** Called by unsavedChangesGuard before the router leaves this page. */
  confirmDiscardChanges(): Observable<boolean> | boolean {
    if (!this.hasUnsavedChanges()) {
      return true;
    }

    return this.dialog.open(ConfirmDialogComponent, {
      data: {
        title: 'Unsaved Changes',
        message: 'You have unsaved changes. Are you sure you want to leave this page?',
        confirmText: 'Discard',
        cancelText: 'Keep Editing',
        isDanger: true
      }
    }).afterClosed().pipe(map(result => !!result));
  }
}
