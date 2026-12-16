import { AfterViewChecked, Component, ElementRef, OnDestroy, OnInit, ViewChild } from '@angular/core';
import { CommonModule } from '@angular/common';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatMenuModule } from '@angular/material/menu';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { EMPTY, Observable, Subscription } from 'rxjs';
import { catchError, map, switchMap, tap } from 'rxjs/operators';
import { DecisionService } from '../../services/decision.service';
import { AuthService } from '../../services/auth.service';
import { DecisionTemplateService, formCopyFor } from '../../services/decision-template.service';
import { Decision, DecisionComment, DecisionRelationship, DecisionStatus, StatusRules } from '../../models/decision.model';
import { DECISION_FORM_COPY, DecisionFormCopy } from '../shared/decision-form-copy';
import { DecisionHistoryListComponent } from '../shared/decision-history-list.component';
import { DecisionCommentsComponent } from './decision-comments.component';
import { DecisionLockNoticeComponent } from '../shared/decision-lock-notice.component';
import { ConfirmDialogComponent } from '../shared/confirm-dialog.component';
import { buildDecisionDeleteMessage } from '../shared/decision-delete-message';
import { openStatusDialog } from '../shared/status-change-dialog.component';
import { DecodeEntitiesPipe } from '../shared/decode-entities';
import { decisionTextHtml, decisionTextPlain } from '../shared/decision-text';
import { DecisionPageMessageService } from '../../services/decision-page-message.service';
import { statusIcon, statusLabel, undoSupersedeWhoText } from '../shared/decision-status';

/** One of the three text sections, under the organisation's own heading. */
interface DocumentSection {
  key: 'context' | 'decision' | 'consequences';
  heading: string;
  /** The text with its stored formatting, built by decisionTextHtml; '' when nothing is written. */
  html: string;
}

const INFRA_ICONS: Record<string, string> = {
  application: 'apps', network: 'lan', database: 'storage', server: 'dns', service: 'miscellaneous_services',
  api: 'api', storage: 'inventory_2', cloud: 'cloud', container: 'view_in_ar', other: 'category'
};

/**
 * The decision page: a decision as a document to read. The id and type, the title, the
 * status, who owns it and who recorded it, then the three text sections under the
 * organisation's template headings. Editing is a deliberate second step (Edit goes to the
 * edit form); the status changes in its own dialog, offered as the server's rules allow.
 * Linked decisions, spaces, infrastructure and the history trail are secondary material.
 * Comments follow the text, in the main column.
 */
@Component({
  selector: 'app-decision-view',
  standalone: true,
  imports: [
    CommonModule,
    RouterModule,
    MatButtonModule,
    MatIconModule,
    MatMenuModule,
    MatSnackBarModule,
    MatDialogModule,
    DecisionHistoryListComponent,
    DecisionCommentsComponent,
    DecisionLockNoticeComponent,
    DecodeEntitiesPipe
  ],
  template: `
    <div class="decision-page">
      <a class="back-link" [routerLink]="['/', tenant]" data-testid="back-to-decisions">
        <mat-icon aria-hidden="true">arrow_back</mat-icon>
        <span>Decisions</span>
      </a>

      @if (isLoading) {
        <div class="loading" role="status" aria-live="polite" data-testid="decision-loading">
          <span class="visually-hidden">Opening the decision</span>
          <div class="skeleton skeleton-kicker"></div>
          <div class="skeleton skeleton-title"></div>
          <div class="skeleton skeleton-line"></div>
          <div class="skeleton skeleton-block"></div>
        </div>
      } @else if (loadFailed) {
        <div class="not-found" role="alert" data-testid="decision-not-found">
          <h1 tabindex="-1" #heading>This decision cannot be opened</h1>
          <p>It may have been deleted, or it belongs to another organisation.</p>
          <a mat-stroked-button [routerLink]="['/', tenant]">Go to the decisions</a>
        </div>
      } @else if (decision) {
        <article class="decision" data-testid="decision-read-view" [attr.data-status]="decision.status">
          <header class="decision-header">
            <p class="kicker">
              <span class="decision-id" data-testid="decision-id">{{ displayId(decision) }}</span>
              @if (decision.decision_type) {
                <span class="decision-type" data-testid="decision-type-value">{{ decision.decision_type }}</span>
              }
            </p>
            <h1 class="decision-title" tabindex="-1" #heading data-testid="decision-title">{{ decision.title | decodeEntities }}</h1>

            <div class="facts" data-testid="decision-facts">
              <span class="status-chip" [ngClass]="'status-' + decision.status" data-testid="decision-status">
                <mat-icon class="status-icon" aria-hidden="true">{{ statusIcon(decision.status) }}</mat-icon>
                <span><span class="visually-hidden">Status: </span>{{ statusLabel(decision.status) }}</span>
              </span>
              <dl class="fact-list">
                <div class="fact">
                  <dt>Owner</dt>
                  <dd data-testid="decision-owner">
                    @if (ownerName) { {{ ownerName }} } @else { <span class="quiet">Not named</span> }
                  </dd>
                </div>
                <div class="fact">
                  <dt>Recorded</dt>
                  <dd data-testid="decision-recorded">
                    @if (decision.created_by) { {{ decision.created_by.name || decision.created_by.email }}, }
                    <time [attr.datetime]="decision.created_at" [attr.title]="decision.created_at | date:'d MMMM y, HH:mm'">{{ decision.created_at | date:'d MMMM y' }}</time>
                  </dd>
                </div>
                @if (showUpdated) {
                  <div class="fact">
                    <dt>Last changed</dt>
                    <dd data-testid="decision-updated">
                      <time [attr.datetime]="decision.updated_at" [attr.title]="decision.updated_at | date:'d MMMM y, HH:mm'">{{ decision.updated_at | date:'d MMMM y' }}</time>
                      @if (decision.updated_by) { by {{ decision.updated_by.name || decision.updated_by.email }} }
                    </dd>
                  </div>
                }
              </dl>
            </div>

            @if (!authService.isMasterAccount) {
              <div class="actions" role="group" aria-label="Decision actions">
                <a mat-flat-button color="primary" class="action" [routerLink]="['/', tenant, 'decision', decision.id, 'edit']"
                   [state]="{ fromView: true }" data-testid="edit-decision-button">
                  <mat-icon aria-hidden="true">edit</mat-icon>
                  Edit
                </a>
                @if (rules?.can_change_status) {
                  <button mat-stroked-button type="button" class="action" data-testid="change-status-button" (click)="changeStatus()">
                    <mat-icon aria-hidden="true">published_with_changes</mat-icon>
                    Change status
                  </button>
                }
                @if (canSupersede || canDelete) {
                  <button mat-icon-button type="button" class="more-button" [matMenuTriggerFor]="moreMenu"
                          aria-label="More actions" data-testid="more-actions-button">
                    <mat-icon>more_vert</mat-icon>
                  </button>
                  <mat-menu #moreMenu="matMenu" xPosition="before">
                    @if (canSupersede) {
                      <button mat-menu-item type="button" data-testid="supersede-menu-item" (click)="startSupersede()">
                        <mat-icon aria-hidden="true">note_add</mat-icon>
                        <span>Replace with a new decision</span>
                      </button>
                    }
                    @if (canDelete) {
                      <button mat-menu-item type="button" class="danger-item" data-testid="delete-decision-button" (click)="confirmDelete()">
                        <mat-icon aria-hidden="true">delete</mat-icon>
                        <span>Delete…</span>
                      </button>
                    }
                  </mat-menu>
                }
              </div>
              @if (statusReason) {
                <p class="action-reason" data-testid="change-status-reason">{{ statusReason }}</p>
              }
            } @else {
              <p class="action-reason" data-testid="read-only-notice">A super admin account can read decisions but not change them.</p>
            }
          </header>

          @if (rules && rules.superseded_by.length > 0) {
            <section class="lifecycle-notice superseded" data-testid="superseded-line" aria-labelledby="superseded-heading">
              <mat-icon class="notice-icon" aria-hidden="true">swap_horiz</mat-icon>
              <div class="notice-body">
                <h2 class="notice-title" id="superseded-heading">
                  This decision has been replaced
                </h2>
                <ul class="notice-links">
                  @for (ref of rules.superseded_by; track ref.id) {
                    <li>
                      Replaced by
                      <a [routerLink]="['/', tenant, 'decision', ref.id]" data-testid="superseded-by-link">{{ ref.display_id }}</a>
                      <span class="linked-title">{{ ref.title | decodeEntities }}</span>
                    </li>
                  }
                </ul>
                @if (!authService.isMasterAccount) {
                  @if (rules.can_undo_supersede) {
                    <button mat-stroked-button type="button" class="action undo-button" data-testid="undo-supersede-button"
                            (click)="undoSupersede()">
                      <mat-icon aria-hidden="true">undo</mat-icon>
                      Undo the replacement
                    </button>
                  } @else {
                    <p class="notice-detail" data-testid="undo-supersede-who">{{ undoWhoText }}</p>
                  }
                }
              </div>
            </section>
          }

          @if (rules?.superseded_without_link) {
            <p class="lifecycle-notice quiet-notice" data-testid="superseded-without-link">
              <mat-icon class="notice-icon" aria-hidden="true">info</mat-icon>
              <span>Marked as superseded, but no decision is linked as its replacement.</span>
            </p>
          }

          @if (supersedes.length > 0) {
            <p class="supersedes-line" data-testid="supersedes-line">
              <mat-icon class="notice-icon" aria-hidden="true">swap_horiz</mat-icon>
              <span>
                @for (relationship of supersedes; track relationship.id; let last = $last) {
                  Replaces
                  <a [routerLink]="['/', tenant, 'decision', relationship.counterpart!.id]" data-testid="supersedes-link">{{ refId(relationship) }}</a>
                  <span class="linked-title">{{ relationship.counterpart!.title | decodeEntities }}</span>@if (!last) {; }
                }
              </span>
            </p>
          }

          @if (rules?.text_locked) {
            <app-decision-lock-notice [rules]="rules!" [readOnly]="authService.isMasterAccount"
                                      (reopen)="reopen()" (supersede)="startSupersede()"></app-decision-lock-notice>
          }

          <div class="layout">
            <div class="document" data-testid="decision-document">
              @for (section of sections; track section.key) {
                <section class="document-section" [attr.data-testid]="'section-' + section.key">
                  <h2 class="section-heading">{{ section.heading }}</h2>
                  @if (section.html) {
                    <div class="section-text decision-text" [innerHTML]="section.html"></div>
                  } @else {
                    <p class="section-text empty">Nothing written yet.</p>
                  }
                </section>
              }

              <app-decision-comments [decisionId]="decision.id" [comments]="decision.comments"
                                     [readOnly]="authService.isMasterAccount" [ownUserId]="currentUserId"
                                     (commentsChange)="onCommentsChange($event)"></app-decision-comments>
            </div>

            <aside class="secondary" aria-label="More about this decision">
              <section class="aside-group" data-testid="linked-decisions">
                <h2 class="aside-heading">Linked decisions</h2>
                @if (relationships.length > 0) {
                  <ul class="link-list">
                    @for (relationship of relationships; track relationship.id) {
                      <li class="link-item" data-testid="relationship-item">
                        <span class="link-label">{{ relationship.label }}</span>
                        @if (relationship.counterpart) {
                          <a class="link-target" [routerLink]="['/', tenant, 'decision', relationship.counterpart.id]">
                            <span class="link-id">{{ refId(relationship) }}</span>
                            <span>{{ relationship.counterpart.title | decodeEntities }}</span>
                          </a>
                        }
                        @if (relationship.notes) {
                          <span class="link-notes">{{ relationship.notes }}</span>
                        }
                      </li>
                    }
                  </ul>
                } @else {
                  <p class="aside-empty">None</p>
                }
              </section>

              @if (decision.spaces && decision.spaces.length > 0) {
                <section class="aside-group" data-testid="decision-spaces">
                  <h2 class="aside-heading">Spaces</h2>
                  <ul class="tag-list">
                    @for (space of decision.spaces; track space.id) {
                      <li class="tag">{{ space.name }}</li>
                    }
                  </ul>
                </section>
              }

              @if (decision.infrastructure && decision.infrastructure.length > 0) {
                <section class="aside-group" data-testid="decision-infrastructure">
                  <h2 class="aside-heading">Infrastructure</h2>
                  <ul class="tag-list">
                    @for (infra of decision.infrastructure; track infra.id) {
                      <li class="tag">
                        <mat-icon class="tag-icon" aria-hidden="true">{{ infraIcon(infra.type) }}</mat-icon>
                        {{ infra.name }}
                      </li>
                    }
                  </ul>
                </section>
              }

              @if (decision.history && decision.history.length > 0) {
                <section class="aside-group" data-testid="decision-history">
                  <h2 class="aside-heading">
                    History
                    <span class="count">{{ decision.history.length }}<span class="visually-hidden"> {{ decision.history.length === 1 ? 'entry' : 'entries' }}</span></span>
                  </h2>
                  <app-decision-history-list [history]="decision.history" [copy]="copy"
                                             [tenant]="tenant"></app-decision-history-list>
                </section>
              }
            </aside>
          </div>
        </article>
      }
    </div>
  `,
  styles: [`
    /*
     * The decision page. The list's visual language (quiet id and type kicker,
     * one status chip with word and icon, secondary text in #5f6368) carried
     * into a page made for reading: a heading at the list title's size, the three
     * sections set as text at a comfortable measure, the rest in a quieter column.
     */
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

    .decision-page {
      max-width: 1200px;
      margin: 0 auto;
      padding: 16px 32px 48px;
      color: var(--page-ink);
    }

    .visually-hidden {
      position: absolute;
      width: 1px;
      height: 1px;
      padding: 0;
      margin: -1px;
      overflow: hidden;
      clip: rect(0, 0, 0, 0);
      white-space: nowrap;
      border: 0;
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

    /* Loading: shapes of the page, not a spinner */
    .loading { padding-top: 16px; }
    .skeleton { background: #eef0f3; border-radius: 6px; margin-bottom: 14px; }
    .skeleton-kicker { width: 140px; height: 14px; }
    .skeleton-title { width: min(640px, 90%); height: 34px; }
    .skeleton-line { width: min(420px, 70%); height: 20px; }
    .skeleton-block { width: min(680px, 100%); height: 220px; margin-top: 32px; }

    .not-found h1 { font-size: 24px; font-weight: 500; margin: 16px 0 8px; outline: none; }
    .not-found p { color: var(--page-ink-secondary); margin: 0 0 20px; }

    /* Header */
    .decision-header {
      padding: 8px 0 24px;
      border-bottom: 1px solid var(--page-rule);
    }

    .kicker {
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 4px 10px;
      margin: 8px 0 0;
      font-size: 13px;
      line-height: 18px;
      color: var(--page-ink-secondary);
    }

    .decision-id {
      font-weight: 600;
      letter-spacing: 0.02em;
      font-variant-numeric: tabular-nums;
    }

    .decision-type {
      padding-left: 10px;
      border-left: 1px solid #d5d9df;
    }

    .decision-title {
      max-width: 30em;
      margin: 8px 0 0;
      font-size: 30px;
      line-height: 1.22;
      font-weight: 500;
      letter-spacing: -0.012em;
      overflow-wrap: anywhere;
      outline: none;
    }

    .facts {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px 20px;
      margin-top: 16px;
    }

    .status-chip {
      flex: 0 0 auto;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      height: 28px;
      padding: 0 12px 0 8px;
      box-sizing: border-box;
      border-radius: 14px;
      font-size: 13px;
      font-weight: 500;
    }

    .status-chip .status-icon { font-size: 18px; width: 18px; height: 18px; }

    .status-proposed { background: #fff3e0; color: #c43e00; }
    .status-accepted { background: #e8f5e9; color: #2e7d32; }
    .status-archived { background: #eceff1; color: #546e7a; }
    .status-superseded { background: #e3f2fd; color: #1565c0; }

    .fact-list {
      display: flex;
      flex-wrap: wrap;
      gap: 6px 20px;
      margin: 0;
      font-size: 14px;
      line-height: 20px;
    }

    .fact { display: flex; gap: 6px; min-width: 0; }
    .fact dt { color: var(--page-ink-secondary); }
    .fact dd { margin: 0; overflow-wrap: anywhere; }
    .quiet { color: var(--page-ink-secondary); }

    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      margin-top: 20px;
    }

    .action {
      height: var(--page-action-height);
      min-width: 0;
    }

    .more-button {
      width: var(--page-action-height);
      height: var(--page-action-height);
      padding: 0;
      display: inline-flex;
      align-items: center;
      justify-content: center;
    }

    .action-reason {
      margin: 10px 0 0;
      max-width: 60ch;
      font-size: 13px;
      line-height: 1.45;
      color: var(--page-ink-secondary);
    }

    ::ng-deep .danger-item, ::ng-deep .danger-item mat-icon { color: #b3261e; }

    /* Supersede: what replaced it, said plainly and linked */
    .lifecycle-notice {
      display: flex;
      align-items: flex-start;
      gap: 12px;
      margin: 20px 0 0;
      padding: 14px 16px;
      border-radius: 10px;
      font-size: 14px;
      line-height: 1.5;
    }

    .superseded {
      background: #eef5fd;
      border: 1px solid #b9d4f3;
      color: #0d3c78;
    }

    .quiet-notice {
      background: #f5f6f8;
      color: var(--page-ink-secondary);
    }

    .notice-icon { flex: 0 0 auto; font-size: 20px; width: 20px; height: 20px; margin-top: 1px; }
    .notice-body { min-width: 0; }

    .notice-title {
      margin: 0 0 4px;
      font-size: 15px;
      font-weight: 600;
      line-height: 1.4;
    }

    .notice-links { list-style: none; margin: 0; padding: 0; }
    .notice-links li { overflow-wrap: anywhere; }
    .notice-links a, .supersedes-line a { color: inherit; font-weight: 600; }
    .linked-title { margin-left: 4px; }

    .notice-detail { margin: 6px 0 0; color: #33507a; font-size: 13px; }
    .undo-button { margin-top: 10px; background: #fff; }

    .supersedes-line {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      margin: 16px 0 0;
      font-size: 14px;
      line-height: 1.5;
      color: var(--page-ink-secondary);
      overflow-wrap: anywhere;
    }

    .supersedes-line a { color: #1a4f9c; }

    app-decision-lock-notice { display: block; margin-top: 20px; }

    /* Body: the document and, beside it on wide screens, the secondary material */
    .layout {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: 40px;
      margin-top: 32px;
    }

    @media (min-width: 1100px) {
      .layout {
        grid-template-columns: minmax(0, 1fr) 320px;
        gap: 64px;
      }
    }

    .document { max-width: 68ch; }

    .document-section + .document-section { margin-top: 36px; }

    .section-heading {
      margin: 0 0 10px;
      font-size: 19px;
      line-height: 1.3;
      font-weight: 600;
      letter-spacing: -0.005em;
    }

    .section-text {
      margin: 0;
      font-size: 16px;
      line-height: 1.65;
      overflow-wrap: anywhere;
    }

    .section-text.empty { color: var(--page-ink-secondary); font-style: italic; }

    .secondary {
      display: flex;
      flex-direction: column;
      gap: 28px;
      min-width: 0;
    }

    @media (max-width: 1099.98px) {
      .secondary { padding-top: 28px; border-top: 1px solid var(--page-rule); }
    }

    .aside-heading {
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 0 0 10px;
      font-size: 15px;
      font-weight: 600;
      line-height: 1.3;
    }

    .count {
      min-width: 22px;
      height: 22px;
      padding: 0 7px;
      box-sizing: border-box;
      border-radius: 11px;
      background: #eef0f3;
      font-size: 12px;
      font-weight: 600;
      line-height: 22px;
      text-align: center;
      color: var(--page-ink-secondary);
    }

    .aside-empty { margin: 0; font-size: 14px; color: var(--page-ink-secondary); }

    .link-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 12px; }
    .link-item { display: flex; flex-direction: column; gap: 2px; font-size: 14px; line-height: 1.45; }
    .link-label { font-size: 12px; font-weight: 600; color: var(--page-ink-secondary); }
    .link-target { color: #1a4f9c; text-decoration: none; overflow-wrap: anywhere; }
    .link-target:hover span:last-child { text-decoration: underline; }
    .link-id { font-weight: 600; margin-right: 6px; font-variant-numeric: tabular-nums; }
    .link-notes { color: var(--page-ink-secondary); font-size: 13px; }

    .tag-list { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; }

    .tag {
      display: inline-flex;
      align-items: center;
      max-width: 100%;
      overflow-wrap: anywhere;
      gap: 4px;
      padding: 3px 10px;
      border-radius: 12px;
      border: 1px solid #dfe3e8;
      background: #f7f8fa;
      font-size: 13px;
      color: #3c4043;
    }

    .tag-icon { font-size: 15px; width: 15px; height: 15px; color: var(--page-ink-secondary); }

    @media (max-width: 600px) {
      .decision-page { padding: 8px 16px 40px; }
      .decision-title { font-size: 25px; line-height: 1.25; }
      .facts { gap: 10px 16px; }
      .fact-list { flex-direction: column; gap: 4px; }
      .layout { margin-top: 24px; }
      .section-heading { font-size: 18px; }
    }
  `]
})
export class DecisionViewComponent implements OnInit, AfterViewChecked, OnDestroy {
  /** The organisation's headings. Setting it works the sections out again. */
  get copy(): DecisionFormCopy {
    return this.formCopy;
  }
  set copy(value: DecisionFormCopy) {
    this.formCopy = value;
    this.sections = this.buildSections();
  }

  /** The decision shown. Setting it works the sections out again, once, not on every check. */
  get decision(): Decision | null {
    return this.current;
  }
  set decision(value: Decision | null) {
    this.current = value;
    this.sections = this.buildSections();
  }

  /** The three sections under the organisation's headings, with the formatting the text was stored with. */
  sections: DocumentSection[] = [];
  private formCopy: DecisionFormCopy = DECISION_FORM_COPY;
  private current: Decision | null = null;
  isLoading = true;
  loadFailed = false;
  tenant = '';

  readonly statusLabel = statusLabel;
  readonly statusIcon = statusIcon;

  @ViewChild('heading') private heading?: ElementRef<HTMLElement>;
  private focusPending = false;
  private routeSub?: Subscription;

  constructor(
    private route: ActivatedRoute,
    private router: Router,
    private decisionService: DecisionService,
    public authService: AuthService,
    private templateService: DecisionTemplateService,
    private dialog: MatDialog,
    private snackBar: MatSnackBar,
    private pageMessages: DecisionPageMessageService
  ) {}

  ngOnInit(): void {
    this.tenant = this.route.snapshot.paramMap.get('tenant') || '';
    if (!this.authService.isMasterAccount) {
      // The headings work without it: the General headings stay when it cannot be loaded
      this.templateService.getTenantTemplate().subscribe({
        next: (tenantTemplate) => (this.copy = formCopyFor(tenantTemplate.template)),
        error: () => {}
      });
    }
    // A link to another decision on this page reuses the component: follow the id. A newer
    // id cancels the request for the one before, so a late answer never shows the wrong decision.
    this.routeSub = this.route.paramMap.pipe(
      map((params) => Number(params.get('id'))),
      switchMap((id) => this.load(id))
    ).subscribe();
  }

  ngOnDestroy(): void {
    this.routeSub?.unsubscribe();
  }

  /** After the page (or another decision) has loaded, focus moves to its heading. */
  ngAfterViewChecked(): void {
    if (this.focusPending && this.heading) {
      this.focusPending = false;
      this.heading.nativeElement.focus({ preventScroll: true });
    }
  }

  /** The decision with this id; subscribed to through switchMap on the route's id. */
  load(id: number): Observable<unknown> {
    if (!Number.isInteger(id) || id <= 0) {
      this.decision = null;
      this.isLoading = false;
      this.loadFailed = true;
      this.focusPending = true;
      return EMPTY;
    }
    this.isLoading = true;
    this.loadFailed = false;
    return this.decisionService.getDecision(id).pipe(
      tap((decision) => {
        this.decision = decision;
        this.isLoading = false;
        this.focusPending = true;
        // A message the form left on its way back here ("Changes saved")
        const message = this.pageMessages.take(decision.id);
        if (message) {
          this.snackBar.open(message, 'Close', { duration: 3000 });
        }
        if (typeof window !== 'undefined' && typeof window.scrollTo === 'function') {
          window.scrollTo({ top: 0 });
        }
      }),
      catchError(() => {
        this.decision = null;
        this.isLoading = false;
        this.loadFailed = true;
        this.focusPending = true;
        return EMPTY;
      })
    );
  }

  get rules(): StatusRules | undefined {
    return this.decision?.status_rules;
  }

  displayId(decision: { id: number; display_id?: string | null }): string {
    return decision.display_id || `ADR-${decision.id}`;
  }

  refId(relationship: DecisionRelationship): string {
    const counterpart = relationship.counterpart;
    return counterpart ? (counterpart.display_id || `ADR-${counterpart.id}`) : '';
  }

  get ownerName(): string {
    const decision = this.decision;
    if (!decision) {
      return '';
    }
    return decision.owner?.name || decision.owner?.email || decision.owner_email || '';
  }

  /** "Last changed" only when it says something the "Recorded" line does not. */
  get showUpdated(): boolean {
    const decision = this.decision;
    if (!decision?.updated_at) {
      return false;
    }
    return new Date(decision.updated_at).getTime() - new Date(decision.created_at).getTime() > 60_000;
  }

  private buildSections(): DocumentSection[] {
    const decision = this.current;
    if (!decision) {
      return [];
    }
    return (['context', 'decision', 'consequences'] as const).map((key) => ({
      key,
      heading: this.formCopy[key].label,
      html: decisionTextPlain(decision[key]) ? decisionTextHtml(decision[key]) : ''
    }));
  }

  /** Every link, outgoing and incoming, each named by its own label (Supersedes, Superseded by, ...). */
  get relationships(): DecisionRelationship[] {
    return [...(this.decision?.outgoing_relationships || []), ...(this.decision?.incoming_relationships || [])];
  }

  /** The decisions this one replaces (its outgoing supersedes links). */
  get supersedes(): DecisionRelationship[] {
    return (this.decision?.outgoing_relationships || [])
      .filter((relationship) => relationship.relationship_type === 'supersedes' && !!relationship.counterpart);
  }

  /**
   * The reason the server gives when this person may not change the status. Not shown for a
   * superseded decision: the "This decision has been replaced" notice says what to do there.
   */
  get statusReason(): string | null {
    const rules = this.rules;
    if (!rules || rules.can_change_status || rules.superseded_by.length > 0) {
      return null;
    }
    return rules.cannot_change_status_reason || null;
  }

  get undoWhoText(): string {
    return this.rules ? undoSupersedeWhoText(this.rules) : '';
  }

  /**
   * Supersede from the menu: only where the server says a replacing decision may be recorded
   * (`can_supersede`), and not twice when the lock notice already offers it.
   */
  get canSupersede(): boolean {
    const rules = this.rules;
    if (!rules || this.authService.isMasterAccount) {
      return false;
    }
    return rules.can_supersede === true && !rules.text_locked;
  }

  /** The signed-in person's id, so their own comments can be told apart. */
  get currentUserId(): number | null {
    const user = this.authService.currentUser?.user as { id?: number } | null | undefined;
    return this.authService.isMasterAccount ? null : (user?.id ?? null);
  }

  /** A comment added or deleted: the page keeps the list (and the count) the section shows. */
  onCommentsChange(comments: DecisionComment[]): void {
    if (this.decision) {
      this.decision = { ...this.decision, comments, comment_count: comments.length };
    }
  }

  get canDelete(): boolean {
    return !this.authService.isMasterAccount && this.authService.canDeleteDecisions;
  }

  infraIcon(type: string): string {
    return INFRA_ICONS[type] || 'category';
  }

  changeStatus(preset?: DecisionStatus): void {
    const decision = this.decision;
    if (!decision?.status_rules?.can_change_status) {
      return;
    }
    openStatusDialog(this.dialog, { mode: 'change', decision, preset }).subscribe((result) => {
      this.afterStatusDialog(result);
    });
  }

  /** Reopen on a locked decision: the status dialog with Proposed chosen. */
  reopen(): void {
    const decision = this.decision;
    if (!decision?.status_rules) {
      return;
    }
    openStatusDialog(this.dialog, { mode: 'change', decision, preset: 'proposed' }).subscribe((result) => {
      this.afterStatusDialog(result);
    });
  }

  undoSupersede(): void {
    const decision = this.decision;
    if (!decision?.status_rules?.can_undo_supersede) {
      return;
    }
    openStatusDialog(this.dialog, { mode: 'undo', decision }).subscribe((result) => {
      this.afterStatusDialog(result);
    });
  }

  /**
   * After the status or undo dialog. With a result: the change, then focus on the heading.
   * Closed without one (cancelled, or the server refused): the decision is read again, so
   * an action the rules no longer allow is not offered again.
   */
  private afterStatusDialog(result: { decision: Decision; message: string } | undefined | null): void {
    if (result) {
      this.snackBar.open(result.message, 'Close', { duration: 4000 });
      this.applyChange(result.decision);
      this.focusHeading();
    } else {
      this.refresh();
    }
  }

  /** Focus the heading once the dialog has handed focus back (it restores it to its button first). */
  private focusHeading(): void {
    setTimeout(() => this.heading?.nativeElement.focus({ preventScroll: true }));
  }

  /** Read the decision again, quietly: the page stays as it is until the answer comes. */
  private refresh(): void {
    const id = this.decision?.id;
    if (!id) {
      return;
    }
    this.decisionService.getDecision(id).subscribe({
      next: (fresh) => {
        if (this.decision?.id === id) {
          this.decision = fresh;
        }
      },
      error: () => {}
    });
  }

  /** A new decision with the supersedes link to this one filled in. */
  startSupersede(): void {
    if (!this.decision) {
      return;
    }
    this.router.navigate(['/', this.tenant, 'decision', 'new'], { queryParams: { supersedes: this.decision.id } });
  }

  confirmDelete(): void {
    const decision = this.decision;
    if (!decision) {
      return;
    }
    this.dialog.open(ConfirmDialogComponent, {
      data: {
        title: `Delete ${this.displayId(decision)}?`,
        message: buildDecisionDeleteMessage(this.displayId(decision)),
        confirmText: 'Delete',
        cancelText: 'Cancel',
        isDanger: true
      }
    }).afterClosed().subscribe((confirmed) => {
      if (confirmed) {
        this.deleteDecision();
      }
    });
  }

  private deleteDecision(): void {
    const decision = this.decision;
    if (!decision) {
      return;
    }
    this.decisionService.deleteDecision(decision.id).subscribe({
      next: () => {
        this.snackBar.open(`${this.displayId(decision)} deleted`, 'Close', { duration: 4000 });
        this.router.navigate(['/', this.tenant]);
      },
      error: (err) => {
        const reason = err?.error?.message || err?.error?.error;
        this.snackBar.open(reason || 'The decision could not be deleted.', 'Close', { duration: 6000 });
      }
    });
  }

  /**
   * After a status change or an undone replacement: the decision as the server returned it.
   * The history is read again, so the new entry shows.
   */
  private applyChange(changed: Decision): void {
    this.decision = { ...this.decision, ...changed } as Decision;
    const id = changed.id;
    this.decisionService.getDecision(id).subscribe({
      next: (fresh) => {
        if (this.decision?.id === id) {
          this.decision = fresh;
        }
      },
      error: () => {}
    });
  }
}
