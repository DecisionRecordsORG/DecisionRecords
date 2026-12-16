import { Component, EventEmitter, Input, OnInit, Output } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatIconModule } from '@angular/material/icon';
import { MatRadioModule } from '@angular/material/radio';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { Space, SpaceScope, Subscription } from '../../models/decision.model';
import { AuthService } from '../../services/auth.service';
import { SpaceService } from '../../services/space.service';

/**
 * The "Spaces" part of Notification preferences on the profile page: which
 * spaces the person gets decision emails about.
 *
 * "All spaces" (the default) covers every decision, in spaces added later and
 * in no space at all. "Only the spaces I choose" covers decisions in at least
 * one ticked space. The choice combines with the three switches above it.
 *
 * Saved at once, like the switches, but only a choice the server accepts: a
 * "chosen spaces" choice is saved once at least one space is ticked. The part
 * is hidden when the organisation has only its default space, unless the
 * person has chosen spaces (they would otherwise be left without emails and
 * without a way to see why).
 */
@Component({
  selector: 'app-notification-spaces',
  standalone: true,
  imports: [CommonModule, MatCheckboxModule, MatIconModule, MatRadioModule, MatSnackBarModule],
  template: `
    @if (visible) {
      <div class="divider" aria-hidden="true"></div>
      <fieldset class="spaces-part" data-testid="notify-spaces">
        <legend id="notify-spaces-legend">Spaces</legend>
        <p class="hint" id="notify-spaces-hint">
          Choose the spaces you want to hear about. This applies to all three kinds of email above.
        </p>

        <mat-radio-group class="scope-choice" [value]="scope" (change)="chooseScope($event.value)"
                         aria-labelledby="notify-spaces-legend" aria-describedby="notify-spaces-hint">
          <mat-radio-button value="all" data-testid="notify-spaces-all" [disabled]="saving">
            All spaces
          </mat-radio-button>
          <p class="option-hint">
            Every decision in your organisation, including spaces added later and decisions that are not in a space.
          </p>
          <mat-radio-button value="selected" data-testid="notify-spaces-selected" [disabled]="saving">
            Only the spaces I choose
          </mat-radio-button>
        </mat-radio-group>

        @if (scope === 'selected') {
          @if (spacesGone) {
            <p class="notice" role="status" data-testid="notify-spaces-gone">
              <mat-icon aria-hidden="true">info</mat-icon>
              <span>
                The spaces you chose have been deleted, so you are not getting any emails about decisions at the
                moment. Tick the spaces you want to hear about, or choose all spaces.
              </span>
            </p>
          }

          <div class="space-list" role="group" aria-labelledby="notify-spaces-list-label">
            <p class="list-label" id="notify-spaces-list-label">Spaces to hear about</p>
            @for (space of spaces; track space.id) {
              <mat-checkbox [checked]="isChosen(space.id)" [disabled]="saving"
                            (change)="toggleSpace(space.id, $event.checked)"
                            [attr.data-testid]="'notify-space-' + space.id">
                {{ space.name }}
              </mat-checkbox>
            }
          </div>

          @if (chosen.size === 0 && !spacesGone) {
            <p class="hint" role="status" data-testid="notify-spaces-none">
              Tick at least one space to save this choice. Until you do, your emails stay as they were.
            </p>
          }
        }
      </fieldset>
    }
  `,
  styles: [`
    :host {
      display: block;
    }
    .spaces-part {
      border: none;
      margin: 0;
      padding: 0;
      min-width: 0;
    }
    .divider {
      border-top: 1px solid rgba(0, 0, 0, 0.12);
      margin: 8px 0 16px 0;
    }
    legend {
      padding: 0;
      font-size: 16px;
      font-weight: 500;
      color: inherit;
    }
    .hint, .option-hint {
      margin: 4px 0 8px 0;
      font-size: 14px;
      color: #5f6368;
    }
    .option-hint {
      margin: 0 0 8px 40px;
      font-size: 13px;
    }
    .scope-choice {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
    }
    .space-list {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      margin: 8px 0 0 32px;
    }
    .list-label {
      margin: 0 0 4px 0;
      font-size: 14px;
      font-weight: 500;
    }
    .notice {
      display: flex;
      gap: 8px;
      align-items: flex-start;
      margin: 8px 0 0 32px;
      padding: 12px;
      border-radius: 8px;
      background: #fff8e1;
      border: 1px solid #ffe082;
      font-size: 14px;
      color: #3c3c3c;
    }
    .notice mat-icon {
      flex: none;
      color: #b26a00;
    }
    @media (max-width: 600px) {
      .option-hint, .space-list, .notice {
        margin-left: 0;
      }
    }
  `]
})
export class NotificationSpacesComponent implements OnInit {
  /** Emitted with the saved preferences after the server accepted a change. */
  @Output() saved = new EventEmitter<Subscription>();

  spaces: Space[] = [];
  spacesLoaded = false;
  scope: SpaceScope = 'all';
  chosen = new Set<number>();
  spacesGone = false;
  saving = false;

  /** The choice as the server last reported it, to go back to when a save fails. */
  private savedScope: SpaceScope = 'all';
  private savedIds: number[] = [];

  constructor(
    private spaceService: SpaceService,
    private authService: AuthService,
    private snackBar: MatSnackBar
  ) {}

  @Input() set subscription(value: Subscription | null) {
    if (!value) {
      return;
    }
    this.savedScope = value.space_scope === 'selected' ? 'selected' : 'all';
    this.savedIds = [...(value.space_ids || [])];
    this.spacesGone = !!value.spaces_no_longer_exist;
    this.resetToSaved();
  }

  ngOnInit(): void {
    this.spaceService.getSpaces().subscribe({
      next: (spaces) => {
        this.spaces = spaces;
        this.spacesLoaded = true;
      },
      error: () => {
        this.spacesLoaded = true;
      }
    });
  }

  /** Shown when there is a choice to make, or when the person has already made one. */
  get visible(): boolean {
    return this.spacesLoaded && (this.spaces.length > 1 || this.savedScope === 'selected');
  }

  isChosen(spaceId: number): boolean {
    return this.chosen.has(spaceId);
  }

  chooseScope(scope: SpaceScope): void {
    this.scope = scope;
    if (scope === 'all') {
      this.save({ space_scope: 'all' });
    } else if (this.chosen.size > 0) {
      this.save({ space_scope: 'selected', space_ids: [...this.chosen] });
    }
  }

  toggleSpace(spaceId: number, checked: boolean): void {
    const next = new Set(this.chosen);
    if (checked) {
      next.add(spaceId);
    } else {
      next.delete(spaceId);
    }
    this.chosen = next;
    if (next.size > 0) {
      this.save({ space_scope: 'selected', space_ids: [...next] });
    }
  }

  private resetToSaved(): void {
    this.scope = this.savedScope;
    this.chosen = new Set(this.savedIds);
  }

  private save(change: Partial<Subscription>): void {
    this.saving = true;
    this.authService.updateSubscription(change).subscribe({
      next: (subscription) => {
        this.saving = false;
        this.subscription = subscription;
        this.saved.emit(subscription);
        this.snackBar.open('Preferences saved', 'Close', { duration: 2000 });
      },
      error: (error) => {
        this.saving = false;
        this.resetToSaved();
        const message = error?.error?.error || 'Failed to save preferences';
        this.snackBar.open(message, 'Close', { duration: 4000 });
      }
    });
  }
}
