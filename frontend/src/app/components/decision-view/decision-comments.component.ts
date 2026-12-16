import {
  Component, ElementRef, EventEmitter, Input, OnChanges, Output, SimpleChanges, ViewChild
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog, MatDialogModule } from '@angular/material/dialog';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { TextFieldModule } from '@angular/cdk/text-field';
import { DecisionService } from '../../services/decision.service';
import { CommentChannel, DecisionComment } from '../../models/decision.model';
import { ConfirmDialogComponent } from '../shared/confirm-dialog.component';
import { DecodeEntitiesPipe, decodeEntities } from '../shared/decode-entities';
import { DecisionTextPipe } from '../shared/decision-text';
import { channelText } from '../shared/decision-status';

/** The server's limit (decision_comments.MAX_LENGTH), counted on what was written. */
export const COMMENT_MAX_LENGTH = 10000;
/** The counter appears from here on: it is noise for an ordinary comment. */
export const COMMENT_COUNTER_FROM = 9000;

const EMPTY_MESSAGE = 'Write something before posting the comment.';

/** "via an AI client" and the like, worded as the history says it; nothing for the web app or an older comment. */
export function commentChannelText(channel: CommentChannel | null | undefined): string {
  return channelText(channel);
}

/** Characters as the server counts them: code points, line endings as one, ends trimmed. */
export function commentLength(text: string): number {
  return [...text.replace(/\r\n?/g, '\n').trim()].length;
}

/**
 * Comments on the decision page, under the three text sections: oldest first, each with its
 * author, date, the channel when it was not the web app, and the text with its line breaks.
 * Anyone who can open the decision may comment; the author, and admins and stewards, may delete
 * (the server says which in `can_delete`). Comments cannot be edited.
 */
@Component({
  selector: 'app-decision-comments',
  standalone: true,
  imports: [CommonModule, MatButtonModule, MatDialogModule, MatSnackBarModule, TextFieldModule,
            DecodeEntitiesPipe, DecisionTextPipe],
  template: `
    <section class="comments" aria-labelledby="comments-heading" data-testid="decision-comments">
      <!-- Read as "Comments, 5": the visible number is hidden from screen readers, the text is not -->
      <h2 class="comments-heading" id="comments-heading" tabindex="-1" #heading>Comments@if (list.length > 0) {<span class="visually-hidden">, {{ list.length }}</span><span class="count" data-testid="comments-count" aria-hidden="true">{{ list.length }}</span>}</h2>

      @if (list.length === 0) {
        <p class="comments-empty" data-testid="comments-empty">No comments yet.</p>
      } @else {
        <ol class="comment-list">
          @for (comment of list; track comment.id) {
            <li class="comment" data-testid="comment" [attr.data-comment-id]="comment.id">
              <div class="comment-meta">
                <span class="comment-facts-clip"><span class="comment-facts">
                  <span class="comment-author" data-testid="comment-author">{{ comment.author | decodeEntities }}</span>
                  <time class="comment-date" data-testid="comment-date" [attr.datetime]="comment.created_at"
                        [attr.title]="comment.created_at | date:'d MMMM y, HH:mm'">{{ comment.created_at | date:'d MMMM y' }}</time>
                  @if (channelText(comment); as via) {
                    <span class="comment-channel" data-testid="comment-channel">{{ via }}</span>
                  }
                </span></span>
                @if (comment.can_delete && !readOnly) {
                  <button mat-button type="button" class="comment-delete" data-testid="comment-delete"
                          [disabled]="deletingId === comment.id"
                          [attr.aria-label]="'Delete comment by ' + decode(comment.author) + ', ' + (comment.created_at | date:'d MMMM y')"
                          (click)="confirmDelete(comment)">Delete</button>
                }
              </div>
              <!-- Stored formatting shown as formatting: the decision page's renderer, bound through
                   Angular's own sanitiser (never bypassSecurityTrust*); compact styles in styles.scss -->
              <div class="comment-text decision-text" data-testid="comment-text" [innerHTML]="comment.body | decisionText"></div>
            </li>
          }
        </ol>
      }

      @if (!readOnly) {
        <form class="comment-form" (submit)="$event.preventDefault(); post()" novalidate data-testid="comment-form">
          <label class="comment-label" for="new-comment">Add a comment</label>
          <textarea id="new-comment" name="body" class="comment-input" data-testid="comment-input" #input
                    cdkTextareaAutosize cdkAutosizeMinRows="3" cdkAutosizeMaxRows="16"
                    [value]="draft" (input)="onInput($event)"
                    [attr.aria-invalid]="error ? 'true' : null"
                    [attr.aria-describedby]="describedBy"></textarea>
          @if (showCounter) {
            <p class="comment-counter" id="comment-counter" data-testid="comment-counter"
               [class.over]="remaining < 0">
              @if (remaining >= 0) {
                {{ remaining | number }} {{ remaining === 1 ? 'character' : 'characters' }} left
              } @else {
                {{ -remaining | number }} {{ remaining === -1 ? 'character' : 'characters' }} too many
              }
            </p>
          }
          @if (error) {
            <p class="comment-error" id="comment-error" role="alert" data-testid="comment-error">{{ error }}</p>
          }
          <div class="comment-actions">
            <button mat-flat-button color="primary" type="submit" class="comment-submit" data-testid="comment-submit"
                    [disabled]="posting">
              {{ posting ? 'Posting…' : 'Post comment' }}
            </button>
          </div>
        </form>
      }

      <p class="visually-hidden" aria-live="polite" data-testid="comments-announcement">{{ announcement }}</p>
    </section>
  `,
  styles: [`
    :host { display: block; }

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

    .comments {
      margin-top: 48px;
      padding-top: 28px;
      border-top: 1px solid var(--page-rule, #e3e6ea);
    }

    .comments-heading {
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 0 0 16px;
      font-size: 19px;
      line-height: 1.3;
      font-weight: 600;
      letter-spacing: -0.005em;
      outline: none;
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
      color: var(--page-ink-secondary, #5f6368);
    }

    .comments-empty {
      margin: 0 0 20px;
      font-size: 15px;
      color: var(--page-ink-secondary, #5f6368);
    }

    .comment-list {
      list-style: none;
      margin: 0 0 24px;
      padding: 0;
    }

    .comment {
      padding: 14px 0;
      border-bottom: 1px solid #eef0f3;
    }

    .comment:first-child { padding-top: 0; }

    .comment-meta {
      display: flex;
      align-items: flex-start;
      gap: 12px;
      font-size: 14px;
      line-height: 20px;
    }

    /*
     * Author, date and channel wrap as needed. Every item has the same left margin and the
     * row is pulled back by it inside a clipping box, so an item that starts a line starts at
     * the edge; the dot before the channel sits in that margin, so on a new line it falls
     * outside the box, is clipped away and never starts the line on its own.
     */
    .comment-facts-clip {
      flex: 1 1 auto;
      min-width: 0;
      overflow: hidden;
      padding: 6px 0;
    }

    .comment-facts {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      row-gap: 2px;
      margin-left: -18px;
    }

    .comment-facts > * { margin-left: 18px; }
    .comment-author { font-weight: 600; overflow-wrap: anywhere; min-width: 0; }
    .comment-date, .comment-channel { color: var(--page-ink-secondary, #5f6368); }
    .comment-channel { position: relative; }
    .comment-channel::before {
      content: '·' / '';
      position: absolute;
      left: -11px;
    }

    .comment-delete {
      flex: 0 0 auto;
      height: 32px;
      min-width: 0;
      padding: 0 10px;
      margin-right: -10px;
      color: var(--page-ink-secondary, #5f6368);
      font-size: 13px;
      letter-spacing: normal;
    }

    .comment-delete:hover, .comment-delete:focus-visible { color: #b3261e; }

    .comment-text {
      margin: 4px 0 0;
      font-size: 15px;
      line-height: 1.6;
    }

    .comment-form { display: flex; flex-direction: column; }

    .comment-label {
      margin-bottom: 6px;
      font-size: 14px;
      font-weight: 600;
    }

    .comment-input {
      box-sizing: border-box;
      width: 100%;
      padding: 10px 12px;
      border: 1px solid #c4c9d0;
      border-radius: 8px;
      background: #fff;
      color: inherit;
      font: inherit;
      font-size: 15px;
      line-height: 1.5;
      resize: vertical;
    }

    .comment-input:focus {
      outline: 2px solid var(--page-focus, #3f51b5);
      outline-offset: 0;
      border-color: transparent;
    }

    .comment-input[aria-invalid='true'] { border-color: #b3261e; }

    .comment-counter, .comment-error {
      margin: 6px 0 0;
      font-size: 13px;
      line-height: 1.4;
      color: var(--page-ink-secondary, #5f6368);
    }

    .comment-counter.over, .comment-error { color: #b3261e; }

    .comment-actions { margin-top: 12px; }
    .comment-submit { height: var(--page-action-height, 40px); }

    @media (pointer: coarse) {
      .comment-delete { height: 44px; min-width: 64px; }
      .comment-facts-clip { padding: 12px 0; }
    }

    @media (max-width: 600px) {
      .comments { margin-top: 36px; padding-top: 24px; }
      .comments-heading { font-size: 18px; }
      .comment-submit { width: 100%; }
    }
  `]
})
export class DecisionCommentsComponent implements OnChanges {
  @Input({ required: true }) decisionId!: number;
  @Input() comments: DecisionComment[] | null | undefined = [];
  /** A super admin can read but not comment (the page is not offered to them; kept as a guard). */
  @Input() readOnly = false;
  /** The signed-in person's user id. */
  @Input() ownUserId: number | null = null;
  /** The list after a comment was added or deleted, for the page to keep. */
  @Output() commentsChange = new EventEmitter<DecisionComment[]>();

  @ViewChild('heading') private heading?: ElementRef<HTMLElement>;
  @ViewChild('input') private input?: ElementRef<HTMLTextAreaElement>;

  list: DecisionComment[] = [];
  draft = '';
  error = '';
  posting = false;
  deletingId: number | null = null;
  announcement = '';

  readonly decode = decodeEntities;

  constructor(
    private decisionService: DecisionService,
    private dialog: MatDialog,
    private snackBar: MatSnackBar
  ) {}

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['decisionId'] && !changes['decisionId'].firstChange &&
        changes['decisionId'].previousValue !== changes['decisionId'].currentValue) {
      // Another decision on the same page: its own comments, an empty box
      this.draft = '';
      this.error = '';
      this.announcement = '';
    }
    if (changes['comments']) {
      this.list = [...(this.comments || [])];
    }
  }

  onInput(event: Event): void {
    this.draft = (event.target as HTMLTextAreaElement).value;
    this.error = '';
  }

  channelText(comment: DecisionComment): string {
    return commentChannelText(comment.channel);
  }

  /** What was written, as the server counts it. */
  get length(): number {
    return commentLength(this.draft);
  }

  get remaining(): number {
    return COMMENT_MAX_LENGTH - this.length;
  }

  get showCounter(): boolean {
    return this.length >= COMMENT_COUNTER_FROM;
  }

  get describedBy(): string | null {
    const ids = [this.showCounter ? 'comment-counter' : '', this.error ? 'comment-error' : ''].filter(Boolean);
    return ids.length ? ids.join(' ') : null;
  }

  post(): void {
    if (this.posting || this.readOnly) {
      return;
    }
    if (commentLength(this.draft) === 0) {
      this.error = EMPTY_MESSAGE;
      this.input?.nativeElement.focus();
      return;
    }
    if (this.remaining < 0) {
      this.error = `A comment can be up to ${COMMENT_MAX_LENGTH.toLocaleString('en-GB')} characters. ` +
        'Shorten it before posting.';
      this.input?.nativeElement.focus();
      return;
    }
    const decisionId = this.decisionId;
    this.posting = true;
    this.error = '';
    this.announcement = '';
    this.decisionService.addComment(decisionId, this.draft).subscribe({
      next: (comment) => {
        this.posting = false;
        if (decisionId !== this.decisionId) {
          return;
        }
        this.list = [...this.list, comment];
        this.draft = '';
        this.announcement = 'Comment posted.';
        this.commentsChange.emit(this.list);
        // The box keeps the focus, empty, ready for another comment
        this.input?.nativeElement.focus();
      },
      error: (err: HttpErrorResponse) => {
        this.posting = false;
        this.error = err?.status === 404
          ? 'This decision is no longer there, so the comment was not posted. Reload the page to see the latest.'
          : this.serverMessage(err, 'The comment could not be posted. Try again.');
        this.input?.nativeElement.focus();
      }
    });
  }

  confirmDelete(comment: DecisionComment): void {
    const author = decodeEntities(comment.author);
    const own = this.isOwn(comment);
    this.dialog.open(ConfirmDialogComponent, {
      data: {
        title: 'Delete this comment?',
        message: own
          ? 'Your comment will be removed from this decision for everyone. It cannot be brought back.'
          : `${author}'s comment will be removed from this decision for everyone. It cannot be brought back. ` +
            "Deleting someone else's comment is recorded in the organisation's audit log.",
        confirmText: 'Delete comment',
        cancelText: 'Cancel',
        isDanger: true
      }
    }).afterClosed().subscribe((confirmed) => {
      if (confirmed) {
        this.delete(comment);
      }
    });
  }

  /** Whether the signed-in person wrote it (the dialog then says "Your comment"). */
  private isOwn(comment: DecisionComment): boolean {
    return this.ownUserId !== null && comment.user_id === this.ownUserId;
  }

  private delete(comment: DecisionComment): void {
    const decisionId = this.decisionId;
    this.deletingId = comment.id;
    this.announcement = '';
    this.decisionService.deleteComment(decisionId, comment.id).subscribe({
      next: () => {
        this.deletingId = null;
        if (decisionId !== this.decisionId) {
          return;
        }
        this.list = this.list.filter((item) => item.id !== comment.id);
        this.announcement = 'Comment deleted.';
        this.commentsChange.emit(this.list);
        // The button that had the focus is gone: the section's heading takes it
        setTimeout(() => this.heading?.nativeElement.focus({ preventScroll: true }));
      },
      error: (err: HttpErrorResponse) => {
        this.deletingId = null;
        if (err?.status === 404) {
          // Already deleted (by its author or an admin, in another tab): it is gone either way
          this.list = this.list.filter((item) => item.id !== comment.id);
          this.commentsChange.emit(this.list);
        }
        const message = err?.status === 404
          ? 'That comment had already been deleted.'
          : this.serverMessage(err, 'The comment could not be deleted.');
        this.snackBar.open(message, 'Close', { duration: 6000 });
      }
    });
  }

  private serverMessage(err: HttpErrorResponse, fallback: string): string {
    const reason = err?.error?.error || err?.error?.message;
    return typeof reason === 'string' && reason ? reason : fallback;
  }
}
