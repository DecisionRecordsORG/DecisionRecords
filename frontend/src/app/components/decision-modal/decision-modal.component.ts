import { Component, HostListener, Inject, OnInit } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormBuilder, FormGroup, Validators, ReactiveFormsModule, FormsModule } from '@angular/forms';
import { MatDialogModule, MAT_DIALOG_DATA, MatDialogRef, MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router } from '@angular/router';
import { CreateDecisionRequest, DecisionRelationshipInput, DecisionService, UpdateDecisionRequest } from '../../services/decision.service';
import { AuthService } from '../../services/auth.service';
import { SpaceService } from '../../services/space.service';
import { CreationRules, Decision, DecisionReference, DecisionRefusal, DecisionRelationship, DecisionRelationshipCatalog, Space, TenantMember } from '../../models/decision.model';
import { ConfirmDialogComponent } from '../shared/confirm-dialog.component';
import { DecisionStatusPanelComponent } from '../shared/decision-status-panel.component';
import { DecisionLockNoticeComponent } from '../shared/decision-lock-notice.component';
import { DecisionHistoryListComponent } from '../shared/decision-history-list.component';
import { openStatusDialog } from '../shared/status-change-dialog.component';
import { openUnsavedChangesDialog } from '../shared/unsaved-changes-dialog.component';
import { duplicateRefusal, openDuplicateDialog } from '../shared/duplicate-decision-dialog.component';
import { buildDecisionDeleteMessage } from '../shared/decision-delete-message';
import { DECISION_FORM_COPY, DecisionFormCopy } from '../shared/decision-form-copy';
import { DecisionTemplate, DecisionTemplateService, decisionTypeOptions, formCopyFor } from '../../services/decision-template.service';
import { forkJoin, Observable, of } from 'rxjs';
import { catchError, filter, map, switchMap } from 'rxjs/operators';

/** The fields an organisation's "locked" setting keeps from being edited. */
const TEXT_FIELDS = ['title', 'context', 'decision', 'consequences'] as const;

// Modal mode types
export type DecisionModalMode = 'create' | 'view' | 'edit';

// Input data interface
export interface DecisionModalData {
  mode: DecisionModalMode;
  decisionId?: number;
  tenant: string;
}

// Output result interface
export interface DecisionModalResult {
  action: 'saved' | 'deleted' | 'cancelled';
  decision?: Decision;
}

@Component({
  selector: 'app-decision-modal',
  standalone: true,
  imports: [
    CommonModule,
    ReactiveFormsModule,
    FormsModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatSnackBarModule,
    MatTooltipModule,
    ConfirmDialogComponent,
    DecisionStatusPanelComponent,
    DecisionLockNoticeComponent,
    DecisionHistoryListComponent
  ],
  template: `
    <!-- Modal Header -->
    <div class="modal-header">
      <div class="header-left">
        <mat-icon class="header-icon">{{ getModeIcon() }}</mat-icon>
        <h2 mat-dialog-title>{{ getHeaderTitle() }}</h2>
        @if (!isCreate && decision) {
          <span class="decision-id-badge" [ngClass]="'status-badge-' + decision.status">
            {{ decision.display_id || 'ADR-' + decision.id }}
          </span>
        }
      </div>
      <div class="header-actions">
        @if (mode === 'view' && !authService.isMasterAccount) {
          <button mat-icon-button (click)="switchToEdit()" matTooltip="Edit Decision">
            <mat-icon>edit</mat-icon>
          </button>
        }
        <button mat-icon-button (click)="close()" matTooltip="Close">
          <mat-icon>close</mat-icon>
        </button>
      </div>
    </div>

    <!-- Modal Content -->
    <mat-dialog-content class="modal-content">
      @if (isLoading) {
        <div class="loading-container">
          <mat-spinner diameter="48"></mat-spinner>
          <p>Loading decision...</p>
        </div>
      } @else {
        <div class="content-grid" [class.create-mode]="isCreate">
          <!-- Left Column: Form -->
          <div class="form-column">
            @if (!isCreate && decision?.status_rules) {
              <app-decision-status-panel [decision]="decision!" [tenant]="data.tenant"
                                         [readOnly]="authService.isMasterAccount"
                                         [beforeAction]="resolveUnsavedChanges"
                                         (decisionChange)="onDecisionChanged($event)"></app-decision-status-panel>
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
            <form [formGroup]="form">
              <!-- Title (+ Status when creating) -->
              <div class="form-row">
                <mat-form-field appearance="outline" class="title-field">
                  <mat-label>{{ copy.title.label }}</mat-label>
                  <input matInput formControlName="title"
                         [readonly]="mode === 'view' || textLocked"
                         [placeholder]="copy.title.placeholder">
                  @if (mode !== 'view' && !textLocked) {
                    <mat-hint>{{ copy.title.hint }}</mat-hint>
                  }
                  @if (form.get('title')?.hasError('required') && form.get('title')?.touched) {
                    <mat-error>{{ copy.title.label }} is required</mat-error>
                  }
                </mat-form-field>

                @if (isCreate) {
                  <!-- A new decision starts as proposed or accepted; later changes go through Change status -->
                  <mat-form-field appearance="outline" class="status-field">
                    <mat-label>Status</mat-label>
                    <mat-select formControlName="status" data-testid="create-status-select">
                      <mat-option value="proposed">
                        <mat-icon>pending</mat-icon> Proposed
                      </mat-option>
                      <mat-option value="accepted" [disabled]="!canCreateAccepted"
                                  [matTooltip]="canCreateAccepted ? '' : acceptedRefusal">
                        <mat-icon>check_circle</mat-icon> Accepted
                      </mat-option>
                    </mat-select>
                    @if (!canCreateAccepted) {
                      <mat-hint data-testid="create-accepted-hint">Only proposed: ask an admin or steward to accept it</mat-hint>
                    }
                  </mat-form-field>
                }
              </div>

              <!-- Context -->
              <mat-form-field appearance="outline" class="full-width">
                <mat-label>{{ copy.context.label }}</mat-label>
                <textarea matInput formControlName="context" rows="5"
                          [readonly]="mode === 'view' || textLocked"
                          [placeholder]="copy.context.placeholder"></textarea>
                @if (mode !== 'view' && !textLocked) {
                  <mat-hint>{{ copy.context.hint }}</mat-hint>
                }
              </mat-form-field>

              <!-- Decision -->
              <mat-form-field appearance="outline" class="full-width">
                <mat-label>{{ copy.decision.label }}</mat-label>
                <textarea matInput formControlName="decision" rows="5"
                          [readonly]="mode === 'view' || textLocked"
                          [placeholder]="copy.decision.placeholder"></textarea>
                @if (mode !== 'view' && !textLocked) {
                  <mat-hint>{{ copy.decision.hint }}</mat-hint>
                }
              </mat-form-field>

              <!-- Consequences -->
              <mat-form-field appearance="outline" class="full-width">
                <mat-label>{{ copy.consequences.label }}</mat-label>
                <textarea matInput formControlName="consequences" rows="5"
                          [readonly]="mode === 'view' || textLocked"
                          [placeholder]="copy.consequences.placeholder"></textarea>
                @if (mode !== 'view' && !textLocked) {
                  <mat-hint>{{ copy.consequences.hint }}</mat-hint>
                }
              </mat-form-field>

              @if (mode !== 'view' && templateCaution) {
                <p class="template-caution" data-testid="template-caution">
                  <mat-icon>info</mat-icon>
                  <span>{{ templateCaution }}</span>
                </p>
              }

              <!-- Change Reason (edit mode only) -->
              @if (mode === 'edit') {
                <mat-form-field appearance="outline" class="full-width">
                  <mat-label>Change Reason (optional)</mat-label>
                  <input matInput formControlName="change_reason"
                         placeholder="Why are you making this change?">
                </mat-form-field>
              }

              <!-- Master Account Notice -->
              @if (authService.isMasterAccount) {
                <div class="read-only-notice">
                  <mat-icon>info</mat-icon>
                  Master accounts can view but not modify decisions
                </div>
              }
            </form>
          </div>

          <!-- Right Column: Metadata & Settings -->
          <div class="side-panel">
            <!-- Spaces Card -->
            @if (spaces.length > 0) {
              <div class="meta-card">
                <div class="meta-card-header">
                  <mat-icon>folder</mat-icon>
                  <span>Spaces</span>
                </div>
                <div class="meta-card-content spaces-content">
                  @if (mode === 'view') {
                    <div class="spaces-list">
                      @for (spaceId of selectedSpaceIds; track spaceId) {
                        <span class="space-chip">{{ getSpaceName(spaceId) }}</span>
                      }
                      @if (selectedSpaceIds.length === 0) {
                        <span class="no-spaces">No spaces assigned</span>
                      }
                    </div>
                  } @else {
                    <mat-form-field appearance="outline" class="full-width compact-field">
                      <mat-select [(ngModel)]="selectedSpaceIds" [ngModelOptions]="{standalone: true}"
                                  multiple [disabled]="authService.isMasterAccount"
                                  placeholder="Select spaces">
                        @for (space of spaces; track space.id) {
                          <mat-option [value]="space.id">
                            {{ space.name }}
                            @if (space.is_default) {
                              <span class="default-badge">(Default)</span>
                            }
                          </mat-option>
                        }
                      </mat-select>
                    </mat-form-field>
                    <p class="field-hint">Organize this decision in one or more spaces</p>
                  }
                </div>
              </div>
            }

            <!-- Decision Type Card -->
            @if (mode !== 'view' ? decisionTypeOptions.length > 0 : !!decision?.decision_type) {
              <div class="meta-card" data-testid="decision-type-card">
                <div class="meta-card-header">
                  <mat-icon>label</mat-icon>
                  <span>Decision Type</span>
                </div>
                <div class="meta-card-content">
                  @if (mode === 'view') {
                    <span class="decision-type-chip" data-testid="decision-type-value">{{ decision?.decision_type }}</span>
                  } @else {
                    <mat-form-field appearance="outline" class="full-width compact-field">
                      <mat-label>Type (optional)</mat-label>
                      <mat-select data-testid="decision-type-select" [panelWidth]="null"
                                  [(ngModel)]="selectedDecisionType" [ngModelOptions]="{standalone: true}"
                                  [disabled]="authService.isMasterAccount">
                        <mat-option [value]="null">-- None --</mat-option>
                        @for (type of decisionTypeOptions; track type) {
                          <mat-option [value]="type">{{ type }}</mat-option>
                        }
                      </mat-select>
                    </mat-form-field>
                    <p class="field-hint">The kind of decision this is, from your organisation's decision template</p>
                  }
                </div>
              </div>
            }

            <!-- Decision Owner Card -->
            <div class="meta-card">
              <div class="meta-card-header">
                <mat-icon>person_outline</mat-icon>
                <span>Decision Owner</span>
              </div>
              <div class="meta-card-content">
                @if (mode === 'view') {
                  @if (decision?.owner || decision?.owner_email) {
                    <div class="owner-display">
                      <mat-icon>person</mat-icon>
                      <span>{{ decision?.owner?.name || decision?.owner?.email || decision?.owner_email }}</span>
                    </div>
                  } @else {
                    <span class="no-owner">No owner assigned</span>
                  }
                } @else {
                  <mat-form-field appearance="outline" class="full-width compact-field">
                    <mat-label>Team member</mat-label>
                    <mat-select [(ngModel)]="selectedOwnerId" [ngModelOptions]="{standalone: true}"
                                [disabled]="authService.isMasterAccount || ownerLocked" data-testid="owner-select">
                      <mat-option [value]="null">-- None --</mat-option>
                      @for (member of tenantMembers; track member.id) {
                        <mat-option [value]="member.id">
                          {{ member.name }}
                        </mat-option>
                      }
                    </mat-select>
                  </mat-form-field>
                  <div class="or-divider-row">
                    <span class="or-line"></span>
                    <span class="or-text">or</span>
                    <span class="or-line"></span>
                  </div>
                  <mat-form-field appearance="outline" class="full-width compact-field">
                    <mat-label>External email</mat-label>
                    <input matInput [(ngModel)]="ownerEmail" [ngModelOptions]="{standalone: true}"
                           placeholder="someone@external.com" type="email"
                           [disabled]="authService.isMasterAccount || ownerLocked" data-testid="owner-email-input">
                  </mat-form-field>
                  @if (ownerLocked) {
                    <p class="field-hint owner-locked" data-testid="owner-locked-reason">{{ ownerLockedReason }}</p>
                  } @else {
                    <p class="field-hint">The person who made this decision (may differ from who logged it)</p>
                  }
                }
              </div>
            </div>

            <div class="meta-card">
              <div class="meta-card-header">
                <mat-icon>account_tree</mat-icon>
                <span>Decision Relationships</span>
              </div>
              <div class="meta-card-content">
                @if (mode === 'view') {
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
                    <span class="no-owner">No relationships recorded</span>
                  }
                } @else {
                  @if (getRelationshipTypeOptions().length === 0) {
                    <p class="field-hint">No relationship classes are enabled for this tenant yet.</p>
                  } @else {
                    <div class="relationship-editor-list">
                      @for (relationship of editableRelationships; track $index; let i = $index) {
                        <div class="relationship-editor-row">
                          <mat-form-field appearance="outline" class="full-width compact-field">
                            <mat-label>Relationship</mat-label>
                            <mat-select [(ngModel)]="relationship.relationship_type" [ngModelOptions]="{standalone: true}">
                              @for (relationshipType of getRelationshipTypeOptions(); track relationshipType.key) {
                                <mat-option [value]="relationshipType.key">{{ relationshipType.label }}</mat-option>
                              }
                            </mat-select>
                          </mat-form-field>

                          <mat-form-field appearance="outline" class="full-width compact-field">
                            <mat-label>Decision</mat-label>
                            <mat-select [(ngModel)]="relationship.target_decision_id" [ngModelOptions]="{standalone: true}">
                              @for (reference of getRelationshipDecisionOptions(); track reference.id) {
                                <mat-option [value]="reference.id">
                                  {{ reference.display_id || ('ADR-' + reference.id) }} · {{ reference.title }}
                                </mat-option>
                              }
                            </mat-select>
                          </mat-form-field>

                          <mat-form-field appearance="outline" class="full-width compact-field">
                            <mat-label>Notes (optional)</mat-label>
                            <input matInput [(ngModel)]="relationship.notes" [ngModelOptions]="{standalone: true}">
                          </mat-form-field>

                          <button mat-icon-button color="warn" (click)="removeRelationship(i)" matTooltip="Remove relationship">
                            <mat-icon>delete</mat-icon>
                          </button>
                        </div>
                      }
                    </div>

                    <button mat-stroked-button type="button" (click)="addRelationship()" [disabled]="authService.isMasterAccount">
                      <mat-icon>add_link</mat-icon>
                      Add Relationship
                    </button>
                    <p class="field-hint">Use <strong>Supersedes</strong> to replace an older decision and move it into superseded status.</p>
                  }
                }
              </div>
            </div>

            <!-- Details Card (view/edit only) -->
            @if (!isCreate && decision) {
              <div class="meta-card">
                <div class="meta-card-header">
                  <mat-icon>info</mat-icon>
                  <span>Details</span>
                </div>
                <div class="meta-card-content">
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
                </div>
              </div>

              <!-- Change History Card -->
              @if (decision.history && decision.history.length > 0) {
                <div class="history-card">
                  <div class="history-card-header">
                    <mat-icon>history</mat-icon>
                    <span>Change History</span>
                    <span class="history-count">{{ decision.history.length }}</span>
                  </div>
                  <div class="history-scroll">
                    <app-decision-history-list [history]="decision.history" [copy]="copy"
                                               [tenant]="data.tenant"></app-decision-history-list>
                  </div>
                </div>
              }
            }
          </div>
        </div>
      }
    </mat-dialog-content>

    <!-- Modal Footer Actions -->
    <mat-dialog-actions align="end">
      @if (mode === 'view') {
        <button mat-button (click)="close()">Close</button>
      } @else {
        <button mat-button (click)="close()">Cancel</button>

        @if (!isCreate && authService.canDeleteDecisions && !authService.isMasterAccount) {
          <button mat-button color="warn" (click)="confirmDelete()">
            <mat-icon>delete</mat-icon>
            Delete
          </button>
        }

        @if (!authService.isMasterAccount) {
          <button mat-flat-button color="primary"
                  (click)="onSubmit()"
                  [disabled]="form.invalid || isSaving">
            <mat-spinner *ngIf="isSaving" diameter="18"></mat-spinner>
            <mat-icon *ngIf="!isSaving">{{ isCreate ? 'add' : 'save' }}</mat-icon>
            <span>{{ isSaving ? 'Saving...' : (isCreate ? 'Create Decision' : 'Save Changes') }}</span>
          </button>
        }
      }
    </mat-dialog-actions>
  `,
  styles: [`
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

    /* Modal Header */
    .modal-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 16px 24px;
      border-bottom: 1px solid #e0e0e0;
      background: linear-gradient(135deg, #f8f9fa 0%, #ffffff 100%);
    }

    .header-left {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    .header-icon {
      color: #3b82f6;
      display: flex;
    }

    h2[mat-dialog-title] {
      margin: 0;
      padding: 0;
      font-size: 20px;
      font-weight: 600;
      color: #1a1a1a;
      font-family: 'Plus Jakarta Sans', sans-serif;
    }

    :host ::ng-deep .mat-mdc-dialog-title {
      padding: 0 0 18px 0 !important;
      margin: 0 !important;
    }

    .decision-id-badge {
      padding: 6px 14px;
      border-radius: 20px;
      font-size: 13px;
      font-weight: 600;
    }

    .status-badge-proposed { background: #fff3e0; color: #e65100; }
    .status-badge-accepted { background: #e8f5e9; color: #2e7d32; }
    .status-badge-archived { background: #eceff1; color: #546e7a; }
    .status-badge-superseded { background: #e3f2fd; color: #1565c0; }

    .header-actions {
      display: flex;
      gap: 4px;
    }

    /* Modal Content */
    .modal-content {
      padding: 0 !important;
      max-height: calc(85vh - 140px);
      overflow-y: auto;
    }

    .loading-container {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 64px;
      gap: 16px;
      color: #666;
    }

    .content-grid {
      display: grid;
      grid-template-columns: 1fr 320px;
      gap: 0;
      min-height: 100%;
    }

    @media (max-width: 900px) {
      .content-grid {
        grid-template-columns: 1fr;
      }
      .side-panel {
        border-left: none;
        border-top: 1px solid #e0e0e0;
      }
    }

    /* Form Column */
    .form-column {
      padding: 24px;
      overflow-y: auto;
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
      margin-bottom: 12px;
    }

    .default-badge {
      font-size: 11px;
      color: #888;
      margin-left: 4px;
    }

    /* Textarea in view mode - improve text contrast */
    textarea[readonly] {
      color: #1a1a1a !important;
      -webkit-text-fill-color: #1a1a1a !important;
    }

    input[readonly] {
      color: #1a1a1a !important;
      -webkit-text-fill-color: #1a1a1a !important;
    }

    /* Disabled inputs should still be readable */
    :host ::ng-deep .mat-mdc-form-field-disabled .mdc-text-field__input {
      color: #1a1a1a !important;
      -webkit-text-fill-color: #1a1a1a !important;
    }

    .read-only-notice {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 16px;
      background: #fff3e0;
      color: #e65100;
      border-radius: 8px;
      margin-top: 16px;
    }

    /* Side Panel */
    .side-panel {
      background: #f8f9fa;
      border-left: 1px solid #e0e0e0;
      padding: 24px;
      display: flex;
      flex-direction: column;
      gap: 20px;
      overflow-y: auto;
    }

    /* Meta Card */
    .meta-card {
      background: white;
      border-radius: 12px;
      overflow: hidden;
      box-shadow: 0 1px 3px rgba(0,0,0,0.08);
    }

    .meta-card-header {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 16px;
      background: linear-gradient(135deg, #f8f9fa 0%, #ffffff 100%);
      border-bottom: 1px solid #e9ecef;
      font-size: 14px;
      font-weight: 600;
      color: #1a1a1a;
    }

    .meta-card-header mat-icon {
      color: #3b82f6;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    .meta-card-content {
      padding: 16px;
    }

    .meta-item {
      padding: 14px;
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
      margin-bottom: 6px;
    }

    .meta-icon {
      font-size: 16px;
      width: 16px;
      height: 16px;
      color: #757575;
    }

    .meta-label {
      font-size: 11px;
      font-weight: 600;
      color: #666;
      text-transform: uppercase;
      letter-spacing: 0.5px;
    }

    .meta-value {
      display: block;
      font-size: 14px;
      font-weight: 600;
      color: #1a1a1a;
      margin-bottom: 2px;
    }

    .meta-time {
      display: block;
      font-size: 12px;
      color: #888;
    }

    .meta-user {
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      color: #555;
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px solid #e9ecef;
    }

    .meta-user mat-icon {
      font-size: 14px;
      width: 14px;
      height: 14px;
      color: #888;
    }

    /* History Card */
    .history-card {
      background: white;
      border-radius: 12px;
      overflow: hidden;
      box-shadow: 0 1px 3px rgba(0,0,0,0.08);
    }

    .history-card-header {
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 16px;
      background: linear-gradient(135deg, #f8f9fa 0%, #ffffff 100%);
      border-bottom: 1px solid #e9ecef;
      font-size: 14px;
      font-weight: 600;
      color: #1a1a1a;
    }

    .history-card-header mat-icon {
      color: #3b82f6;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    .history-count {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: 22px;
      height: 22px;
      padding: 0 6px;
      background: linear-gradient(135deg, #e3f2fd 0%, #bbdefb 100%);
      border-radius: 11px;
      font-size: 12px;
      font-weight: 600;
      color: #1565c0;
      margin-left: auto;
    }

    .history-scroll {
      padding: 12px;
      max-height: 400px;
      overflow-y: auto;
    }

    .compact-field {
      margin-bottom: 8px !important;
    }

    .field-hint {
      margin: 0;
      font-size: 12px;
      color: #666;
      line-height: 1.4;
    }

    .spaces-content {
      padding: 12px 16px 16px;
    }

    .spaces-list {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }

    .space-chip {
      display: inline-flex;
      align-items: center;
      padding: 6px 12px;
      background: linear-gradient(135deg, #e3f2fd 0%, #bbdefb 100%);
      border-radius: 16px;
      font-size: 13px;
      font-weight: 500;
      color: #1565c0;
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

    .no-spaces, .no-owner {
      font-size: 13px;
      color: #888;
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

    .owner-display {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 14px;
      font-weight: 500;
      color: #1a1a1a;
    }

    .owner-display mat-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
      color: #666;
    }

    .or-divider-row {
      display: flex;
      align-items: center;
      gap: 12px;
      margin: 8px 0;
    }

    .or-line {
      flex: 1;
      height: 1px;
      background: #e0e0e0;
    }

    .or-text {
      font-size: 12px;
      color: #888;
      font-style: italic;
    }

    /* Modal Footer */
    mat-dialog-actions {
      padding: 16px 24px !important;
      border-top: 1px solid #e0e0e0;
      background: #fafafa;
      gap: 12px;
    }

    /* Fix icon alignment in buttons */
    :host ::ng-deep mat-dialog-actions .mdc-button__label {
      display: inline-flex;
      align-items: center;
      gap: 8px;
    }

    :host ::ng-deep mat-dialog-actions button mat-icon {
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    :host ::ng-deep mat-dialog-actions button mat-spinner {
      margin-right: 4px;
    }
  `]
})
export class DecisionModalComponent implements OnInit {
  // Headings and prompts come from the tenant's decision template; General until it has loaded
  copy: DecisionFormCopy = DECISION_FORM_COPY;
  template: DecisionTemplate | null = null;
  selectedDecisionType: string | null = null;
  mode: DecisionModalMode;
  decision: Decision | null = null;
  form: FormGroup;
  isLoading = false;
  isSaving = false;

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
  private isConfirmingClose = false;
  // The status changed in this modal (Change status, Undo, Reopen): the list must reload on close
  private statusChanged = false;

  // Creating: the statuses this person may create with, from the server (unknown until loaded)
  private creationRules: CreationRules | null = null;
  private acceptedRefusedByServer: string | null = null;
  private ownerRefusedByServer: string | null = null;

  // Computed properties
  get isCreate(): boolean { return this.mode === 'create'; }
  get isView(): boolean { return this.mode === 'view'; }
  get isEdit(): boolean { return this.mode === 'edit'; }

  constructor(
    public dialogRef: MatDialogRef<DecisionModalComponent>,
    @Inject(MAT_DIALOG_DATA) public data: DecisionModalData,
    private fb: FormBuilder,
    private decisionService: DecisionService,
    public authService: AuthService,
    private spaceService: SpaceService,
    private snackBar: MatSnackBar,
    private dialog: MatDialog,
    private templateService: DecisionTemplateService,
    private router: Router
  ) {
    this.mode = data.mode;
    // Esc and backdrop clicks must not close the dialog directly: they go through
    // close(), like the X and Cancel buttons, so unsaved input is never dropped silently.
    // Subscribed here rather than in ngOnInit so they work from the first moment.
    this.dialogRef.disableClose = true;
    this.dialogRef.backdropClick().subscribe(() => this.close());
    this.dialogRef.keydownEvents()
      .pipe(filter((event) => event.key === 'Escape'))
      .subscribe((event) => {
        event.preventDefault();
        this.close();
      });
    this.form = this.fb.group({
      title: ['', Validators.required],
      status: ['proposed', Validators.required],
      context: [''],
      decision: [''],
      consequences: [''],
      change_reason: ['']
    });
  }

  /** The title, context, decision and consequences cannot be edited (the organisation locks agreed decisions). */
  get textLocked(): boolean {
    return !this.isCreate && !!this.decision?.status_rules?.text_locked;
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

  /**
   * The owner cannot be set by this person (the organisation's "who may change the status"
   * setting): when creating, only admins and stewards name the owner under
   * owner_and_stewards; afterwards, status_rules says whether this person may change it.
   */
  get ownerLocked(): boolean {
    if (this.isCreate) {
      return !!this.ownerRefusedByServer || this.creationRules?.can_set_owner === false;
    }
    return this.decision?.status_rules?.can_change_owner === false;
  }

  get ownerLockedReason(): string {
    if (this.isCreate) {
      return this.ownerRefusedByServer
        || this.creationRules?.cannot_set_owner_reason
        || 'In this organisation an admin or a steward assigns the owner.';
    }
    return this.decision?.status_rules?.cannot_change_owner_reason
      || 'In this organisation only some people may change the owner.';
  }

  /** Creating: the server says which statuses this person may create a decision with. */
  private loadCreationRules(): void {
    if (!this.isCreate || this.authService.isMasterAccount) {
      return;
    }
    this.decisionService.getCreationRules().pipe(
      catchError(() => of(null))
    ).subscribe((rules) => {
      this.creationRules = rules;
      if (this.form.get('status')?.value === 'accepted' && !this.canCreateAccepted) {
        this.form.get('status')?.setValue('proposed');
      }
      // Creating without the right to name the owner: no owner is chosen or sent
      if (this.ownerLocked) {
        this.selectedOwnerId = null;
        this.ownerEmail = '';
      }
    });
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
    if (this.isView || !this.textLocked || !this.decision || this.authService.isMasterAccount) {
      return false;
    }
    return TEXT_FIELDS.some((name) => (this.form.get(name)?.value ?? '') !== ((this.decision as any)[name] ?? ''));
  }

  /** "Put back the saved text": the person chose to drop text that cannot be saved. */
  discardTextChanges(): void {
    this.applyTextLock(true);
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
          this.resetFormToDecision(this.decision!);
          return of(this.decision);
        }
        return of(null);
      })
    );
  };

  /** After Change status, Undo or Reopen: the decision as the server returned it. */
  onDecisionChanged(decision: Decision): void {
    const unsaved = this.hasUnsavedChanges();
    this.decision = { ...this.decision, ...decision };
    this.statusChanged = true;
    this.form.get('status')?.setValue(decision.status, { emitEvent: false });
    this.applyTextLock();
    if (!unsaved) {
      this.markSaved();
    }
  }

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

  /** "Supersede" on a locked decision: the full-page form for a new decision that supersedes this one. */
  startSupersede(): void {
    this.resolveUnsavedChanges().subscribe((decision) => {
      if (!decision) {
        return;
      }
      this.dialogRef.close(this.closeResult());
      this.router.navigate(['/', this.data.tenant, 'decision', 'new'], { queryParams: { supersedes: decision.id } });
    });
  }

  /** What closing without saving tells the list: reload when the status changed here. */
  private closeResult(): DecisionModalResult {
    return this.statusChanged
      ? { action: 'saved', decision: this.decision || undefined }
      : { action: 'cancelled' };
  }

  /** The template's types, plus this decision's own type when the template does not list it. */
  get decisionTypeOptions(): string[] {
    return decisionTypeOptions(this.template, this.decision?.decision_type);
  }

  get templateCaution(): string | null {
    return this.template?.caution || null;
  }

  /** The form works without it: on failure the General headings stay and no types are offered. */
  private loadTemplate(): void {
    this.templateService.getTenantTemplate().subscribe({
      next: (tenantTemplate) => {
        this.template = tenantTemplate.template;
        this.copy = formCopyFor(tenantTemplate.template);
      },
      error: () => {}
    });
  }

  ngOnInit(): void {
    if (this.isView) {
      this.form.disable();
    }
    if (!this.authService.isMasterAccount) {
      this.loadTemplate();
    }

    if (!this.isCreate && this.data.decisionId) {
      this.loadDecision(this.data.decisionId);
    } else {
      // A new decision starts from the empty form
      this.markSaved();
      this.loadSpacesAndMembers();
      this.loadCreationRules();
    }

    // Disable form for master account
    if (this.authService.isMasterAccount) {
      this.form.disable();
    }
  }

  loadSpacesAndMembers(): void {
    forkJoin({
      spaces: this.spaceService.getSpaces().pipe(catchError(() => of([] as Space[]))),
      // Available to every tenant member; the owner picker stays empty if it fails
      members: this.decisionService.getTenantMembers().pipe(catchError(() => of([] as TenantMember[]))),
      relationshipCatalog: this.decisionService.getDecisionRelationshipCatalog().pipe(
        catchError(() => of({ packs: [], types: [] } as DecisionRelationshipCatalog))
      ),
      decisionReferences: this.decisionService.getDecisionReferences().pipe(catchError(() => of([])))
    }).subscribe({
      next: ({ spaces, members, relationshipCatalog, decisionReferences }) => {
        this.spaces = spaces;
        this.tenantMembers = members;
        this.relationshipCatalog = relationshipCatalog;
        this.decisionReferences = decisionReferences;

        // For new decisions, pre-select the default space
        if (this.isCreate) {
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
        console.error('Failed to load spaces/members', err);
      }
    });
  }

  loadDecision(id: number): void {
    this.isLoading = true;

    forkJoin({
      decision: this.decisionService.getDecision(id),
      spaces: this.spaceService.getSpaces().pipe(catchError(() => of([] as Space[]))),
      // Available to every tenant member; the owner picker stays empty if it fails
      members: this.decisionService.getTenantMembers().pipe(catchError(() => of([] as TenantMember[]))),
      relationshipCatalog: this.decisionService.getDecisionRelationshipCatalog().pipe(
        catchError(() => of({ packs: [], types: [] } as DecisionRelationshipCatalog))
      ),
      decisionReferences: this.decisionService.getDecisionReferences().pipe(catchError(() => of([])))
    }).subscribe({
      next: ({ decision, spaces, members, relationshipCatalog, decisionReferences }) => {
        this.decision = decision;
        // GET /api/decisions/<id> gives full space records (the list gives summaries)
        this.spaces = spaces.length > 0 ? spaces : ((decision.spaces || []) as Space[]);
        this.tenantMembers = members;
        this.relationshipCatalog = relationshipCatalog;
        this.decisionReferences = decisionReferences;

        if (this.isView || this.authService.isMasterAccount) {
          this.form.disable();
        }
        this.resetFormToDecision(decision);
        this.isLoading = false;
      },
      error: (err) => {
        this.snackBar.open('Failed to load decision', 'Close', { duration: 3000 });
        this.dialogRef.close();
      }
    });
  }

  getModeIcon(): string {
    switch (this.mode) {
      case 'create': return 'add_circle';
      case 'view': return 'visibility';
      case 'edit': return 'edit_note';
      default: return 'article';
    }
  }

  getHeaderTitle(): string {
    switch (this.mode) {
      case 'create': return 'New Decision';
      case 'view': return 'View Decision';
      case 'edit': return 'Edit Decision';
      default: return 'Decision';
    }
  }

  getSpaceName(spaceId: number): string {
    const space = this.spaces.find(s => s.id === spaceId);
    return space?.name || 'Unknown';
  }

  switchToEdit(): void {
    this.mode = 'edit';
    this.form.enable();
    if (this.authService.isMasterAccount) {
      this.form.disable();
    }
    this.applyTextLock();
  }

  getRelationshipTypeOptions() {
    return this.relationshipCatalog?.types || [];
  }

  getRelationshipDecisionOptions(): DecisionReference[] {
    return this.decisionReferences.filter((reference) => reference.id !== this.decision?.id);
  }

  getOutgoingRelationships(): DecisionRelationship[] {
    return this.decision?.outgoing_relationships || [];
  }

  getIncomingRelationships(): DecisionRelationship[] {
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

  onSubmit(): void {
    if (this.form.invalid || this.authService.isMasterAccount) return;

    const relationshipValidationError = this.validateEditableRelationships();
    if (relationshipValidationError) {
      this.snackBar.open(relationshipValidationError, 'Close', { duration: 4000 });
      return;
    }

    if (this.isCreate) {
      this.create(false);
      return;
    }

    this.saveEdits().subscribe((decision) => {
      if (decision) {
        this.dialogRef.close({ action: 'saved', decision } as DecisionModalResult);
      }
    });
  }

  /**
   * Save the edits to the decision without closing. Emits the saved decision, or null when
   * nothing was saved (the refusal is shown). Used by Save Changes and by "Save" in the
   * unsaved-changes question.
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
    // The status is not edited here (Change status does that); locked text is not sent
    const payload: UpdateDecisionRequest = {
      space_ids: this.selectedSpaceIds,
      decision_type: this.selectedDecisionType || null,
      relationships: this.buildRelationshipPayload() as DecisionRelationshipInput[]
    };
    // The owner is left out when this person may not change it (absent means unchanged)
    if (!this.ownerLocked) {
      payload.owner_id = this.selectedOwnerId;
      payload.owner_email = this.ownerEmail || undefined;
    }
    if (!this.textLocked) {
      payload.title = formValue.title;
      payload.context = formValue.context;
      payload.decision = formValue.decision;
      payload.consequences = formValue.consequences;
    }
    if (formValue.change_reason) {
      payload.change_reason = formValue.change_reason;
    }

    return this.decisionService.updateDecision(this.decision.id, payload).pipe(
      map((decision) => {
        this.isSaving = false;
        this.decision = decision;
        // The list reloads on close: something was saved here
        this.statusChanged = true;
        this.resetFormToDecision(decision);
        this.snackBar.open('Decision updated successfully', 'Close', { duration: 3000 });
        return decision as Decision | null;
      }),
      catchError((err) => {
        this.isSaving = false;
        const refusal = (err?.error || {}) as DecisionRefusal;
        this.snackBar.open(refusal.error || 'Failed to save decision', 'Close', { duration: 6000 });
        if (refusal.code === 'not_permitted' && refusal.action === 'change_owner' && this.decision) {
          // Not allowed to change the owner: put the stored owner back and lock the field,
          // keeping every other edit so the next Save goes through
          this.selectedOwnerId = this.decision.owner_id || null;
          this.ownerEmail = this.decision.owner_email || '';
          if (this.decision.status_rules) {
            this.decision = {
              ...this.decision,
              status_rules: { ...this.decision.status_rules, can_change_owner: false, cannot_change_owner_reason: refusal.error }
            };
          }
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
        this.dialogRef.close({ action: 'saved', decision } as DecisionModalResult);
      },
      error: (err) => {
        this.isSaving = false;
        const duplicate = duplicateRefusal(err);
        if (duplicate) {
          openDuplicateDialog(this.dialog, duplicate).subscribe((choice) => {
            if (choice === 'create') {
              this.create(true);
            } else if (choice === 'open') {
              this.dialogRef.close({ action: 'cancelled' } as DecisionModalResult);
              this.router.navigate(['/', this.data.tenant, 'decision', duplicate.existingId]);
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
        this.snackBar.open(refusal.error || 'Failed to save decision', 'Close', { duration: 6000 });
      }
    });
  }

  confirmDelete(): void {
    const dialogRef = this.dialog.open(ConfirmDialogComponent, {
      data: {
        title: 'Delete Decision',
        message: buildDecisionDeleteMessage(this.decision?.display_id || 'ADR-' + this.decision?.id),
        confirmText: 'Delete',
        cancelText: 'Cancel',
        isDanger: true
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
        this.dialogRef.close({ action: 'deleted' } as DecisionModalResult);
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

  /** True when closing now would lose something the user entered. */
  hasUnsavedChanges(): boolean {
    if (this.isView || this.authService.isMasterAccount || this.savedState === null) {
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

  /** Single way out for the X and Cancel buttons, the Esc key and backdrop clicks. */
  close(): void {
    if (this.isConfirmingClose) {
      return;
    }

    if (!this.hasUnsavedChanges()) {
      this.dialogRef.close(this.closeResult());
      return;
    }

    this.isConfirmingClose = true;
    const confirmRef = this.dialog.open(ConfirmDialogComponent, {
      data: {
        title: 'Unsaved Changes',
        message: 'You have unsaved changes. Are you sure you want to close?',
        confirmText: 'Discard',
        cancelText: 'Keep Editing',
        isDanger: true
      }
    });

    confirmRef.afterClosed().subscribe(result => {
      this.isConfirmingClose = false;
      if (result) {
        this.dialogRef.close(this.closeResult());
      }
    });
  }
}
