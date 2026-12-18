import { Component, ElementRef, HostListener, OnInit, OnDestroy, TemplateRef, ViewChild } from '@angular/core';
import { Subscription, take } from 'rxjs';
import { CommonModule, TitleCasePipe } from '@angular/common';
import { RouterModule, ActivatedRoute, Router } from '@angular/router';
import { HttpClient } from '@angular/common/http';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatCardModule } from '@angular/material/card';
import { MatButtonToggleModule } from '@angular/material/button-toggle';
import { MatMenuModule } from '@angular/material/menu';
import { MatDividerModule } from '@angular/material/divider';
import { MatTooltipModule } from '@angular/material/tooltip';
import { MatProgressSpinnerModule } from '@angular/material/progress-spinner';
import { MatInputModule } from '@angular/material/input';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { MatDialogModule, MatDialog, MatDialogRef } from '@angular/material/dialog';
import { FormsModule } from '@angular/forms';
import { DecisionService } from '../../services/decision.service';
import { AuthService } from '../../services/auth.service';
import { SpaceService } from '../../services/space.service';
import { Decision, User, Space } from '../../models/decision.model';
import {
  TEAM_FOCUS_MAX_LENGTH,
  TEAM_FOCUS_PLACEHOLDER,
  TEAM_FOCUS_QUESTION,
  TEAM_SIZE_OPTIONS,
  teamProfileBody
} from '../shared/team-profile';
import {
  DecisionTemplate,
  DecisionTemplateCatalog,
  DecisionTemplateService,
  IndustrySection,
  TenantDecisionTemplate
} from '../../services/decision-template.service';
import { DecodeEntitiesPipe, decodeEntities } from '../shared/decode-entities';
import { DecisionPlainTextPipe, decisionTextPlain } from '../shared/decision-text';
import { NEW_SPACE_NOT_ALLOWED, openNewSpaceDialog, withNewSpace } from '../shared/new-space-dialog.component';
import { InertMenuItemDirective } from '../shared/inert-menu-item.directive';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';

/** Space filter value for "decisions in no space". */
export const NO_SPACE_FILTER = 'none';

@Component({
  selector: 'app-decision-list',
  standalone: true,
  imports: [
    CommonModule,
    RouterModule,
    FormsModule,
    MatTableModule,
    MatButtonModule,
    MatIconModule,
    MatCardModule,
    MatButtonToggleModule,
    MatMenuModule,
    MatDividerModule,
    MatTooltipModule,
    MatProgressSpinnerModule,
    MatInputModule,
    MatFormFieldModule,
    MatSelectModule,
    MatDialogModule,
    MatSnackBarModule,
    DecodeEntitiesPipe,
    DecisionPlainTextPipe,
    InertMenuItemDirective
  ],
  template: `
    <div class="decision-list-container">
      <div class="header">
        <h1 class="list-title" data-testid="decision-list-title">{{ organisationName }}</h1>
        @if (!authService.isMasterAccount && userDomain) {
          <a mat-flat-button color="primary" class="new-decision-btn" data-testid="new-decision-button"
             [routerLink]="['/', userDomain, 'decision', 'new']">
            <mat-icon>add</mat-icon>
            New decision
          </a>
        }
      </div>

      @if (showTemplateNotice) {
        <div class="template-notice" data-testid="decision-template-notice" role="status">
          <mat-icon>dashboard_customize</mat-icon>
          <div class="template-notice-text">
            <strong>Decision templates for different kinds of organisation are now available.</strong>
            <span>A template changes the headings and prompts on your decisions. Your decisions are not altered.</span>
          </div>
          <div class="template-notice-actions">
            <a mat-flat-button color="primary" data-testid="decision-template-notice-choose"
               [routerLink]="['/' + userDomain + '/admin']" [queryParams]="{ tab: 'decision-template' }"
               (click)="dismissTemplateNotice()">
              Choose a template
            </a>
            <button mat-button data-testid="decision-template-notice-dismiss" (click)="dismissTemplateNotice()">
              Not now
            </button>
          </div>
        </div>
      }

      <!-- Finding and filtering: one toolbar directly above the list -->
      <div class="list-toolbar" data-testid="decision-list-toolbar" role="region" aria-label="Search and filter decisions">
        <div class="search-field" role="search">
          <mat-icon class="search-icon" aria-hidden="true">search</mat-icon>
          <input
            #searchInput
            class="search-input"
            data-testid="decision-search"
            type="search"
            [(ngModel)]="searchTerm"
            (input)="filterDecisions()"
            (keydown.escape)="clearSearch($event)"
            placeholder="Search decisions"
            aria-label="Search decisions"
            aria-keyshortcuts="/"
            autocomplete="off"
          >
          @if (searchTerm) {
            <button type="button" class="search-clear" data-testid="decision-search-clear"
                    aria-label="Clear search" (click)="clearSearch()">
              <mat-icon>close</mat-icon>
            </button>
          }
        </div>

        <button type="button" class="filters-toggle" data-testid="filters-toggle"
                [class.active]="activeFilterCount > 0"
                [attr.aria-expanded]="filtersOpen" aria-controls="decision-list-filters"
                [attr.aria-label]="activeFilterCount ? 'Filters, ' + activeFilterCount + ' active' : 'Filters'"
                (click)="filtersOpen = !filtersOpen">
          <mat-icon aria-hidden="true">tune</mat-icon>
          <span>Filters</span>
          @if (activeFilterCount) {
            <span class="filters-toggle-count" aria-hidden="true">{{ activeFilterCount }}</span>
          }
        </button>

        <div id="decision-list-filters" class="filters" [class.open]="filtersOpen">
          <div class="status-scroll">
            <mat-button-toggle-group
              class="segmented status-segments"
              data-testid="status-filter"
              name="decision-status-filter"
              aria-label="Status"
              hideSingleSelectionIndicator
              [value]="statusFilter"
              (change)="filterByStatus($event.value)">
              <mat-button-toggle value="" data-testid="status-filter-all">All</mat-button-toggle>
              @for (option of statusOptions; track option.value) {
                <mat-button-toggle
                  [value]="option.value"
                  [attr.data-testid]="'status-filter-' + option.value"
                  [matTooltip]="option.hint"
                  matTooltipShowDelay="600">
                  <span class="status-dot" [ngClass]="'status-dot-' + option.value" aria-hidden="true"></span>{{ option.label }}
                </mat-button-toggle>
              }
            </mat-button-toggle-group>
          </div>

          <div class="filter-menus">
            <mat-button-toggle
              class="segmented mine-toggle"
              data-testid="my-decisions-filter"
              [checked]="showMyDecisionsOnly"
              (change)="toggleMyDecisions()"
              matTooltip="Show only decisions you created"
              matTooltipShowDelay="600">
              <mat-icon aria-hidden="true">person</mat-icon>My decisions
            </mat-button-toggle>

            @if (typeFilterOptions.length > 0) {
              <button type="button" class="menu-filter" data-testid="type-filter"
                      [class.active]="typeFilter !== null"
                      [matMenuTriggerFor]="typeMenu"
                      [attr.aria-label]="'Type: ' + typeFilterLabel">
                <span class="menu-filter-name">Type</span>
                <span class="menu-filter-value">{{ typeFilterLabel }}</span>
                <mat-icon aria-hidden="true">expand_more</mat-icon>
              </button>
              <mat-menu #typeMenu="matMenu" class="list-filter-menu">
                <button mat-menu-item role="menuitemradio" [attr.aria-checked]="typeFilter === null"
                        data-testid="type-filter-all" (click)="setTypeFilter(null)">
                  <mat-icon [class.unchecked]="typeFilter !== null">check</mat-icon>All types
                </button>
                <button mat-menu-item role="menuitemradio" [attr.aria-checked]="typeFilter === noTypeFilter"
                        data-testid="type-filter-none" (click)="setTypeFilter(noTypeFilter)">
                  <mat-icon [class.unchecked]="typeFilter !== noTypeFilter">check</mat-icon>No type
                </button>
                <mat-divider></mat-divider>
                @for (type of typeFilterOptions; track type) {
                  <button mat-menu-item role="menuitemradio" [attr.aria-checked]="typeFilter === type"
                          (click)="setTypeFilter(type)">
                    <mat-icon [class.unchecked]="typeFilter !== type">check</mat-icon>{{ type }}
                  </button>
                }
              </mat-menu>
            }

            <!--
              Always shown, also with only the default space, so that "New space…" can be found.
              A space matches the decisions in it, also when they are in other spaces too.
            -->
            @if (showSpaceFilter) {
              <button type="button" class="menu-filter" data-testid="space-filter" #spaceFilterButton
                      [class.active]="spaceFilter !== null"
                      [matMenuTriggerFor]="spaceMenu"
                      [attr.aria-label]="'Space: ' + spaceFilterLabel">
                <span class="menu-filter-name">Space</span>
                <span class="menu-filter-value">{{ spaceFilterLabel }}</span>
                <mat-icon aria-hidden="true">expand_more</mat-icon>
              </button>
              <mat-menu #spaceMenu="matMenu" class="list-filter-menu">
                <button mat-menu-item role="menuitemradio" [attr.aria-checked]="spaceFilter === null"
                        data-testid="space-filter-all" (click)="setSpaceFilter(null)">
                  <mat-icon [class.unchecked]="spaceFilter !== null">check</mat-icon>All spaces
                </button>
                <button mat-menu-item role="menuitemradio" [attr.aria-checked]="spaceFilter === noSpaceFilter"
                        data-testid="space-filter-none" (click)="setSpaceFilter(noSpaceFilter)">
                  <mat-icon [class.unchecked]="spaceFilter !== noSpaceFilter">check</mat-icon>No space
                </button>
                <mat-divider></mat-divider>
                @for (space of spaces; track space.id) {
                  <button mat-menu-item role="menuitemradio" [attr.aria-checked]="spaceFilter === space.id"
                          [attr.data-testid]="'space-filter-' + space.id" (click)="setSpaceFilter(space.id)">
                    <mat-icon [class.unchecked]="spaceFilter !== space.id">check</mat-icon>{{ space.name }}
                    @if (space.is_default) {
                      <span class="default-badge">(Default)</span>
                    }
                  </button>
                }
                <mat-divider></mat-divider>
                @if (authService.canCreateSpaces) {
                  <button mat-menu-item data-testid="space-filter-new" (click)="openNewSpace(spaceFilterButton)">
                    <mat-icon aria-hidden="true">add</mat-icon>New space…
                  </button>
                } @else {
                  <button mat-menu-item appInertMenuItem disableRipple class="new-space-unavailable"
                          data-testid="space-filter-new"
                          aria-labelledby="space-filter-new-label" aria-describedby="space-filter-new-why">
                    <mat-icon aria-hidden="true">add</mat-icon>
                    <span class="new-space-lines">
                      <span id="space-filter-new-label">New space…</span>
                      <small id="space-filter-new-why" data-testid="space-filter-new-why">{{ newSpaceNotAllowed }}</small>
                    </span>
                  </button>
                }
              </mat-menu>
            }
          </div>
        </div>

        <div class="result-summary">
          <span class="result-count" data-testid="decision-count" aria-live="polite">
            @if (isLoading) {
              &nbsp;
            } @else if (hasActiveFilters()) {
              <strong>{{ filteredDecisions.length }}</strong> of {{ decisions.length }} {{ decisions.length === 1 ? 'decision' : 'decisions' }}
            } @else {
              <strong>{{ decisions.length }}</strong> {{ decisions.length === 1 ? 'decision' : 'decisions' }}
            }
          </span>
          @if (hasActiveFilters()) {
            <button type="button" class="text-action" data-testid="clear-filters" (click)="clearFilters()">
              Clear filters
            </button>
          }
        </div>
      </div>

      @if (isLoading) {
        <div class="loading-container">
          <mat-spinner diameter="48"></mat-spinner>
          <p class="loading-text">Loading decisions...</p>
        </div>
      } @else if (filteredDecisions.length === 0) {
        <mat-card class="empty-state" appearance="outlined" data-testid="decision-list-empty">
          <mat-card-content>
            <div class="empty-icon-container">
              <mat-icon>{{ hasActiveFilters() && !emptySpace ? 'search_off' : 'description' }}</mat-icon>
            </div>
            @if (emptySpace; as space) {
              <h2 data-testid="empty-space-heading">No decisions in {{ space.name }} yet.</h2>
              <p>When you add a decision, choose this space in the Spaces field and it will appear here.</p>
            } @else {
              <h2>{{ hasActiveFilters() ? 'No matching decisions' : 'No decisions yet' }}</h2>
              <p>{{ hasActiveFilters() ? emptyFilteredMessage : 'Create your first decision record to start documenting choices that matter' }}</p>
            }
            @if (!hasActiveFilters() && !authService.isMasterAccount && userDomain) {
              <a mat-flat-button color="primary" class="create-btn" [routerLink]="['/', userDomain, 'decision', 'new']">
                <mat-icon>add</mat-icon>
                Create your first decision
              </a>
            }
            @if (hasActiveFilters()) {
              <button mat-stroked-button color="primary" data-testid="empty-clear-filters" (click)="clearFilters()">
                Clear filters
              </button>
            }
          </mat-card-content>
        </mat-card>
      } @else {
        <div class="decisions-grid">
          @for (decision of filteredDecisions; track decision.id) {
            <!--
              One card per decision: what it is (id and type), the title, a short preview,
              then one line of facts. The title is the link to the decision page; it
              stretches over the whole card, so the card is one click target and one tab stop.
            -->
            <mat-card class="decision-card" appearance="outlined" [attr.data-status]="decision.status">
              <div class="card-kicker">
                <span class="decision-id" data-testid="decision-card-id">{{ decision.display_id || 'ADR-' + decision.id }}</span>
                @if (decision.decision_type) {
                  <span class="decision-type" data-testid="decision-card-type" [attr.title]="decision.decision_type">{{ decision.decision_type }}</span>
                }
              </div>
              <h2 class="card-title">
                <a class="card-open" data-testid="decision-card-open"
                   [routerLink]="['/', userDomain, 'decision', decision.id]">{{ decision.title | decodeEntities }}</a>
              </h2>
              @if (decision.context | decisionPlainText) {
                <p class="context-preview" data-testid="decision-card-preview">{{ decision.context | decisionPlainText | slice:0:400 }}</p>
              }
              @if (decision.infrastructure && decision.infrastructure.length > 0) {
                <div class="infrastructure-tags">
                  @for (infra of decision.infrastructure.slice(0, 3); track infra.id) {
                    <span class="infra-tag" [attr.data-type]="infra.type">
                      <mat-icon class="infra-icon">{{ getInfraIcon(infra.type) }}</mat-icon>
                      {{ infra.name }}
                    </span>
                  }
                  @if (decision.infrastructure.length > 3) {
                    <span class="infra-more">+{{ decision.infrastructure.length - 3 }} more</span>
                  }
                </div>
              }
              <div class="card-facts" data-testid="decision-card-facts">
                <span class="status-chip" [ngClass]="'status-' + decision.status">
                  <mat-icon class="status-icon" aria-hidden="true">{{ getStatusIcon(decision.status) }}</mat-icon>{{ decision.status | titlecase }}
                </span>
                @if (decision.created_by) {
                  <span class="fact author" data-testid="decision-card-author">{{ decision.created_by.name || decision.created_by.email }}</span>
                }
                <time class="fact date" data-testid="decision-card-date"
                      [attr.datetime]="decision.created_at"
                      [attr.title]="decision.created_at | date:'d MMMM y'">{{ decision.created_at | date:cardDateFormat(decision.created_at) }}</time>
              </div>
            </mat-card>
          }
        </div>
      }

      <!-- Slack Welcome Modal -->
      <ng-template #slackWelcomeDialog>
        <div class="slack-welcome-dialog">
          <div class="slack-welcome-header">
            <div class="slack-logo">
              <svg viewBox="0 0 127 127" width="48" height="48">
                <path d="M27.2 80c0 7.3-5.9 13.2-13.2 13.2C6.7 93.2.8 87.3.8 80c0-7.3 5.9-13.2 13.2-13.2h13.2V80zm6.6 0c0-7.3 5.9-13.2 13.2-13.2 7.3 0 13.2 5.9 13.2 13.2v33c0 7.3-5.9 13.2-13.2 13.2-7.3 0-13.2-5.9-13.2-13.2V80z" fill="#E01E5A"/>
                <path d="M47 27c-7.3 0-13.2-5.9-13.2-13.2C33.8 6.5 39.7.6 47 .6c7.3 0 13.2 5.9 13.2 13.2V27H47zm0 6.7c7.3 0 13.2 5.9 13.2 13.2 0 7.3-5.9 13.2-13.2 13.2H13.9C6.6 60.1.7 54.2.7 46.9c0-7.3 5.9-13.2 13.2-13.2H47z" fill="#36C5F0"/>
                <path d="M99.9 46.9c0-7.3 5.9-13.2 13.2-13.2 7.3 0 13.2 5.9 13.2 13.2 0 7.3-5.9 13.2-13.2 13.2H99.9V46.9zm-6.6 0c0 7.3-5.9 13.2-13.2 13.2-7.3 0-13.2-5.9-13.2-13.2V13.8C66.9 6.5 72.8.6 80.1.6c7.3 0 13.2 5.9 13.2 13.2v33.1z" fill="#2EB67D"/>
                <path d="M80.1 99.8c7.3 0 13.2 5.9 13.2 13.2 0 7.3-5.9 13.2-13.2 13.2-7.3 0-13.2-5.9-13.2-13.2V99.8h13.2zm0-6.6c-7.3 0-13.2-5.9-13.2-13.2 0-7.3 5.9-13.2 13.2-13.2h33.1c7.3 0 13.2 5.9 13.2 13.2 0 7.3-5.9 13.2-13.2 13.2H80.1z" fill="#ECB22E"/>
              </svg>
            </div>
            <h2>Welcome to Decision Records!</h2>
          </div>

          <p class="slack-welcome-intro">
            You've successfully signed in with Slack. Your account is now connected and ready to go.
          </p>

          <div class="slack-welcome-benefits">
            <div class="benefit-item">
              <mat-icon>bolt</mat-icon>
              <div>
                <strong>Create decisions from Slack</strong>
                <p>Use <code>/decision</code> to capture decisions without leaving Slack</p>
              </div>
            </div>
            <div class="benefit-item">
              <mat-icon>notifications_active</mat-icon>
              <div>
                <strong>Stay informed</strong>
                <p>Get notified in Slack when decisions are created or updated</p>
              </div>
            </div>
            <div class="benefit-item">
              <mat-icon>search</mat-icon>
              <div>
                <strong>Find decisions fast</strong>
                <p>Search and view decisions with <code>/decision search</code> or <code>/decision list</code></p>
              </div>
            </div>
          </div>

          <div class="slack-welcome-tagline">
            <mat-icon>auto_awesome</mat-icon>
            <span>Long-term decision memory for your organisation</span>
          </div>

          <div class="slack-welcome-actions">
            <button mat-raised-button color="primary" (click)="dismissSlackWelcome()">
              Let's Go!
            </button>
          </div>
        </div>
      </ng-template>

      <!-- Admin Onboarding Modal -->
      <ng-template #adminOnboardingDialog>
        <div class="onboarding-dialog">
          <div class="onboarding-body">
          <div class="onboarding-header">
            <mat-icon class="onboarding-icon">admin_panel_settings</mat-icon>
            <h2>You're a Provisional Admin</h2>
          </div>

          <p class="onboarding-intro">
            You are currently a provisional administrator for <strong>{{ userDomain }}</strong>.
            Some settings will unlock once others from your organisation join.
          </p>

          <div class="onboarding-tip">
            <mat-icon>lightbulb</mat-icon>
            <div>
              <strong>Tip: Shared administration</strong>
              <p>
                Administration is shared. Consider assigning this role to people who can represent organisational continuity.
              </p>
            </div>
          </div>

          <div class="onboarding-features">
            <h3>As a steward, you can:</h3>
            <ul>
              <li>
                <mat-icon>person_add</mat-icon>
                <span>Invite colleagues using their &#64;{{ userDomain }} email address</span>
              </li>
              <li>
                <mat-icon>settings</mat-icon>
                <span>Configure authentication and security settings</span>
              </li>
              <li>
                <mat-icon>group</mat-icon>
                <span>Manage users and share administrative responsibilities</span>
              </li>
            </ul>
          </div>

          @if (showTeamProfileQuestion) {
            <div class="onboarding-team-profile" data-testid="onboarding-team-profile">
              <h3>Two optional questions</h3>
              <p class="onboarding-team-profile-why">
                It helps us build for teams like yours. You can skip this and answer later in organisation settings.
                <a href="/dpa" target="_blank" rel="noopener" data-testid="onboarding-data-link">How we handle your data</a>
              </p>
              <mat-form-field appearance="outline" class="onboarding-field" subscriptSizing="dynamic">
                <mat-label>{{ teamFocusQuestion }}</mat-label>
                <input
                  matInput
                  data-testid="onboarding-team-focus"
                  [(ngModel)]="onboardingTeamFocus"
                  [attr.maxlength]="teamFocusMaxLength"
                  [placeholder]="teamFocusPlaceholder">
              </mat-form-field>
              <mat-form-field appearance="outline" class="onboarding-field" subscriptSizing="dynamic">
                <mat-label>Team size</mat-label>
                <mat-select data-testid="onboarding-team-size" [(ngModel)]="onboardingTeamSize">
                  <mat-option [value]="null">Prefer not to say</mat-option>
                  @for (option of teamSizeOptions; track option.code) {
                    <mat-option [value]="option.code">{{ option.label }}</mat-option>
                  }
                </mat-select>
              </mat-form-field>
            </div>
          }

          @if (showTemplateQuestion) {
            <div class="onboarding-team-profile" data-testid="onboarding-decision-template">
              <h3>What kind of organisation are you?</h3>
              <p class="onboarding-team-profile-why">
                Optional. Your answer suggests a decision template: the headings and prompts shown on your decisions.
                Skip it and you get the General template. You can change this in organisation settings.
              </p>
              <mat-form-field appearance="outline" class="onboarding-field" subscriptSizing="dynamic">
                <mat-label>Industry</mat-label>
                <mat-select data-testid="onboarding-industry" class="industry-select" [(ngModel)]="onboardingIndustry">
                  <mat-option [value]="null">Prefer not to say</mat-option>
                  @for (industry of industries; track industry.code) {
                    <mat-option [value]="industry.code">{{ industry.title }}</mat-option>
                  }
                </mat-select>
              </mat-form-field>
              @if (onboardingSuggestedTemplate; as suggested) {
                <p class="onboarding-template-choice" data-testid="onboarding-template-choice">
                  We will use the <strong>{{ suggested.label }}</strong> template for your decisions.
                </p>
              }
              <p class="onboarding-industry-credit">{{ industryCredit }}</p>
            </div>
          }
          </div>

          <div class="onboarding-actions">
            <button mat-stroked-button data-testid="onboarding-dismiss" (click)="dismissOnboarding()">
              Got it
            </button>
            <button mat-raised-button color="primary" [routerLink]="['/' + userDomain + '/admin']" (click)="dismissOnboarding()">
              <mat-icon>settings</mat-icon>
              Go to Settings
            </button>
          </div>
        </div>
      </ng-template>
    </div>
  `,
  styles: [`
    /*
     * The list page. The decisions are the content: the heading is one line
     * (the organisation's name and the one primary action) and finding and
     * filtering is a single toolbar directly above the list.
     */
    :host {
      --list-ink: #1a1a1a;
      --list-ink-secondary: #5f6368;
      --list-control-border: #bfc5ce;
      --list-control-hover: #f3f4f7;
      --list-selected-bg: #e8eaf6;
      --list-selected-ink: #283593;
      --list-focus: #3f51b5;
      --list-control-height: 36px;
    }

    @media (pointer: coarse) {
      :host {
        --list-control-height: 44px;
      }
    }

    .decision-list-container {
      padding: 24px 32px 32px;
      max-width: 1400px;
      margin: 0 auto;
    }

    .header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
      margin-bottom: 16px;
    }

    .list-title {
      margin: 0;
      min-width: 0;
      font-size: 28px;
      line-height: 1.2;
      font-weight: 500;
      letter-spacing: -0.01em;
      color: var(--list-ink);
      overflow-wrap: anywhere;
    }

    .new-decision-btn {
      flex: 0 0 auto;
      padding: 0 20px;
      height: 40px;
      font-weight: 500;
      letter-spacing: 0.25px;
    }

    .new-decision-btn mat-icon {
      margin-right: 8px;
    }

    /* Toolbar: one row on a laptop, two on a tablet, search plus a Filters button on a phone */
    .list-toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px 12px;
      margin-bottom: 20px;
    }

    .search-field {
      order: 1;
      flex: 0 1 260px;
      min-width: 180px;
      display: flex;
      align-items: center;
      height: var(--list-control-height);
      box-sizing: border-box;
      padding: 0 4px 0 10px;
      background: #fff;
      border: 1px solid var(--list-control-border);
      border-radius: 8px;
      transition: border-color 0.15s ease, box-shadow 0.15s ease;
    }

    .search-field:hover {
      border-color: #9aa1ac;
    }

    .search-field:focus-within {
      border-color: var(--list-focus);
      box-shadow: 0 0 0 1px var(--list-focus);
    }

    .search-icon {
      flex: 0 0 auto;
      font-size: 20px;
      width: 20px;
      height: 20px;
      margin-right: 6px;
      color: var(--list-ink-secondary);
    }

    .search-input {
      flex: 1;
      min-width: 0;
      height: 100%;
      border: none;
      background: transparent;
      outline: none;
      font: inherit;
      font-size: 14px;
      color: var(--list-ink);
    }

    .search-input::placeholder {
      color: #6b7079;
    }

    .search-input::-webkit-search-cancel-button {
      -webkit-appearance: none;
      appearance: none;
    }

    .search-clear {
      flex: 0 0 auto;
      display: flex;
      align-items: center;
      justify-content: center;
      width: 28px;
      height: 28px;
      padding: 0;
      border: none;
      border-radius: 6px;
      background: transparent;
      color: var(--list-ink-secondary);
      cursor: pointer;
    }

    .search-clear:hover {
      background: var(--list-control-hover);
      color: var(--list-ink);
    }

    .search-clear mat-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
    }

    .filters {
      order: 2;
      display: flex;
      align-items: center;
      gap: 8px 12px;
      min-width: 0;
    }

    .filter-menus {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .result-summary {
      order: 3;
      margin-left: auto;
      display: flex;
      align-items: center;
      gap: 4px;
      white-space: nowrap;
      font-size: 13px;
      color: var(--list-ink-secondary);
      font-variant-numeric: tabular-nums;
    }

    .result-count strong {
      font-weight: 600;
      color: var(--list-ink);
    }

    .text-action {
      height: var(--list-control-height);
      padding: 0 8px;
      border: none;
      border-radius: 6px;
      background: transparent;
      font: inherit;
      font-size: 13px;
      font-weight: 500;
      color: #3949ab;
      cursor: pointer;
    }

    .text-action:hover {
      background: var(--list-selected-bg);
    }

    /* Segmented status control and the "My decisions" toggle (Material button toggles) */
    .segmented {
      --mat-standard-button-toggle-height: calc(var(--list-control-height) - 2px);
      --mat-standard-button-toggle-shape: 8px;
      --mat-standard-button-toggle-divider-color: var(--list-control-border);
      --mat-standard-button-toggle-background-color: #fff;
      --mat-standard-button-toggle-text-color: #3c4043;
      --mat-standard-button-toggle-selected-state-background-color: var(--list-selected-bg);
      --mat-standard-button-toggle-selected-state-text-color: var(--list-selected-ink);
      --mat-standard-button-toggle-label-text-size: 14px;
      --mat-standard-button-toggle-label-text-weight: 500;
      --mat-standard-button-toggle-label-text-tracking: 0;
      --mat-standard-button-toggle-state-layer-color: #1a1a1a;
      --mat-standard-button-toggle-hover-state-layer-opacity: 0.04;
      --mat-standard-button-toggle-focus-state-layer-opacity: 0.08;
      flex: 0 0 auto;
    }

    :host ::ng-deep .segmented .mat-button-toggle-label-content {
      padding: 0 12px;
    }

    :host ::ng-deep .segmented .mat-button-toggle-checked .mat-button-toggle-label-content {
      font-weight: 600;
    }

    :host ::ng-deep .segmented .mat-button-toggle-button:focus-visible {
      outline: 2px solid var(--list-focus);
      outline-offset: -3px;
      border-radius: 8px;
    }

    .status-dot {
      display: inline-block;
      width: 8px;
      height: 8px;
      margin-right: 7px;
      border-radius: 50%;
      vertical-align: middle;
      position: relative;
      top: -1px;
    }

    .status-dot-proposed { background: #ef6c00; }
    .status-dot-accepted { background: #2e7d32; }
    .status-dot-archived { background: #78909c; }
    .status-dot-superseded { background: #1565c0; }

    .mine-toggle mat-icon {
      font-size: 18px;
      width: 18px;
      height: 18px;
      margin-right: 6px;
      position: relative;
      top: -1px;
    }

    /* Menu buttons: show the chosen value, tinted while a value narrows the list */
    .menu-filter,
    .filters-toggle {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      height: var(--list-control-height);
      box-sizing: border-box;
      padding: 0 8px 0 12px;
      border: 1px solid var(--list-control-border);
      border-radius: 8px;
      background: #fff;
      font: inherit;
      font-size: 14px;
      font-weight: 500;
      color: #3c4043;
      cursor: pointer;
      white-space: nowrap;
    }

    .menu-filter:hover,
    .filters-toggle:hover {
      background: var(--list-control-hover);
    }

    .menu-filter:focus-visible,
    .filters-toggle:focus-visible,
    .text-action:focus-visible,
    .search-clear:focus-visible {
      outline: 2px solid var(--list-focus);
      outline-offset: 2px;
    }

    .menu-filter-name {
      color: var(--list-ink-secondary);
      font-weight: 400;
    }

    .menu-filter-value {
      max-width: 200px;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .menu-filter mat-icon,
    .filters-toggle mat-icon {
      font-size: 20px;
      width: 20px;
      height: 20px;
      color: var(--list-ink-secondary);
    }

    .menu-filter.active,
    .filters-toggle.active {
      background: var(--list-selected-bg);
      border-color: #9fa8da;
      color: var(--list-selected-ink);
    }

    .menu-filter.active .menu-filter-name,
    .menu-filter.active mat-icon,
    .filters-toggle.active mat-icon {
      color: var(--list-selected-ink);
    }

    .menu-filter.active .menu-filter-value {
      font-weight: 600;
    }

    ::ng-deep .list-filter-menu.mat-mdc-menu-panel {
      max-width: 340px;
      --mat-menu-item-label-text-size: 14px;
      --mat-menu-item-label-text-tracking: 0;
    }

    @media (pointer: fine) {
      ::ng-deep .list-filter-menu .mat-mdc-menu-item {
        min-height: 40px;
      }
    }

    ::ng-deep .list-filter-menu .mat-mdc-menu-item .mat-icon {
      color: var(--list-selected-ink);
    }

    ::ng-deep .list-filter-menu .mat-mdc-menu-item .mat-icon.unchecked {
      visibility: hidden;
    }

    /* "New space…" for someone who cannot create one: greyed, with the reason on a second line */
    ::ng-deep .list-filter-menu .mat-mdc-menu-item.new-space-unavailable {
      cursor: not-allowed;
      padding-top: 6px;
      padding-bottom: 6px;
      color: rgba(0, 0, 0, 0.38);
    }

    ::ng-deep .list-filter-menu .mat-mdc-menu-item.new-space-unavailable .mat-icon {
      color: rgba(0, 0, 0, 0.38);
    }

    ::ng-deep .list-filter-menu .new-space-lines {
      display: flex;
      flex-direction: column;
      line-height: 1.3;
      white-space: normal;
    }

    ::ng-deep .list-filter-menu .new-space-lines small {
      font-size: 12px;
      color: rgba(0, 0, 0, 0.6);
    }

    /* Only on a phone */
    .filters-toggle {
      display: none;
      order: 2;
      padding: 0 12px;
    }

    .filters-toggle[aria-expanded="true"] {
      border-color: #9aa1ac;
      background: var(--list-control-hover);
    }

    .filters-toggle-count {
      min-width: 20px;
      height: 20px;
      padding: 0 6px;
      box-sizing: border-box;
      border-radius: 10px;
      background: var(--list-selected-ink);
      color: #fff;
      font-size: 12px;
      font-weight: 600;
      line-height: 20px;
      text-align: center;
    }

    .default-badge {
      font-size: 11px;
      color: #6b7079;
      margin-left: 4px;
    }

    /* Tablet and small laptop: search and count on the first row, filters on the second */
    @media (max-width: 1199px) {
      .search-field {
        flex: 1 1 260px;
        max-width: 420px;
      }

      .result-summary {
        order: 2;
      }

      .filters {
        order: 3;
        flex: 1 1 100%;
        flex-wrap: wrap;
      }
    }

    /* Phone: search and a Filters button; the filters open below them */
    @media (max-width: 599px) {
      .header {
        align-items: flex-start;
      }

      .list-title {
        font-size: 24px;
        padding-top: 6px;
      }

      .new-decision-btn {
        height: 44px;
        padding: 0 16px;
      }

      .list-toolbar {
        gap: 8px;
        margin-bottom: 16px;
      }

      .search-field {
        flex: 1 1 0;
        max-width: none;
        min-width: 0;
      }

      .filters-toggle {
        display: inline-flex;
      }

      .filters {
        display: none;
        order: 3;
        flex: 1 1 100%;
        flex-direction: column;
        align-items: stretch;
        gap: 8px;
      }

      .filters.open {
        display: grid;
        grid-template-columns: minmax(0, 1fr);
      }

      /* Five statuses do not fit 360 px: the row scrolls sideways, nothing is cropped */
      .status-scroll {
        overflow-x: auto;
        margin: 0 -16px;
        padding: 0 16px;
        scrollbar-width: none;
        /* Fade the edges so a cut-off status reads as "scroll for more" */
        -webkit-mask-image: linear-gradient(to right, transparent 0, #000 16px, #000 calc(100% - 32px), transparent 100%);
        mask-image: linear-gradient(to right, transparent 0, #000 16px, #000 calc(100% - 32px), transparent 100%);
      }

      .status-scroll::-webkit-scrollbar {
        display: none;
      }

      .filter-menus {
        flex-wrap: wrap;
      }

      .result-summary {
        order: 4;
        flex: 1 1 100%;
        margin-left: 0;
        justify-content: space-between;
      }
    }

    .loading-container {
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 80px 24px;
    }

    .loading-text {
      margin-top: 16px;
      color: #666;
      font-size: 14px;
    }

    .empty-state {
      text-align: center;
      padding: 64px 24px;
      border-radius: 12px;
      max-width: 480px;
      margin: 48px auto;
    }

    .empty-icon-container {
      width: 80px;
      height: 80px;
      border-radius: 50%;
      background: linear-gradient(135deg, #e3f2fd 0%, #bbdefb 100%);
      display: flex;
      align-items: center;
      justify-content: center;
      margin: 0 auto 24px;
    }

    .empty-icon-container mat-icon {
      font-size: 40px;
      width: 40px;
      height: 40px;
      color: #1565c0;
    }

    .empty-state h2 {
      margin: 0 0 8px 0;
      font-size: 24px;
      font-weight: 500;
      color: #1a1a1a;
    }

    .empty-state p {
      margin: 0 0 24px 0;
      color: #666;
      font-size: 14px;
      line-height: 1.6;
    }

    .create-btn {
      padding: 0 24px;
      height: 44px;
      font-weight: 500;
    }

    .create-btn mat-icon {
      margin-right: 8px;
    }

    .decisions-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
      gap: 16px;
    }

    /*
     * Decision card. Cards in a row share the row's height (grid stretch) and
     * the facts line sits on the bottom edge, so the lines of a row align.
     */
    .decision-card {
      position: relative;
      display: flex;
      flex-direction: column;
      padding: 16px 18px 14px;
      border-radius: 12px;
      cursor: pointer;
      transition: border-color 0.12s ease, box-shadow 0.12s ease;
    }

    .decision-card:hover {
      border-color: #9aa1ac;
      box-shadow: 0 2px 10px rgba(26, 26, 26, 0.08);
    }

    .decision-card:has(.card-open:focus-visible) {
      outline: 2px solid #3f51b5;
      outline-offset: 2px;
    }

    .card-kicker {
      display: flex;
      align-items: baseline;
      gap: 10px;
      min-width: 0;
      font-size: 12px;
      line-height: 16px;
      color: #5f6368;
    }

    .decision-id {
      flex: 0 0 auto;
      font-weight: 600;
      letter-spacing: 0.02em;
      font-variant-numeric: tabular-nums;
    }

    .decision-type {
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      padding-left: 10px;
      border-left: 1px solid #d5d9df;
    }

    .card-title {
      margin: 6px 0 0;
      font-size: 17px;
      line-height: 1.35;
      font-weight: 500;
      color: #1a1a1a;
    }

    /* The title is the card's one control; its ::after covers the card */
    .card-open {
      display: -webkit-box;
      -webkit-box-orient: vertical;
      -webkit-line-clamp: 2;
      line-clamp: 2;
      overflow: hidden;
      width: 100%;
      padding: 0;
      border: none;
      background: none;
      font: inherit;
      color: inherit;
      text-align: left;
      text-decoration: none;
      cursor: pointer;
    }

    .card-open::after {
      content: '';
      position: absolute;
      inset: 0;
      border-radius: 12px;
    }

    .card-open:focus {
      outline: none;
    }

    .context-preview {
      display: -webkit-box;
      -webkit-box-orient: vertical;
      -webkit-line-clamp: 2;
      line-clamp: 2;
      overflow: hidden;
      margin: 6px 0 0;
      font-size: 14px;
      line-height: 1.5;
      color: #5f6368;
    }

    .infrastructure-tags {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 10px;
    }

    .infra-tag {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 12px;
      padding: 2px 8px;
      border-radius: 12px;
      background: #f5f5f5;
      color: #424242;
      border: 1px solid #e0e0e0;
    }

    .infra-tag .infra-icon {
      font-size: 14px;
      width: 14px;
      height: 14px;
      color: #757575;
    }

    .infra-more {
      font-size: 12px;
      color: #6b7079;
      padding: 2px 4px;
    }

    /* One line of facts, left to right: status, who, when */
    .card-facts {
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
      margin-top: auto;
      padding-top: 14px;
      font-size: 12px;
      line-height: 16px;
      color: #5f6368;
    }

    .status-chip {
      flex: 0 0 auto;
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

    .status-chip .status-icon {
      font-size: 16px;
      width: 16px;
      height: 16px;
    }

    .status-proposed { background: #fff3e0; color: #c43e00; }
    .status-accepted { background: #e8f5e9; color: #2e7d32; }
    .status-archived { background: #eceff1; color: #546e7a; }
    .status-superseded { background: #e3f2fd; color: #1565c0; }

    .fact {
      white-space: nowrap;
    }

    .fact + .fact {
      padding-left: 10px;
      border-left: 1px solid #d5d9df;
    }

    .author {
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .date {
      flex: 0 0 auto;
      font-variant-numeric: tabular-nums;
    }

    /* Slack Welcome Modal */
    .slack-welcome-dialog {
      padding: 32px;
      text-align: center;
    }

    .slack-welcome-header {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 16px;
      margin-bottom: 24px;
    }

    .slack-logo {
      width: 48px;
      height: 48px;
    }

    .slack-welcome-header h2 {
      margin: 0;
      font-size: 1.75rem;
      font-weight: 600;
      color: #0f172a;
    }

    .slack-welcome-intro {
      color: #475569;
      font-size: 1rem;
      line-height: 1.6;
      margin: 0 0 24px;
    }

    .slack-welcome-benefits {
      text-align: left;
      margin-bottom: 24px;
    }

    .benefit-item {
      display: flex;
      gap: 12px;
      padding: 12px 16px;
      background: #f8fafc;
      border-radius: 8px;
      margin-bottom: 8px;
    }

    .benefit-item:last-child {
      margin-bottom: 0;
    }

    .benefit-item mat-icon {
      color: #4A154B;
      flex-shrink: 0;
      margin-top: 2px;
    }

    .benefit-item strong {
      display: block;
      color: #1e293b;
      font-size: 0.95rem;
      margin-bottom: 2px;
    }

    .benefit-item p {
      margin: 0;
      font-size: 0.85rem;
      color: #64748b;
      line-height: 1.4;
    }

    .benefit-item code {
      background: #e2e8f0;
      padding: 2px 6px;
      border-radius: 4px;
      font-size: 0.8rem;
      color: #4A154B;
    }

    .slack-welcome-tagline {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      padding: 16px;
      background: linear-gradient(135deg, #f0f9ff 0%, #e0f2fe 100%);
      border-radius: 8px;
      margin-bottom: 24px;
    }

    .slack-welcome-tagline mat-icon {
      color: #0284c7;
    }

    .slack-welcome-tagline span {
      color: #0369a1;
      font-weight: 500;
      font-size: 0.95rem;
    }

    .slack-welcome-actions {
      display: flex;
      justify-content: center;
    }

    .slack-welcome-actions button {
      padding: 0 32px;
      height: 44px;
      font-size: 1rem;
      font-weight: 500;
    }

    /* Admin Onboarding Modal */
    /* The text scrolls and the buttons stay in view, so the dialog can always
       be dismissed, whatever the height of the window. */
    .onboarding-dialog {
      display: flex;
      flex-direction: column;
      max-height: 90vh;
      box-sizing: border-box;
    }

    .onboarding-body {
      flex: 1 1 auto;
      min-height: 0;
      overflow-y: auto;
      padding: 32px 32px 0;
    }

    .onboarding-header {
      display: flex;
      align-items: center;
      gap: 12px;
      margin-bottom: 16px;
    }

    .onboarding-header h2 {
      margin: 0;
      font-size: 1.5rem;
      font-weight: 600;
      color: #0f172a;
    }

    .onboarding-icon {
      font-size: 32px;
      width: 32px;
      height: 32px;
      color: #2563eb;
    }

    .onboarding-intro {
      color: #475569;
      font-size: 1rem;
      line-height: 1.6;
      margin: 0 0 20px;
    }

    .onboarding-intro strong {
      color: #1e40af;
    }

    .onboarding-tip {
      display: flex;
      gap: 12px;
      padding: 16px;
      background: #fef3c7;
      border-radius: 8px;
      margin-bottom: 20px;
    }

    .onboarding-tip mat-icon {
      color: #d97706;
      flex-shrink: 0;
    }

    .onboarding-tip strong {
      display: block;
      color: #92400e;
      margin-bottom: 4px;
    }

    .onboarding-tip p {
      margin: 0;
      font-size: 0.9rem;
      color: #78350f;
      line-height: 1.5;
    }

    .onboarding-features h3 {
      font-size: 0.95rem;
      font-weight: 600;
      color: #374151;
      margin: 0 0 12px;
    }

    .onboarding-features ul {
      list-style: none;
      padding: 0;
      margin: 0 0 24px;
    }

    .onboarding-features li {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 10px 0;
      border-bottom: 1px solid #f1f5f9;
    }

    .onboarding-features li:last-child {
      border-bottom: none;
    }

    .onboarding-features li mat-icon {
      color: #2563eb;
      font-size: 20px;
      width: 20px;
      height: 20px;
    }

    .onboarding-features li span {
      color: #475569;
      font-size: 0.9rem;
    }

    .onboarding-team-profile {
      margin: 0 0 20px;
      padding-top: 16px;
      border-top: 1px solid #e2e8f0;
    }

    .onboarding-team-profile h3 {
      font-size: 0.95rem;
      font-weight: 600;
      color: #374151;
      margin: 0 0 4px;
    }

    .onboarding-team-profile-why {
      margin: 0 0 14px;
      font-size: 0.9rem;
      color: #475569;
      line-height: 1.5;
    }

    .onboarding-team-profile-why a {
      color: #2563eb;
    }

    /* An official industry title can be long: show the chosen one in full, on as many lines as it needs */
    :host ::ng-deep .industry-select .mat-mdc-select-value-text {
      white-space: normal;
    }

    .onboarding-template-choice {
      margin: 0 0 8px;
      font-size: 0.9rem;
      color: #1e3a8a;
    }

    .onboarding-industry-credit {
      margin: 0;
      font-size: 0.75rem;
      color: #64748b;
    }

    .template-notice {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px 16px;
      margin-bottom: 16px;
      padding: 14px 16px;
      border: 1px solid #bfdbfe;
      border-radius: 12px;
      background: #eff6ff;
      color: #1e3a8a;
    }

    .template-notice > mat-icon {
      flex: 0 0 auto;
    }

    .template-notice-text {
      display: flex;
      flex-direction: column;
      gap: 2px;
      flex: 1 1 280px;
      font-size: 0.9rem;
      line-height: 1.45;
    }

    .template-notice-actions {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .onboarding-field {
      display: block;
      width: 100%;
      margin-bottom: 12px;
    }

    .onboarding-actions {
      display: flex;
      flex: 0 0 auto;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: 12px;
      padding: 16px 32px 24px;
      border-top: 1px solid #e2e8f0;
      background: #fff;
    }

    /* Responsive adjustments */
    @media (max-width: 768px) {
      .decision-list-container {
        padding: 16px;
      }

      .decisions-grid {
        grid-template-columns: 1fr;
      }
    }
  `]
})
export class DecisionListComponent implements OnInit, OnDestroy {
  @ViewChild('adminOnboardingDialog') adminOnboardingDialog!: TemplateRef<any>;
  @ViewChild('slackWelcomeDialog') slackWelcomeDialog!: TemplateRef<any>;
  @ViewChild('searchInput') searchInput?: ElementRef<HTMLInputElement>;

  /** The statuses a decision can have, in the order of its life; the hints are the segment tooltips. */
  readonly statusOptions = [
    { value: 'proposed', label: 'Proposed', hint: 'Decisions under discussion, awaiting approval' },
    { value: 'accepted', label: 'Accepted', hint: 'Approved decisions that are currently in effect' },
    { value: 'archived', label: 'Archived', hint: 'Decisions that are no longer in use but kept for reference' },
    { value: 'superseded', label: 'Superseded', hint: 'Decisions replaced by a newer decision' }
  ];

  /** On a phone the filters sit behind one button; wider layouts always show them. */
  filtersOpen = false;

  decisions: Decision[] = [];
  filteredDecisions: Decision[] = [];
  isLoading = true;
  searchTerm = '';
  statusFilter = '';
  /** A space's id, "decisions in no space", or null for all. */
  spaceFilter: number | typeof NO_SPACE_FILTER | null = null;
  readonly noSpaceFilter = NO_SPACE_FILTER;
  showMyDecisionsOnly = false;
  spaces: Space[] = [];
  readonly newSpaceNotAllowed = NEW_SPACE_NOT_ALLOWED;
  userDomain = '';
  onboardingDialogRef: MatDialogRef<any> | null = null;
  slackWelcomeDialogRef: MatDialogRef<any> | null = null;
  private refreshSubscription: Subscription | null = null;

  // Optional team profile questions in the onboarding dialog
  readonly teamSizeOptions = TEAM_SIZE_OPTIONS;
  readonly teamFocusMaxLength = TEAM_FOCUS_MAX_LENGTH;
  readonly teamFocusQuestion = TEAM_FOCUS_QUESTION;
  readonly teamFocusPlaceholder = TEAM_FOCUS_PLACEHOLDER;
  onboardingTeamFocus = '';
  onboardingTeamSize: string | null = null;
  showTeamProfileQuestion = true;

  // Decision template: the notice for existing tenants, the optional industry
  // question in the onboarding dialog, and the type shown on each card
  tenantTemplate: TenantDecisionTemplate | null = null;
  templateCatalog: DecisionTemplateCatalog | null = null;
  onboardingIndustry: string | null = null;
  typeFilter: string | null = null;
  readonly noTypeFilter = '__none__';
  typeFilterOptions: string[] = [];

  // The onboarding dialog waits until no other dialog is open
  private onboardingTimer: ReturnType<typeof setTimeout> | null = null;
  private onboardingWaitSubscription: Subscription | null = null;
  private destroyed = false;

  constructor(
    private decisionService: DecisionService,
    public authService: AuthService,
    private spaceService: SpaceService,
    private route: ActivatedRoute,
    private router: Router,
    private http: HttpClient,
    private dialog: MatDialog,
    private templateService: DecisionTemplateService,
    private snackBar: MatSnackBar
  ) {}

  ngOnInit(): void {
    this.loadDecisions();
    this.loadSpaces();
    // Get tenant from route params - this is the reliable source
    this.userDomain = this.route.snapshot.paramMap.get('tenant') || '';
    console.log('[DecisionList] userDomain from route:', this.userDomain);

    // Subscribe to refresh notifications from other components (e.g., navbar)
    this.refreshSubscription = this.decisionService.onRefreshNeeded$.subscribe(() => {
      this.loadDecisions();
    });

    // Check for slack_welcome query param (from Slack OIDC login)
    this.route.queryParams.subscribe(params => {
      if (params['slack_welcome'] === '1') {
        // Clean up the URL by removing the query param
        this.router.navigate([], {
          relativeTo: this.route,
          queryParams: { slack_welcome: null },
          queryParamsHandling: 'merge',
          replaceUrl: true
        });
        // Show welcome modal after a short delay
        setTimeout(() => this.showSlackWelcome(), 300);
      }
    });

    // Check if admin needs to see onboarding modal
    this.checkAdminOnboarding();
    this.loadTenantTemplate();
  }

  /** Nothing on this page depends on it: on failure there is no notice and no industry question. */
  private loadTenantTemplate(): void {
    if (this.authService.isMasterAccount) return;

    this.templateService.getTenantTemplate().subscribe({
      next: (tenantTemplate) => {
        this.tenantTemplate = tenantTemplate;
        if (tenantTemplate.can_manage && !tenantTemplate.template_chosen) {
          this.templateService.getCatalog().subscribe({
            next: (catalog) => { this.templateCatalog = catalog; },
            error: () => {}
          });
        }
      },
      error: () => {}
    });
  }

  private get onboardingPending(): boolean {
    const currentUser = this.authService.currentUser;
    if (!currentUser || currentUser.isMaster) return false;
    const user = currentUser.user as User;
    return !!user && !!user.is_admin && !user.has_seen_admin_onboarding;
  }

  /** One notice for admins of a tenant that has not looked at templates; not on top of the onboarding dialog. */
  get showTemplateNotice(): boolean {
    return !!this.tenantTemplate?.show_notice && !this.onboardingPending;
  }

  get industries(): IndustrySection[] {
    return this.templateCatalog?.industries || [];
  }

  get industryCredit(): string {
    return this.templateCatalog?.industry_credit || '';
  }

  /** The onboarding dialog asks about the industry only while the tenant has chosen nothing. */
  get showTemplateQuestion(): boolean {
    const tenantTemplate = this.tenantTemplate;
    return !!tenantTemplate && tenantTemplate.can_manage && !tenantTemplate.template_chosen &&
      !tenantTemplate.industry && this.industries.length > 0;
  }

  get onboardingSuggestedTemplate(): DecisionTemplate | null {
    const industry = this.industries.find(item => item.code === this.onboardingIndustry);
    if (!industry || !this.templateCatalog) return null;
    return this.templateCatalog.templates.find(item => item.id === industry.suggested_template_id) || null;
  }

  /** "Choose a template" and "Not now" both end the notice for the whole tenant. */
  dismissTemplateNotice(): void {
    if (this.tenantTemplate) {
      this.tenantTemplate = { ...this.tenantTemplate, show_notice: false };
    }
    this.templateService.dismissNotice().subscribe({
      error: (err) => {
        console.error('Failed to dismiss the decision template notice:', err);
      }
    });
  }

  /**
   * Save the optional industry answer with the template it suggests, or, when
   * it was skipped, record that the question was asked so the notice does not
   * follow. Never blocks dismissing.
   */
  private saveOnboardingTemplateChoice(): void {
    if (!this.showTemplateQuestion) return;

    const suggested = this.onboardingSuggestedTemplate;
    const request = this.onboardingIndustry && suggested
      ? this.templateService.updateTenantTemplate({ industry: this.onboardingIndustry, template_id: suggested.id })
      : this.templateService.dismissNotice();
    request.subscribe({
      next: (tenantTemplate) => { this.tenantTemplate = tenantTemplate; },
      error: (err) => {
        console.error('Failed to save the decision template choice:', err);
      }
    });
  }

  ngOnDestroy(): void {
    this.destroyed = true;
    if (this.refreshSubscription) {
      this.refreshSubscription.unsubscribe();
    }
    if (this.onboardingTimer) {
      clearTimeout(this.onboardingTimer);
      this.onboardingTimer = null;
    }
    this.onboardingWaitSubscription?.unsubscribe();
    this.onboardingWaitSubscription = null;
  }

  loadSpaces(): void {
    this.spaceService.getSpaces().subscribe({
      next: (spaces) => {
        this.spaces = spaces;
        // A space that is gone filters nothing
        if (typeof this.spaceFilter === 'number' &&
            !spaces.some(space => space.id === this.spaceFilter)) {
          this.spaceFilter = null;
          this.filterDecisions();
        }
      },
      error: (err) => {
        console.error('Failed to load spaces', err);
      }
    });
  }

  private checkAdminOnboarding(): void {
    const currentUser = this.authService.currentUser;
    if (!currentUser || currentUser.isMaster) return;

    const user = currentUser.user as User;
    if (user && user.is_admin && !user.has_seen_admin_onboarding) {
      // Ask the team profile questions only while the team has not answered them
      this.showTeamProfileQuestion = !user.tenant_info?.team_profile_answered;
      // Small delay to ensure the view is ready
      this.onboardingTimer = setTimeout(() => {
        this.onboardingTimer = null;
        this.showAdminOnboardingWhenIdle();
      }, 500);
    }
  }

  /**
   * Open the onboarding dialog only when no other dialog is open.
   *
   * The dialog used to open half a second after the list loaded, whatever was
   * on screen. Someone who had already started a new decision got it on top of
   * the decision dialog, and it took the keyboard focus away from what they
   * were typing. If any dialog is open it now waits until all are closed.
   */
  private showAdminOnboardingWhenIdle(): void {
    if (this.destroyed || this.onboardingDialogRef) return;

    if (this.dialog.openDialogs.length === 0) {
      this.showAdminOnboarding();
      return;
    }

    this.onboardingWaitSubscription?.unsubscribe();
    this.onboardingWaitSubscription = this.dialog.afterAllClosed.pipe(take(1)).subscribe(() => {
      this.onboardingWaitSubscription = null;
      // Let the closing dialog hand focus back before another one opens
      this.onboardingTimer = setTimeout(() => {
        this.onboardingTimer = null;
        this.showAdminOnboardingWhenIdle();
      }, 300);
    });
  }

  showSlackWelcome(): void {
    this.slackWelcomeDialogRef = this.dialog.open(this.slackWelcomeDialog, {
      width: '480px',
      disableClose: false,
      panelClass: 'slack-welcome-dialog-panel'
    });
  }

  dismissSlackWelcome(): void {
    if (this.slackWelcomeDialogRef) {
      this.slackWelcomeDialogRef.close();
      this.slackWelcomeDialogRef = null;
    }
  }

  showAdminOnboarding(): void {
    this.onboardingDialogRef = this.dialog.open(this.adminOnboardingDialog, {
      width: '520px',
      disableClose: false,
      panelClass: 'admin-onboarding-dialog',
      maxWidth: '95vw',
      maxHeight: '90vh',
      // Focus the dialog itself, not its first field: the questions are optional
      autoFocus: 'dialog'
    });
    this.onboardingDialogRef.afterClosed().subscribe(() => {
      this.onboardingDialogRef = null;
    });
  }

  /**
   * Save the optional team profile answers, if any were given. Never blocks
   * dismissing: a failure is logged and the questions stay available in
   * organisation settings.
   */
  private saveOnboardingTeamProfile(): void {
    if (!this.showTeamProfileQuestion) return;
    const body = teamProfileBody(this.onboardingTeamFocus, this.onboardingTeamSize);
    if (!body) return;

    this.http.put('/api/tenant/team-profile', body).subscribe({
      next: () => {
        const currentUser = this.authService.currentUser;
        if (currentUser && !currentUser.isMaster) {
          const user = currentUser.user as User;
          if (user?.tenant_info) {
            user.tenant_info.team_profile_answered = true;
          }
        }
      },
      error: (err) => {
        console.error('Failed to save team profile:', err);
      }
    });
  }

  dismissOnboarding(): void {
    this.saveOnboardingTeamProfile();
    this.saveOnboardingTemplateChoice();

    // Call API to mark onboarding as seen
    this.http.post('/api/user/dismiss-admin-onboarding', {}).subscribe({
      next: (response: any) => {
        // Update local user state
        const currentUser = this.authService.currentUser;
        if (currentUser && !currentUser.isMaster) {
          const user = currentUser.user as User;
          if (user) {
            user.has_seen_admin_onboarding = true;
          }
        }
      },
      error: (err) => {
        console.error('Failed to dismiss onboarding:', err);
      }
    });

    // Close the dialog
    if (this.onboardingDialogRef) {
      this.onboardingDialogRef.close();
      this.onboardingDialogRef = null;
    }
  }

  loadDecisions(): void {
    this.isLoading = true;
    this.decisionService.getDecisions().subscribe({
      next: (decisions) => {
        this.decisions = decisions;
        this.typeFilterOptions = Array.from(
          new Set(decisions.map(d => d.decision_type).filter((type): type is string => !!type))
        ).sort((a, b) => a.localeCompare(b));
        if (this.typeFilter && this.typeFilter !== this.noTypeFilter && !this.typeFilterOptions.includes(this.typeFilter)) {
          this.typeFilter = null;
        }
        this.filterDecisions();
        this.isLoading = false;
      },
      error: () => {
        this.isLoading = false;
      }
    });
  }

  /**
   * The words a decision is searched by (title, and the two texts without tags), lower case.
   * Worked out once per decision and kept while its stored text is the same, so typing in the
   * search box does not read every decision's text again on each key.
   */
  private searchTextOf(decision: Decision): string {
    const cached = this.searchTextCache.get(decision);
    if (cached && cached.title === decision.title && cached.context === decision.context && cached.decision === decision.decision) {
      return cached.text;
    }
    const text = [
      decodeEntities(decision.title),
      decisionTextPlain(decision.context),
      decisionTextPlain(decision.decision)
    ].join('\n').toLowerCase();
    this.searchTextCache.set(decision, { title: decision.title, context: decision.context, decision: decision.decision, text });
    return text;
  }

  private readonly searchTextCache = new WeakMap<Decision, { title: string; context: string; decision: string; text: string }>();

  filterDecisions(): void {
    const currentUserId = this.authService.currentUser?.user?.id;

    this.filteredDecisions = this.decisions.filter(d => {
      // Search the text as people read it ("R&D", not the stored "R&amp;D")
      const term = this.searchTerm.toLowerCase();
      const matchesSearch = !this.searchTerm || this.searchTextOf(d).includes(term);

      const matchesStatus = !this.statusFilter || d.status === this.statusFilter;

      // A decision in several spaces matches each of them; the default space is a space like the others
      const decisionSpaces = d.spaces || [];
      const matchesSpace = this.spaceFilter === null ||
        (this.spaceFilter === this.noSpaceFilter
          ? decisionSpaces.length === 0
          : decisionSpaces.some(s => s.id === this.spaceFilter));

      const matchesMyDecisions = !this.showMyDecisionsOnly ||
        (d.created_by && d.created_by.id === currentUserId);

      const matchesType = this.typeFilter === null ||
        (this.typeFilter === this.noTypeFilter ? !d.decision_type : d.decision_type === this.typeFilter);

      return matchesSearch && matchesStatus && matchesSpace && matchesMyDecisions && matchesType;
    });
  }

  toggleMyDecisions(): void {
    this.showMyDecisionsOnly = !this.showMyDecisionsOnly;
    this.filterDecisions();
  }

  filterByStatus(status: string): void {
    this.statusFilter = status;
    this.filterDecisions();
  }

  getInfraIcon(type: string): string {
    const icons: Record<string, string> = {
      'application': 'apps',
      'network': 'router',
      'database': 'storage',
      'server': 'dns',
      'service': 'settings_ethernet',
      'api': 'api',
      'storage': 'cloud_queue',
      'cloud': 'cloud',
      'container': 'view_in_ar',
      'other': 'category'
    };
    return icons[type] || 'category';
  }

  getStatusIcon(status: string): string {
    const icons: Record<string, string> = {
      'proposed': 'schedule',
      'accepted': 'check_circle',
      'archived': 'archive',
      'superseded': 'swap_horiz'
    };
    return icons[status] || 'help';
  }

  /** Card dates leave out the year when it is this year; the full date is in the tooltip. */
  cardDateFormat(value: string | null | undefined): string {
    if (!value) return 'MMM d, y';
    return new Date(value).getFullYear() === new Date().getFullYear() ? 'MMM d' : 'MMM d, y';
  }

    clearFilters(): void {
    this.searchTerm = '';
    this.statusFilter = '';
    this.spaceFilter = null;
    this.typeFilter = null;
    this.showMyDecisionsOnly = false;
    this.filterDecisions();
  }

  setTypeFilter(type: string | null): void {
    this.typeFilter = type;
    this.filterDecisions();
  }

  setSpaceFilter(spaceId: number | typeof NO_SPACE_FILTER | null): void {
    this.spaceFilter = spaceId;
    this.filterDecisions();
  }

  /**
   * The Space menu is there for everyone in an organisation, also with only
   * the default space, so that "New space…" can be found. The master account
   * has no organisation and no spaces.
   */
  get showSpaceFilter(): boolean {
    return !this.authService.isMasterAccount && this.spaces.length > 0;
  }

  /**
   * "New space…" in the Space menu: create it, then show the list filtered to
   * it. Focus goes back to the Space button when the dialog closes.
   */
  openNewSpace(returnFocusTo?: HTMLElement): void {
    if (!this.authService.canCreateSpaces) return;
    openNewSpaceDialog(this.dialog, returnFocusTo ? () => returnFocusTo.focus() : undefined).subscribe(space => {
      if (!space) return;
      // The space the server returned is used at once; the reload only refreshes the rest
      this.spaces = withNewSpace(this.spaces, space);
      this.setSpaceFilter(space.id);
      this.loadSpaces();
      this.snackBar.open('Space created', 'Close', { duration: 3000 });
    });
  }

  /**
   * The space the list is filtered to when it is the only thing narrowing the
   * list and nothing is in it: the empty state then says how to fill it.
   */
  get emptySpace(): Space | null {
    if (typeof this.spaceFilter !== 'number' || this.searchTerm || this.statusFilter ||
        this.typeFilter !== null || this.showMyDecisionsOnly || this.filteredDecisions.length > 0) {
      return null;
    }
    return this.spaces.find(space => space.id === this.spaceFilter) || null;
  }

  /** Clear the search; Escape in a search that is already empty does nothing here. */
  clearSearch(event?: Event): void {
    if (!this.searchTerm) return;
    event?.preventDefault();
    this.searchTerm = '';
    this.filterDecisions();
    this.searchInput?.nativeElement.focus();
  }

  /** "/" moves to the search, as in most list tools, unless the person is typing or a dialog is open. */
  @HostListener('document:keydown', ['$event'])
  onDocumentKeydown(event: KeyboardEvent): void {
    if (event.key !== '/' || event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target as HTMLElement | null;
    if (target && (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))) return;
    if (this.dialog.openDialogs.length > 0 || !this.searchInput) return;
    event.preventDefault();
    this.searchInput.nativeElement.focus();
  }

  /** The page title: the organisation's name, which the list did not show before; its domain when it has none. */
  get organisationName(): string {
    const user = this.authService.currentUser?.user as User | null | undefined;
    const tenant = user?.tenant_info;
    if (tenant?.name && (!this.userDomain || tenant.domain === this.userDomain)) {
      return tenant.name;
    }
    return this.userDomain || 'Decisions';
  }

  get typeFilterLabel(): string {
    if (this.typeFilter === null) return 'All';
    return this.typeFilter === this.noTypeFilter ? 'No type' : this.typeFilter;
  }

  get spaceFilterLabel(): string {
    if (this.spaceFilter === null) return 'All';
    if (this.spaceFilter === this.noSpaceFilter) return 'No space';
    return this.spaces.find(space => space.id === this.spaceFilter)?.name || 'All';
  }

  /** Filters other than the search, for the count on the phone's Filters button. */
  get activeFilterCount(): number {
    return [!!this.statusFilter, this.showMyDecisionsOnly, this.typeFilter !== null, this.spaceFilter !== null]
      .filter(Boolean).length;
  }

  /** The no-results message echoes the search, so the person can see what to change. */
  get emptyFilteredMessage(): string {
    const others = this.activeFilterCount > 0;
    if (this.searchTerm) {
      return others
        ? `Nothing matches “${this.searchTerm}” with the filters you chose.`
        : `Nothing matches “${this.searchTerm}”. The search looks in titles, context and decision text.`;
    }
    return 'No decisions match the filters you chose.';
  }

  hasActiveFilters(): boolean {
    return !!this.searchTerm || !!this.statusFilter || this.spaceFilter !== null ||
      this.typeFilter !== null || this.showMyDecisionsOnly;
  }
}
