import { Injectable } from '@angular/core';

/**
 * A message for the decision page to show once it opens, such as "Changes saved".
 *
 * The form returns to the decision page with Location.back() when it was opened from
 * there, so the history stays list → page; back() carries no navigation state, so the
 * message waits here instead. It is kept for one decision and read at most once.
 */
@Injectable({ providedIn: 'root' })
export class DecisionPageMessageService {
  private pending: { decisionId: number; message: string } | null = null;

  /** Leave `message` for the decision page of `decisionId`. */
  set(decisionId: number, message: string): void {
    this.pending = { decisionId, message };
  }

  /** The message left for this decision, if any; it is cleared either way. */
  take(decisionId: number): string | null {
    const pending = this.pending;
    this.pending = null;
    return pending && pending.decisionId === decisionId ? pending.message : null;
  }
}
