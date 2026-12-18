import { AfterViewChecked, Component, ElementRef, HostListener, OnInit, ViewChild } from '@angular/core';
import { CommonModule, Location } from '@angular/common';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { FormBuilder, FormGroup, Validators, ReactiveFormsModule, FormsModule } from '@angular/forms';
import { TextFieldModule } from '@angular/cdk/text-field';
import { MAT_FORM_FIELD_DEFAULT_OPTIONS, MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatTooltipModule } from '@angular/material/tooltip';
import { CreateDecisionRequest, DecisionRelationshipInput, DecisionService, UpdateDecisionRequest } from '../../services/decision.service';
import { AuthService } from '../../services/auth.service';
import { SpaceService } from '../../services/space.service';
import { CreationRules, Decision, DecisionReference, DecisionRefusal, DecisionRelationshipCatalog, Space, TenantMember, User } from '../../models/decision.model';
import { ConfirmDialogComponent } from '../shared/confirm-dialog.component';
import { NEW_SPACE_NOT_ALLOWED, openNewSpaceDialog, withNewSpace } from '../shared/new-space-dialog.component';
import { MatDividerModule } from '@angular/material/divider';
import { MatSelect } from '@angular/material/select';
import { MatOptionSelectionChange } from '@angular/material/core';
import { DecisionLockNoticeComponent } from '../shared/decision-lock-notice.component';
import { duplicateRefusal, openDuplicateDialog } from '../shared/duplicate-decision-dialog.component';
import { HasUnsavedChanges } from '../../guards/unsaved-changes.guard';
import { DECISION_FORM_COPY, DecisionFormCopy } from '../shared/decision-form-copy';
import { DecodeEntitiesPipe } from '../shared/decode-entities';
import { DecisionPlainTextPipe, DecisionTextPipe, storedTextForEditing } from '../shared/decision-text';
import { statusIcon, statusLabel } from '../shared/decision-status';
import { DecisionTemplate, DecisionTemplateService, decisionTypeOptions, formCopyFor } from '../../services/decision-template.service';
import { Observable, isObservable, of } from 'rxjs';
import { DecisionPageMessageService } from '../../services/decision-page-message.service';
import { map, catchError } from 'rxjs/operators';

/** The value of "New space…" in the Spaces select: no space has it. */
export const NEW_SPACE_OPTION = -1;

/** The fields an organisation's "locked" setting keeps from being edited. */
const TEXT_FIELDS = ['title', 'context', 'decision', 'consequences'] as const;

/**
 * The decision form: creating a decision (/:tenant/decision/new) and editing one
 * (/:tenant/decision/:id/edit). Reading a decision is the decision page
 * (DecisionViewComponent); this form is the deliberate second step. Save returns
 * to the decision page; Cancel goes back without saving, asking first when
 * something typed would be lost.
 */
@Component({
  selector: 'app-decision-detail',
  standalone: true,
  imports: [
    CommonModule,
    RouterModule,
    ReactiveFormsModule,
    FormsModule,
    TextFieldModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    MatDividerModule,
    MatButtonModule,
    MatIconModule,
    MatProgressSpinnerModule,
    MatSnackBarModule,
    MatDialogModule,
    MatTooltipModule,
    DecisionLockNoticeComponent,
    DecodeEntitiesPipe,
    DecisionTextPipe,
    DecisionPlainTextPipe
  ],
  // Hints wrap onto as many lines as they need instead of running into the next field
  providers: [{ provide: MAT_FORM_FIELD_DEFAULT_OPTIONS, useValue: { subscriptSizing: 'dynamic' } }],
  template: `
    <div class="decision-form-page">
      <a class="back-link" [routerLink]="backLink" data-testid="form-back-link">
        <mat-icon aria-hidden="true">arrow_back</mat-icon>
        <span>{{ isNew ? 'Decisions' : 'Back to ' + (decision ? displayId : 'the decision') }}</span>
      </a>

      @if (isLoading) {
        <div class="loading" role="status" aria-live="polite">
          <mat-spinner diameter="32"></mat-spinner>
          <span>Opening the decision</span>
        </div>
      } @else {
        <header class="form-header">
          @if (!isNew && decision) {
            <p class="kicker">
              <span class="decision-id">{{ displayId }}</span>
              <span class="status-chip" [ngClass]="'status-' + decision.status" data-testid="decision-status">
                <mat-icon class="status-icon" aria-hidden="true">{{ statusIcon(decision.status) }}</mat-icon>{{ statusLabel(decision.status) }}
              </span>
            </p>
          }
          <h1 class="form-title" tabindex="-1" #heading data-testid="form-title">{{ isNew ? 'New decision' : 'Edit decision' }}</h1>
          @if (!isNew) {
            <p class="form-intro">The status changes on the decision page, with Change status.</p>
          }
        </header>

        @if (isNew && supersedesTarget) {
          <p class="supersede-notice" data-testid="supersede-notice">
            <mat-icon aria-hidden="true">swap_horiz</mat-icon>
            <span>
              This new decision supersedes {{ supersedesTarget.display_id || ('ADR-' + supersedesTarget.id) }}
              ({{ supersedesTarget.title | decodeEntities }}). When you create it, {{ supersedesTarget.display_id || ('ADR-' + supersedesTarget.id) }}
              becomes superseded.
            </span>
          </p>
        }
        @if (textLocked) {
          <app-decision-lock-notice [rules]="decision!.status_rules!" [readOnly]="true"></app-decision-lock-notice>
        }
        @if (lockedTextUnsaved) {
          <div class="locked-text-unsaved" role="alert" data-testid="locked-text-unsaved">
            <mat-icon aria-hidden="true">warning</mat-icon>
            <div>
              <p>
                Your changes to the text were not saved and cannot be saved now:
                {{ decision?.status_rules?.text_locked_reason }}
                They are still shown below. Copy anything you want to keep, then put back the saved text.
              </p>
              <button mat-stroked-button type="button" data-testid="discard-text-changes-button"
                      (click)="discardTextChanges()">
                <mat-icon aria-hidden="true">undo</mat-icon>
                Put back the saved text
              </button>
            </div>
          </div>
        }

        <form [formGroup]="form" (ngSubmit)="onSubmit()" class="decision-form" novalidate>
          @if (showLockedText) {
            <!-- The text cannot be changed: shown as text, not in boxes -->
            <section class="locked-text" data-testid="locked-text" aria-label="The decision's text">
              <h2 class="locked-title">{{ decision!.title | decodeEntities }}</h2>
              @for (key of textKeys; track key) {
                <h3 class="locked-heading">{{ copy[key].label }}</h3>
                @if (decision![key] | decisionPlainText) {
                  <div class="locked-body decision-text" [innerHTML]="decision![key] | decisionText"></div>
                } @else {
                  <p class="locked-body empty">Nothing written yet.</p>
                }
              }
            </section>
          } @else {
            <section class="form-group" aria-label="The decision's text">
              <div class="form-row">
                <mat-form-field appearance="outline" class="title-field" [hideRequiredMarker]="true">
                  <mat-label>{{ copy.title.label }}</mat-label>
                  <!-- A one-line textarea that grows, so a long title is never cut; Enter does not add a line -->
                  <textarea matInput formControlName="title" [readonly]="textLocked" [placeholder]="copy.title.placeholder"
                            cdkTextareaAutosize cdkAutosizeMinRows="1" rows="1" class="title-textarea"
                            (keydown.enter)="$event.preventDefault()"
                            required aria-required="true" data-testid="title-input"></textarea>
                  @if (!textLocked) {
                    <mat-hint>{{ copy.title.hint }}</mat-hint>
                  }
                  @if (form.get('title')?.hasError('required')) {
                    <mat-error>Give the decision a {{ copy.title.label | lowercase }}.</mat-error>
                  }
                </mat-form-field>

                @if (isNew) {
                  <!-- A new decision starts as proposed or accepted; later changes go through Change status -->
                  <mat-form-field appearance="outline" class="status-field" [hideRequiredMarker]="true">
                    <mat-label>Status</mat-label>
                    <mat-select formControlName="status" data-testid="create-status-select">
                      <mat-option value="proposed" matTooltip="Under discussion, not yet agreed">
                        <mat-icon>schedule</mat-icon> Proposed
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

              @for (key of textKeys; track key) {
                <mat-form-field appearance="outline" class="full-width text-field">
                  <mat-label>{{ copy[key].label }}</mat-label>
                  <textarea matInput [formControlName]="key" [readonly]="textLocked"
                            cdkTextareaAutosize cdkAutosizeMinRows="4"
                            [attr.data-testid]="key + '-input'"
                            [placeholder]="copy[key].placeholder"></textarea>
                  @if (!textLocked) {
                    <mat-hint>{{ copy[key].hint }}</mat-hint>
                  }
                </mat-form-field>
              }

              @if (templateCaution) {
                <p class="template-caution" data-testid="template-caution">
                  <mat-icon aria-hidden="true">info</mat-icon>
                  <span>{{ templateCaution }}</span>
                </p>
              }
            </section>
          }

          <section class="form-group" aria-labelledby="details-heading">
            <h2 class="group-heading" id="details-heading">Details</h2>
            @if (decisionTypeOptions.length > 0) {
              <mat-form-field appearance="outline" class="full-width">
                <mat-label>Decision type (optional)</mat-label>
                <mat-select data-testid="decision-type-select"
                            [(ngModel)]="selectedDecisionType" [ngModelOptions]="{standalone: true}"
                            [disabled]="authService.isMasterAccount">
                  <mat-option [value]="null">None</mat-option>
                  @for (type of decisionTypeOptions; track type) {
                    <mat-option [value]="type">{{ type }}</mat-option>
                  }
                </mat-select>
                <mat-hint>The kind of decision this is, from your organisation's decision template</mat-hint>
              </mat-form-field>
            }

            @if (showSpacesField) {
              <mat-form-field appearance="outline" class="full-width" #spacesField>
                <mat-label>Spaces</mat-label>
                <mat-select #spacesSelect="matSelect"
                            [ngModel]="selectedSpaceIds" (ngModelChange)="onSpacesChange($event)"
                            [ngModelOptions]="{standalone: true}" multiple
                            [disabled]="authService.isMasterAccount" data-testid="spaces-select">
                  @for (space of spaces; track space.id) {
                    <mat-option [value]="space.id">
                      {{ space.name }}
                      @if (space.is_default) {
                        <span class="default-space-badge">(default)</span>
                      }
                    </mat-option>
                  }
                  <!--
                    Last: "New space…". Choosing it selects nothing; it opens the New space dialog
                    over the form, so nothing typed is lost. Someone who cannot create a space sees
                    it greyed with the reason; a disabled option can still be reached with the arrow keys.
                  -->
                  @if (spaces.length > 0) {
                    <mat-divider></mat-divider>
                  }
                  @if (authService.canCreateSpaces) {
                    <mat-option class="new-space-option" [value]="newSpaceOption" data-testid="spaces-select-new"
                                (onSelectionChange)="onNewSpaceOption($event)">
                      <mat-icon aria-hidden="true">add</mat-icon>New space…
                    </mat-option>
                  } @else {
                    <mat-option class="new-space-option new-space-unavailable" [value]="newSpaceOption" disabled
                                data-testid="spaces-select-new"
                                aria-labelledby="spaces-select-new-label" aria-describedby="spaces-select-new-why">
                      <mat-icon aria-hidden="true">add</mat-icon>
                      <span class="new-space-lines">
                        <span id="spaces-select-new-label">New space…</span>
                        <small id="spaces-select-new-why" data-testid="spaces-select-new-why">{{ newSpaceNotAllowed }}</small>
                      </span>
                    </mat-option>
                  }
                </mat-select>
                <mat-hint>One or more spaces this decision belongs to</mat-hint>
              </mat-form-field>
            }

            <fieldset class="owner-fieldset">
              <legend class="field-legend">Owner</legend>
              <p class="field-help">The person who made this decision. It may be someone other than the person recording it.</p>
              <div class="owner-fields">
                <mat-form-field appearance="outline" class="owner-select-field">
                  <mat-label>Member of the organisation</mat-label>
                  <mat-select [(ngModel)]="selectedOwnerId" [ngModelOptions]="{standalone: true}"
                              [disabled]="authService.isMasterAccount || ownerLocked" data-testid="owner-select">
                    <mat-option [value]="null">None</mat-option>
                    @for (member of tenantMembers; track member.id) {
                      <mat-option [value]="member.id">
                        {{ member.name }}
                      </mat-option>
                    }
                  </mat-select>
                </mat-form-field>
                <span class="or-divider">or</span>
                <mat-form-field appearance="outline" class="owner-email-field">
                  <mat-label>Email of someone outside it</mat-label>
                  <input matInput [(ngModel)]="ownerEmail" [ngModelOptions]="{standalone: true}"
                         placeholder="name@example.com" type="email" autocomplete="off"
                         [disabled]="authService.isMasterAccount || ownerLocked" data-testid="owner-email-input">
                </mat-form-field>
              </div>
              @if (ownerLocked) {
                <p class="field-help owner-locked" data-testid="owner-locked-reason">
                  <mat-icon aria-hidden="true">lock</mat-icon> {{ ownerLockedReason }}
                </p>
              }
            </fieldset>
          </section>

          <section class="form-group" aria-labelledby="links-heading">
            <h2 class="group-heading" id="links-heading">Linked decisions</h2>
            <p class="field-help">Use <strong>Supersedes</strong> to replace an older decision: it becomes superseded.</p>
            @if (getRelationshipTypeOptions().length === 0) {
              <p class="field-help">No kinds of link are switched on for this organisation yet.</p>
            } @else {
              <div class="relationship-editor-list">
                @for (relationship of editableRelationships; track $index; let i = $index) {
                  <div class="relationship-editor-row" data-testid="relationship-row">
                    <mat-form-field appearance="outline">
                      <mat-label>Link</mat-label>
                      <mat-select [(ngModel)]="relationship.relationship_type" [ngModelOptions]="{standalone: true}">
                        @for (relationshipType of getRelationshipTypeOptions(); track relationshipType.key) {
                          <mat-option [value]="relationshipType.key">{{ relationshipType.label }}</mat-option>
                        }
                      </mat-select>
                    </mat-form-field>

                    <mat-form-field appearance="outline">
                      <mat-label>Decision</mat-label>
                      <mat-select [(ngModel)]="relationship.target_decision_id" [ngModelOptions]="{standalone: true}">
                        @for (reference of getRelationshipDecisionOptions(); track reference.id) {
                          <mat-option [value]="reference.id">
                            {{ reference.display_id || ('ADR-' + reference.id) }} {{ reference.title | decodeEntities }}
                          </mat-option>
                        }
                      </mat-select>
                    </mat-form-field>

                    <mat-form-field appearance="outline">
                      <mat-label>Notes (optional)</mat-label>
                      <input matInput [(ngModel)]="relationship.notes" [ngModelOptions]="{standalone: true}">
                    </mat-form-field>

                    <button mat-icon-button type="button" class="remove-link" (click)="removeRelationship(i)"
                            [attr.aria-label]="'Remove link ' + (i + 1)" matTooltip="Remove this link">
                      <mat-icon>delete</mat-icon>
                    </button>
                  </div>
                }
              </div>

              <button mat-stroked-button type="button" class="add-link" (click)="addRelationship()"
                      [disabled]="authService.isMasterAccount">
                <mat-icon aria-hidden="true">add_link</mat-icon>
                Add a link
              </button>
            }
          </section>

          @if (!isNew) {
            <section class="form-group">
              <mat-form-field appearance="outline" class="full-width">
                <mat-label>Reason for the change (optional)</mat-label>
                <input matInput formControlName="change_reason" data-testid="change-reason-input"
                       placeholder="Shown in the decision's history">
              </mat-form-field>
            </section>
          }

          @if (!authService.isMasterAccount) {
            <div class="form-actions" data-testid="form-actions">
              <button mat-flat-button color="primary" type="submit" class="form-action" data-testid="save-decision-button"
                      [disabled]="isSaving">
                @if (isSaving) {
                  <mat-spinner diameter="18" class="button-spinner"></mat-spinner>
                  <span>{{ isNew ? 'Creating…' : 'Saving…' }}</span>
                } @else {
                  <span>{{ isNew ? 'Create decision' : 'Save changes' }}</span>
                }
              </button>
              <button mat-stroked-button type="button" class="form-action" data-testid="cancel-edit-button" (click)="cancel()">
                Cancel
              </button>
            </div>
          } @else {
            <p class="read-only-notice" data-testid="read-only-notice">A super admin account can read decisions but not change them.</p>
          }
        </form>
      }
    </div>
  `,
  styles: [`
    :host {
      --page-ink: #1a1a1a;
      --page-ink-secondary: #5f6368;
      --page-rule: #e3e6ea;
      --page-focus: #3f51b5;
      --page-action-height: 40px;
      display: block;
    }

    @media (pointer: coarse) {
      :host { --page-action-height: 44px; }
    }

    .decision-form-page {
      max-width: 800px;
      margin: 0 auto;
      padding: 16px 32px 0;
      color: var(--page-ink);
    }

    .back-link {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      min-height: 44px;
      padding: 0 8px 0 2px;
      margin-left: -2px;
      border-radius: 6px;
      color: var(--page-ink-secondary);
      font-size: 14px;
      font-weight: 500;
      text-decoration: none;
    }

    .back-link:hover { color: var(--page-ink); }
    .back-link mat-icon { font-size: 20px; width: 20px; height: 20px; }

    a:focus-visible, button:focus-visible {
      outline: 2px solid var(--page-focus);
      outline-offset: 2px;
    }

    .loading {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 48px 0;
      color: var(--page-ink-secondary);
    }

    .form-header { padding: 8px 0 20px; }

    .kicker {
      display: flex;
      align-items: center;
      gap: 10px;
      margin: 8px 0 0;
      font-size: 13px;
      color: var(--page-ink-secondary);
    }

    .decision-id { font-weight: 600; letter-spacing: 0.02em; font-variant-numeric: tabular-nums; }

    .status-chip {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      height: 24px;
      padding: 0 9px 0 6px;
      box-sizing: border-box;
      border-radius: 12px;
      font-size: 12px;
      font-weight: 500;
    }

    .status-chip .status-icon { font-size: 16px; width: 16px; height: 16px; }
    .status-proposed { background: #fff3e0; color: #c43e00; }
    .status-accepted { background: #e8f5e9; color: #2e7d32; }
    .status-archived { background: #eceff1; color: #546e7a; }
    .status-superseded { background: #e3f2fd; color: #1565c0; }

    .form-title {
      margin: 8px 0 0;
      font-size: 28px;
      line-height: 1.2;
      font-weight: 500;
      letter-spacing: -0.01em;
      outline: none;
    }

    .form-intro {
      margin: 6px 0 0;
      font-size: 14px;
      color: var(--page-ink-secondary);
    }

    .decision-form { display: block; }

    .form-group {
      padding: 20px 0 4px;
      border-top: 1px solid var(--page-rule);
    }

    .form-group:first-child { border-top: none; padding-top: 4px; }

    .group-heading {
      margin: 0 0 14px;
      font-size: 17px;
      font-weight: 600;
      line-height: 1.3;
    }

    .form-row {
      display: flex;
      gap: 16px;
      align-items: flex-start;
    }

    .title-field { flex: 1; min-width: 0; }
    .status-field { width: 180px; flex-shrink: 0; }
    .full-width { width: 100%; }

    mat-form-field { margin-bottom: 12px; }

    /* Auto-growing boxes: they grow with the text, so nothing is cut and no handle is needed */
    .title-textarea { resize: none; overflow: hidden; line-height: 1.4; }

    .text-field textarea {
      resize: none;
      line-height: 1.55;
      overflow: hidden;
    }

    .field-legend {
      padding: 0;
      margin: 0 0 2px;
      font-size: 15px;
      font-weight: 600;
    }

    .owner-fieldset {
      border: none;
      margin: 4px 0 0;
      padding: 0;
      min-width: 0;
    }

    .field-help {
      margin: 0 0 12px;
      font-size: 13px;
      line-height: 1.45;
      color: var(--page-ink-secondary);
    }

    .owner-fields {
      display: flex;
      align-items: flex-start;
      gap: 12px;
      flex-wrap: wrap;
    }

    .owner-select-field, .owner-email-field { flex: 1 1 240px; min-width: 0; }

    .or-divider {
      align-self: center;
      margin-bottom: 12px;
      color: var(--page-ink-secondary);
      font-size: 13px;
    }

    .owner-locked { display: flex; align-items: center; gap: 6px; }
    .owner-locked mat-icon { font-size: 16px; width: 16px; height: 16px; }

    .default-space-badge { font-size: 12px; color: var(--page-ink-secondary); margin-left: 4px; }

    /* "New space…" at the end of the Spaces select: an action, so a plus and no checkbox */
    .new-space-option ::ng-deep .mat-pseudo-checkbox { display: none; }
    .new-space-option mat-icon { color: #283593; }
    .new-space-unavailable { padding-top: 8px; padding-bottom: 8px; cursor: not-allowed; }
    .new-space-unavailable mat-icon { color: rgba(0, 0, 0, 0.38); }
    .new-space-lines { display: flex; flex-direction: column; line-height: 1.3; }
    .new-space-lines small { font-size: 12px; color: rgba(0, 0, 0, 0.6); }
    /* Material fades a disabled option's text to 38%; the reason must stay readable */
    .new-space-unavailable ::ng-deep .mdc-list-item__primary-text { opacity: 1 !important; color: rgba(0, 0, 0, 0.38); }

    .relationship-editor-list { display: flex; flex-direction: column; gap: 4px; }

    .relationship-editor-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 2fr) minmax(0, 1.4fr) 44px;
      gap: 0 10px;
      align-items: start;
    }

    .remove-link { width: 44px; height: 44px; margin-top: 6px; color: #b3261e; }
    .add-link { height: var(--page-action-height); margin-bottom: 16px; }

    @media (max-width: 760px) {
      .relationship-editor-row {
        grid-template-columns: minmax(0, 1fr) 44px;
        padding: 12px 0 0;
        border-top: 1px dashed var(--page-rule);
      }
      .relationship-editor-row > mat-form-field { grid-column: 1; }
      .remove-link { grid-column: 2; grid-row: 1; }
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

    .template-caution mat-icon { font-size: 18px; width: 18px; height: 18px; flex: 0 0 auto; margin-top: 1px; }

    .supersede-notice {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 0 0 16px;
      padding: 10px 12px;
      border-radius: 8px;
      background: #eef5fd;
      color: #0d3c78;
      font-size: 14px;
      line-height: 1.45;
    }

    .supersede-notice mat-icon { flex: 0 0 auto; font-size: 20px; width: 20px; height: 20px; }

    app-decision-lock-notice { display: block; }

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

    .locked-text-unsaved p { margin: 0 0 8px; font-size: 14px; line-height: 1.5; }

    .locked-text {
      padding: 4px 0 16px;
      color: var(--page-ink);
    }

    .locked-title { margin: 0 0 12px; font-size: 20px; font-weight: 500; line-height: 1.3; overflow-wrap: anywhere; }
    .locked-heading { margin: 16px 0 4px; font-size: 15px; font-weight: 600; }
    .locked-body {
      margin: 0;
      max-width: 68ch;
      font-size: 15px;
      line-height: 1.6;
      overflow-wrap: anywhere;
      color: #3c4043;
    }
    .locked-body.empty { white-space: normal; font-style: italic; }

    /* Save and Cancel stay in reach at the bottom of the window while the form is long */
    .form-actions {
      position: sticky;
      bottom: 0;
      z-index: 2;
      display: flex;
      gap: 12px;
      margin: 8px -32px 0;
      padding: 14px 32px;
      background: #f5f5f5;
      border-top: 1px solid var(--page-rule);
    }

    .form-action { height: var(--page-action-height); min-width: 120px; }

    /* A field scrolled to on focus (or with the on-screen keyboard open) stops above the
       sticky Save and Cancel bar instead of behind it */
    .decision-form input, .decision-form textarea, .decision-form mat-select, .decision-form button {
      scroll-margin-bottom: 112px;
      scroll-margin-top: 16px;
    }
    .button-spinner { display: inline-block; margin-right: 8px; vertical-align: middle; }

    .read-only-notice {
      margin: 16px 0 32px;
      font-size: 14px;
      color: var(--page-ink-secondary);
    }

    @media (max-width: 600px) {
      .decision-form-page { padding: 8px 16px 0; }
      .form-title { font-size: 24px; }
      .form-row { flex-direction: column; gap: 0; }
      .title-field, .status-field { width: 100%; }
      .form-actions { margin: 8px -16px 0; padding: 12px 16px; }
      .form-action { flex: 1 1 0; min-width: 0; }
      /* The owner: the member list, "or", then the email field, one under the other */
      .owner-fields { flex-direction: column; align-items: stretch; gap: 0; }
      .owner-select-field, .owner-email-field { flex: none; width: 100%; }
      .or-divider { align-self: flex-start; margin: 0 0 12px; }
    }
  `]
})
export class DecisionDetailComponent implements OnInit, AfterViewChecked, HasUnsavedChanges {
  readonly textKeys = ['context', 'decision', 'consequences'] as const;
  readonly statusLabel = statusLabel;
  readonly statusIcon = statusIcon;
  @ViewChild('heading') private heading?: ElementRef<HTMLElement>;
  private focusPending = false;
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
  /** The value of "New space…" in the Spaces select; it is never kept in the selection. */
  readonly newSpaceOption = NEW_SPACE_OPTION;
  readonly newSpaceNotAllowed = NEW_SPACE_NOT_ALLOWED;
  private spacesLoaded = false;
  @ViewChild('spacesSelect') spacesSelect?: MatSelect;
  /** True while a Shift+arrow key press is being handled by the Spaces select. */
  private shiftArrowKeydown = false;
  private spacesFieldElement: HTMLElement | null = null;
  private readonly spacesKeydownListener = (event: KeyboardEvent) => this.onSpacesKeydown(event);
  /** The Spaces field comes and goes with the spaces; its key listener follows it. */
  @ViewChild('spacesField', { read: ElementRef }) set spacesField(field: ElementRef<HTMLElement> | undefined) {
    const element = field?.nativeElement ?? null;
    if (element === this.spacesFieldElement) return;
    this.spacesFieldElement?.removeEventListener('keydown', this.spacesKeydownListener, true);
    this.spacesFieldElement = element;
    element?.addEventListener('keydown', this.spacesKeydownListener, true);
  }

  // Decision owner
  tenantMembers: TenantMember[] = [];
  selectedOwnerId: number | null = null;
  ownerEmail: string = '';

  // Decision relationships
  relationshipCatalog: DecisionRelationshipCatalog | null = null;
  decisionReferences: DecisionReference[] = [];
  /** The form was opened with Edit on the decision page, so going back one step returns there. */
  readonly openedFromPage: boolean;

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
    private templateService: DecisionTemplateService,
    private host: ElementRef<HTMLElement>,
    private location: Location,
    private pageMessages: DecisionPageMessageService
  ) {
    // Set by the decision page's Edit button; absent on a deep link, a reload or a new tab
    const state = this.router.getCurrentNavigation()?.extras?.state as { fromView?: boolean } | undefined;
    this.openedFromPage = state?.fromView === true;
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
      this.focusPending = true;
    } else {
      this.loadDecision(+id);
    }
  }

  /** Once the form is on screen, focus moves to its heading (a screen reader announces where it is). */
  ngAfterViewChecked(): void {
    if (this.focusPending && this.heading) {
      this.focusPending = false;
      this.heading.nativeElement.focus({ preventScroll: true });
    }
  }

  get displayId(): string {
    return this.decision ? (this.decision.display_id || `ADR-${this.decision.id}`) : '';
  }

  /** Where Back and Cancel go: the decision page when editing, the list when creating. */
  get backLink(): string[] {
    return this.isNew || !this.decision
      ? ['/', this.tenant]
      : ['/', this.tenant, 'decision', String(this.decision.id)];
  }

  /** The text is locked and nothing typed is waiting: it is shown as text, not in boxes. */
  get showLockedText(): boolean {
    return this.textLocked && !this.lockedTextUnsaved;
  }

  /** Cancel: back without saving (the unsaved-changes guard asks first when input would be lost). */
  cancel(): void {
    if (this.isNew || !this.decision) {
      // The form is replaced in the history, so Back does not reopen it
      this.router.navigate(this.backLink, { replaceUrl: true });
      return;
    }
    if (!this.openedFromPage) {
      this.router.navigate(this.backLink, { replaceUrl: true });
      return;
    }
    // Back one step to the page the form was opened from. The question about unsaved
    // changes is asked here, before going back, so the guard does not interrupt a back step.
    const id = this.decision.id;
    const answer = this.confirmDiscardChanges();
    const leave = (discard: boolean) => {
      if (discard) {
        this.savedState = null;
        this.leaveToDecisionPage(id);
      }
    };
    if (isObservable(answer)) {
      answer.subscribe(leave);
    } else {
      leave(answer);
    }
  }

  /**
   * Back to the decision page without leaving the form in the history: one step back when
   * the form was opened from that page (the history stays list → page), otherwise the page
   * takes the form's place (a deep link, a reload or a new tab).
   */
  private leaveToDecisionPage(id: number): void {
    if (this.openedFromPage) {
      this.location.back();
    } else {
      this.router.navigate(['/', this.tenant, 'decision', id], { replaceUrl: true });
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
        const firstLoad = !this.spacesLoaded;
        this.spaces = spaces;
        this.spacesLoaded = true;
        // For new decisions, pre-select the default space (once: a reload keeps what the person chose)
        if (firstLoad && this.isNew && this.selectedSpaceIds.length === 0) {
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
      this.form.get(name)?.setValue(storedTextForEditing((this.decision as any)[name]), { emitEvent: false });
    }
  }

  /** The text is locked and the form holds text that differs from the stored text. */
  get lockedTextUnsaved(): boolean {
    if (!this.textLocked || !this.decision || this.authService.isMasterAccount) {
      return false;
    }
    return TEXT_FIELDS.some((name) => (this.form.get(name)?.value ?? '') !== storedTextForEditing((this.decision as any)[name]));
  }

  /** "Put back the saved text": the person chose to drop text that cannot be saved. */
  discardTextChanges(): void {
    this.applyTextLock(true);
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
        return 'Each link needs both a kind of link and a decision.';
      }

      const key = `${relationship.relationship_type}:${relationship.target_decision_id}`;
      if (seen.has(key)) {
        return 'The same link is listed twice. Remove one of them.';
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
        this.focusPending = true;
      },
      error: () => {
        this.snackBar.open('This decision cannot be opened. It may have been deleted.', 'Close', { duration: 5000 });
        this.router.navigate(['/', this.tenant]);
      }
    });
  }

  /** Focus the first field in the form that fails its validation (after the errors render). */
  private focusFirstInvalidField(): void {
    setTimeout(() => {
      const field = this.host.nativeElement.querySelector(
        'form.decision-form .ng-invalid[formcontrolname]') as HTMLElement | null;
      field?.focus();
    });
  }

  /** Everything the form holds, as the stored decision has it; nothing left unsaved. */
  private resetFormToDecision(decision: Decision): void {
    // The form holds the text as people typed it, formatting tags included: the server stores
    // "R&D" as "R&amp;D" and escapes it again when it is saved. storedTextForEditing undoes only
    // the escapes that saving puts back, so unchanged text is stored unchanged
    this.form.patchValue({
      title: storedTextForEditing(decision.title),
      status: decision.status,
      context: storedTextForEditing(decision.context),
      decision: storedTextForEditing(decision.decision),
      consequences: storedTextForEditing(decision.consequences),
      change_reason: ''
    }, { emitEvent: false });
    this.selectedSpaceIds = decision.spaces?.map(s => s.id) || [];
    this.selectedOwnerId = decision.owner_id || null;
    this.ownerEmail = decision.owner_email || '';
    this.selectedDecisionType = decision.decision_type || null;
    this.editableRelationships = (decision.outgoing_relationships || []).map((relationship) => ({
      target_decision_id: relationship.counterpart?.id ?? null,
      relationship_type: relationship.relationship_type,
      // Notes are stored as typed (the server does not escape them): the form holds them unchanged
      notes: relationship.notes ?? ''
    }));
    this.applyTextLock(true);
    this.markSaved();
  }

  onSubmit(): void {
    if (this.authService.isMasterAccount) return;
    if (this.form.invalid) {
      // Show the messages and take the person to the first field that needs them
      this.form.markAllAsTouched();
      this.focusFirstInvalidField();
      return;
    }

    const relationshipValidationError = this.validateEditableRelationships();
    if (relationshipValidationError) {
      this.snackBar.open(relationshipValidationError, 'Close', { duration: 4000 });
      return;
    }

    if (this.isNew) {
      this.isSaving = true;
      this.create(false);
    } else {
      this.saveEdits().subscribe((saved) => {
        if (saved) {
          // Saved: back to the decision page, which reads what was stored and says so
          this.pageMessages.set(saved.id, 'Changes saved');
          this.leaveToDecisionPage(saved.id);
        }
      });
    }
  }

  /**
   * Save the edits to an existing decision. Emits the saved decision, or null when nothing
   * was saved (the refusal is shown, and everything typed stays on the form).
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
          return decision as Decision | null;
        }),
        catchError((err) => {
          this.isSaving = false;
          const refusal = (err?.error || {}) as DecisionRefusal;
          this.snackBar.open(refusal.error || 'The changes could not be saved. Try again.', 'Close', { duration: 6000 });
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
        this.snackBar.open('Decision created', 'Close', { duration: 3000 });
        // Saved: leaving this page must not ask about unsaved changes
        this.savedState = null;
        this.router.navigate(['/', this.tenant, 'decision', decision.id], { replaceUrl: true });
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
              this.router.navigate(['/', this.tenant, 'decision', duplicate.existingId], { replaceUrl: true });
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
        this.snackBar.open(refusal.error || 'The decision could not be created. Try again.', 'Close', { duration: 6000 });
      }
    });
  }

  /**
   * The Spaces field: shown while there are spaces, and for anyone in an
   * organisation also when there are none yet, so "New space…" can be reached.
   * The master account has no organisation and no spaces.
   */
  get showSpacesField(): boolean {
    return this.spaces.length > 0 || (this.spacesLoaded && !this.authService.isMasterAccount);
  }

  /**
   * A change in the Spaces select. "New space…" is never kept in the
   * selection: a new array without it, so the select is told again and
   * unticks it.
   */
  onSpacesChange(value: number[]): void {
    const chosen = Array.isArray(value) ? value : [];
    this.selectedSpaceIds = chosen.filter(id => id !== NEW_SPACE_OPTION);
  }

  /**
   * The person chose "New space…" with a click, Enter or Space: the list
   * closes and the New space dialog opens over the form. Shift with an arrow
   * key ticks each option it lands on; landing on "New space…" that way does
   * nothing (onSpacesKeydown marks it). Ctrl+A never reaches it.
   */
  onNewSpaceOption(event: MatOptionSelectionChange): void {
    if (!event.isUserInput || !event.source.selected || this.shiftArrowKeydown) return;
    this.spacesSelect?.close();
    this.openNewSpace();
  }

  /**
   * Keys on the open Spaces list, seen before the select handles them (a
   * capture listener on the field, set up by the spacesField setter):
   * - Ctrl+A ticks every space, or unticks them all when all are ticked.
   *   Material's own Ctrl+A would count "New space…" as an option left
   *   unticked, and so could never untick everything.
   * - Shift with an arrow key is marked for the length of the key press, so
   *   that the selection it makes on "New space…" does not open the dialog.
   */
  onSpacesKeydown(event: KeyboardEvent): void {
    if (!this.spacesSelect?.panelOpen) return;
    const isArrow = event.key === 'ArrowDown' || event.key === 'ArrowUp';
    if (event.shiftKey && isArrow) {
      this.shiftArrowKeydown = true;
      // Not a microtask: the browser runs those between this listener and the select's own
      setTimeout(() => { this.shiftArrowKeydown = false; });
      return;
    }
    if (event.ctrlKey && (event.key === 'a' || event.key === 'A') && !event.altKey && !event.metaKey) {
      event.preventDefault();
      event.stopPropagation();
      const allIds = this.spaces.map(space => space.id);
      const allTicked = allIds.every(id => this.selectedSpaceIds.includes(id));
      this.selectedSpaceIds = allTicked ? [] : allIds;
    }
  }

  /** Create a space from the form and add it to this decision's spaces; focus goes back to the field. */
  openNewSpace(): void {
    if (!this.authService.canCreateSpaces) return;
    openNewSpaceDialog(this.dialog, () => this.spacesSelect?.focus()).subscribe(space => {
      if (!space) return;
      // The space the server returned is used at once; the reload only refreshes the rest
      this.spaces = withNewSpace(this.spaces, space);
      if (!this.selectedSpaceIds.includes(space.id)) {
        this.selectedSpaceIds = [...this.selectedSpaceIds, space.id];
      }
      this.loadSpaces();
      this.snackBar.open('Space created', 'Close', { duration: 3000 });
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
        title: 'Leave without saving?',
        message: 'What you typed on this form has not been saved. If you leave now, it is lost.',
        confirmText: 'Discard changes',
        cancelText: 'Keep editing',
        isDanger: true
      }
    }).afterClosed().pipe(map(result => !!result));
  }
}
