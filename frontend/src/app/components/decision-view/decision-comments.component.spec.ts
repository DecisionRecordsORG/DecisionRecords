import { ComponentFixture, TestBed, fakeAsync, flush, tick } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { HttpErrorResponse } from '@angular/common/http';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of, throwError, Subject } from 'rxjs';

import {
  COMMENT_COUNTER_FROM, COMMENT_MAX_LENGTH, DecisionCommentsComponent, commentChannelText, commentLength
} from './decision-comments.component';
import { DecisionService } from '../../services/decision.service';
import { DecisionComment } from '../../models/decision.model';
import { ConfirmDialogComponent } from '../shared/confirm-dialog.component';

describe('DecisionCommentsComponent', () => {
  let fixture: ComponentFixture<DecisionCommentsComponent>;
  let component: DecisionCommentsComponent;
  let decisionService: jasmine.SpyObj<DecisionService>;
  let dialogResult: boolean;
  let dialogOpen: jasmine.Spy;
  let snackOpen: jasmine.Spy;

  function comment(overrides: Partial<DecisionComment> = {}): DecisionComment {
    return {
      id: 1,
      decision_id: 56,
      body: 'Looks right to me.',
      author: 'Rosa Lindqvist',
      user_id: 7,
      channel: 'web',
      created_at: '2026-12-03T09:30:00Z',
      can_delete: false,
      ...overrides
    };
  }

  function render(comments: DecisionComment[] = [], inputs: Partial<DecisionCommentsComponent> = {}): HTMLElement {
    fixture = TestBed.createComponent(DecisionCommentsComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('decisionId', 56);
    fixture.componentRef.setInput('comments', comments);
    fixture.componentRef.setInput('ownUserId', inputs.ownUserId ?? 3);
    if (inputs.readOnly !== undefined) {
      fixture.componentRef.setInput('readOnly', inputs.readOnly);
    }
    dialogOpen = spyOn((component as any).dialog as MatDialog, 'open').and.callFake(
      () => ({ afterClosed: () => of(dialogResult) }) as any);
    snackOpen = spyOn((component as any).snackBar as MatSnackBar, 'open');
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  function byTestId(root: ParentNode, id: string): HTMLElement | null {
    return root.querySelector(`[data-testid="${id}"]`);
  }

  function all(root: ParentNode, id: string): HTMLElement[] {
    return Array.from(root.querySelectorAll(`[data-testid="${id}"]`));
  }

  function text(element: Element | null): string {
    return (element?.textContent || '').replace(/\s+/g, ' ').trim();
  }

  function type(root: HTMLElement, value: string): HTMLTextAreaElement {
    const input = byTestId(root, 'comment-input') as HTMLTextAreaElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    return input;
  }

  function submit(root: HTMLElement): void {
    (byTestId(root, 'comment-submit') as HTMLButtonElement).click();
    fixture.detectChanges();
  }

  beforeEach(async () => {
    decisionService = jasmine.createSpyObj<DecisionService>('DecisionService', ['addComment', 'deleteComment']);
    dialogResult = true;
    await TestBed.configureTestingModule({
      imports: [DecisionCommentsComponent, NoopAnimationsModule],
      providers: [{ provide: DecisionService, useValue: decisionService }]
    }).compileComponents();
  });

  it('says there are no comments yet in one quiet line, with no count', () => {
    const root = render([]);
    expect(text(byTestId(root, 'comments-empty'))).toBe('No comments yet.');
    expect(byTestId(root, 'comments-count')).toBeNull();
    expect(text(root.querySelector('h2'))).toBe('Comments');
    expect(all(root, 'comment').length).toBe(0);
  });

  it('lists comments in the order given (oldest first) with author, date and text', () => {
    const root = render([
      comment({ id: 1, author: 'Rosa Lindqvist', body: 'First' }),
      comment({ id: 2, author: 'Tomás Reyes', body: 'Second', created_at: '2026-12-04T10:00:00Z' })
    ]);
    const items = all(root, 'comment');
    expect(items.length).toBe(2);
    expect(text(byTestId(items[0], 'comment-author'))).toBe('Rosa Lindqvist');
    expect(text(byTestId(items[0], 'comment-date'))).toBe('3 December 2026');
    expect(byTestId(items[0], 'comment-date')!.getAttribute('datetime')).toBe('2026-12-03T09:30:00Z');
    expect(text(byTestId(items[1], 'comment-text'))).toBe('Second');
    expect(text(byTestId(root, 'comments-count'))).toBe('2');
    expect(byTestId(root, 'comments-count')!.getAttribute('aria-hidden')).toBe('true');
    // Read as "Comments, 2": the visible number is hidden from screen readers, the text is not
    const heard = root.querySelector('h2')!.cloneNode(true) as HTMLElement;
    heard.querySelectorAll('[aria-hidden="true"]').forEach((element) => element.remove());
    expect(text(heard)).toBe('Comments, 2');
    expect(byTestId(root, 'comments-empty')).toBeNull();
  });

  it('keeps line breaks and shows escaped text as text', () => {
    const root = render([comment({ body: 'Line one\nR&amp;D says 5 &lt; 6 &lt;b&gt;bold&lt;/b&gt;' })]);
    const body = byTestId(root, 'comment-text')!;
    expect(body.innerHTML).toBe('<p>Line one<br>R&amp;D says 5 &lt; 6 &lt;b&gt;bold&lt;/b&gt;</p>');
    expect(body.textContent).toBe('Line oneR&D says 5 < 6 <b>bold</b>');
    expect(body.querySelector('b')).toBeNull();
  });

  it('shows stored formatting as formatting: bold, a list and a link', () => {
    const root = render([comment({
      body: 'Agreed, <b>with one change</b>:\n<ul><li>night team first</li><li>review in March</li></ul>'
        + 'See <a href="https://example.org/rota">the rota</a>.'
    })]);
    const body = byTestId(root, 'comment-text')!;
    expect(body.classList).toContain('decision-text');
    expect(text(body.querySelector('b'))).toBe('with one change');
    expect(Array.from(body.querySelectorAll('ul > li')).map((li) => text(li))).toEqual(['night team first', 'review in March']);
    const link = body.querySelector('a')!;
    expect(link.getAttribute('href')).toBe('https://example.org/rota');
    expect(link.getAttribute('rel')).toContain('noopener');
  });

  it('never runs or keeps hostile markup', () => {
    const root = render([comment({
      body: '<a href="javascript:alert(1)">click</a> <img src=x onerror="alert(1)"> '
        + '<b onclick="alert(1)">bold</b> <script>alert(1)</script>&lt;script&gt;'
    })]);
    const body = byTestId(root, 'comment-text')!;
    expect(body.querySelector('script, img, [onclick], [onerror], [href^="javascript"]')).toBeNull();
    expect(body.querySelector('a')).toBeNull();
    expect(text(body.querySelector('b'))).toBe('bold');
    expect(body.textContent).toContain('click');
    expect(body.textContent).toContain('<script>');
  });

  it('names the channel when the comment did not come from the web app', () => {
    const root = render([
      comment({ id: 1, channel: 'web' }),
      comment({ id: 2, channel: 'mcp' }),
      comment({ id: 3, channel: null }),
      comment({ id: 4, channel: 'slack' })
    ]);
    const items = all(root, 'comment');
    expect(byTestId(items[0], 'comment-channel')).toBeNull();
    expect(text(byTestId(items[1], 'comment-channel'))).toBe('via an AI client');
    expect(byTestId(items[2], 'comment-channel')).toBeNull();
    expect(text(byTestId(items[3], 'comment-channel'))).toBe('via Slack');
    expect(commentChannelText('teams')).toBe('via Teams');
  });

  it('offers Delete only where the server allows it, with a label that names the comment', () => {
    const root = render([comment({ id: 1, can_delete: true }), comment({ id: 2, can_delete: false })]);
    const items = all(root, 'comment');
    const button = byTestId(items[0], 'comment-delete')!;
    expect(text(button)).toBe('Delete');
    expect(button.getAttribute('aria-label')).toBe('Delete comment by Rosa Lindqvist, 3 December 2026');
    expect(byTestId(items[1], 'comment-delete')).toBeNull();
  });

  it('has a labelled box and one button', () => {
    const root = render([]);
    const label = root.querySelector('label[for="new-comment"]');
    expect(text(label)).toBe('Add a comment');
    expect(root.querySelector('#new-comment')!.tagName).toBe('TEXTAREA');
    expect(all(root, 'comment-submit').length).toBe(1);
    expect(text(byTestId(root, 'comment-submit'))).toBe('Post comment');
  });

  it('posts a comment, adds it at the end, empties the box, keeps the focus there and announces it', () => {
    const added = comment({ id: 9, body: 'New one', author: 'Me Myself', user_id: 3, can_delete: true });
    decisionService.addComment.and.returnValue(of(added));
    const emitted: DecisionComment[][] = [];
    const root = render([comment({ id: 1 })]);
    component.commentsChange.subscribe((list) => emitted.push(list));

    const input = type(root, '  New one  ');
    submit(root);

    expect(decisionService.addComment).toHaveBeenCalledWith(56, '  New one  ');
    const items = all(root, 'comment');
    expect(items.map((item) => item.getAttribute('data-comment-id'))).toEqual(['1', '9']);
    expect(input.value).toBe('');
    expect(document.activeElement).toBe(input);
    expect(text(byTestId(root, 'comments-announcement'))).toBe('Comment posted.');
    expect(text(byTestId(root, 'comments-count'))).toBe('2');
    expect(emitted.length).toBe(1);
    expect(emitted[0].length).toBe(2);
  });

  it('does not send an empty comment and says why', () => {
    const root = render([]);
    type(root, '   \n ');
    submit(root);
    expect(decisionService.addComment).not.toHaveBeenCalled();
    expect(text(byTestId(root, 'comment-error'))).toBe('Write something before posting the comment.');
    expect(byTestId(root, 'comment-input')!.getAttribute('aria-invalid')).toBe('true');
    expect(byTestId(root, 'comment-input')!.getAttribute('aria-describedby')).toBe('comment-error');
  });

  it('shows the counter only near the limit, and refuses text over it before sending', () => {
    const root = render([]);
    type(root, 'a'.repeat(COMMENT_COUNTER_FROM - 1));
    expect(byTestId(root, 'comment-counter')).toBeNull();

    type(root, 'a'.repeat(COMMENT_MAX_LENGTH - 1));
    expect(text(byTestId(root, 'comment-counter'))).toBe('1 character left');

    type(root, 'a'.repeat(COMMENT_MAX_LENGTH + 12));
    expect(text(byTestId(root, 'comment-counter'))).toBe('12 characters too many');
    submit(root);
    expect(decisionService.addComment).not.toHaveBeenCalled();
    expect(text(byTestId(root, 'comment-error'))).toContain('up to 10,000 characters');
  });

  it('counts characters as the server does: code points, one per line ending, ends trimmed', () => {
    expect(commentLength('  héllo  ')).toBe(5);
    expect(commentLength('👍🏽 ok')).toBe(5, 'an emoji with a skin tone is two code points, as in Python');
    expect(commentLength('a\r\nb\rc')).toBe(5);
    const root = render([]);
    // 9,999 emoji are 9,999 code points (19,998 UTF-16 units): under the limit, one left
    type(root, '😀'.repeat(COMMENT_MAX_LENGTH - 1));
    expect(text(byTestId(root, 'comment-counter'))).toBe('1 character left');
    type(root, '😀'.repeat(COMMENT_MAX_LENGTH + 1));
    expect(text(byTestId(root, 'comment-counter'))).toBe('1 character too many');
  });

  it('shows the server refusal under the box and keeps the text', () => {
    decisionService.addComment.and.returnValue(throwError(() => new HttpErrorResponse({
      status: 400, error: { error: 'A comment can be up to 10,000 characters; this one has 10,001.', code: 'comment_too_long' }
    })));
    const root = render([]);
    const input = type(root, 'Something');
    submit(root);
    expect(text(byTestId(root, 'comment-error'))).toBe('A comment can be up to 10,000 characters; this one has 10,001.');
    expect(input.value).toBe('Something');
    expect(text(byTestId(root, 'comment-submit'))).toBe('Post comment');
  });

  it('says so when the decision is gone', () => {
    decisionService.addComment.and.returnValue(throwError(() => new HttpErrorResponse({ status: 404 })));
    const root = render([]);
    type(root, 'Something');
    submit(root);
    expect(text(byTestId(root, 'comment-error'))).toContain('This decision is no longer there');
  });

  it('cannot post twice while one is on its way', () => {
    const pending = new Subject<DecisionComment>();
    decisionService.addComment.and.returnValue(pending.asObservable());
    const root = render([]);
    type(root, 'Once');
    submit(root);
    expect((byTestId(root, 'comment-submit') as HTMLButtonElement).disabled).toBeTrue();
    expect(text(byTestId(root, 'comment-submit'))).toBe('Posting…');
    component.post();
    expect(decisionService.addComment).toHaveBeenCalledTimes(1);
  });

  it('asks before deleting your own comment, then removes it and moves the focus to the heading', fakeAsync(() => {
    decisionService.deleteComment.and.returnValue(of({ message: 'Comment deleted' }));
    const root = render([comment({ id: 1, user_id: 3, can_delete: true }), comment({ id: 2 })]);
    byTestId(root, 'comment-delete')!.click();
    tick();
    fixture.detectChanges();
    flush();

    expect(dialogOpen).toHaveBeenCalledWith(ConfirmDialogComponent, jasmine.anything());
    const data = dialogOpen.calls.mostRecent().args[1].data;
    expect(data.title).toBe('Delete this comment?');
    expect(data.message).toContain('Your comment will be removed');
    expect(data.confirmText).toBe('Delete comment');
    expect(decisionService.deleteComment).toHaveBeenCalledWith(56, 1);
    expect(all(root, 'comment').map((item) => item.getAttribute('data-comment-id'))).toEqual(['2']);
    expect(text(byTestId(root, 'comments-announcement'))).toBe('Comment deleted.');
    expect(document.activeElement).toBe(root.querySelector('h2'));
  }));

  it("names the author and the audit log when deleting someone else's comment", () => {
    dialogResult = false;
    const root = render([comment({ id: 1, user_id: 7, can_delete: true })]);
    byTestId(root, 'comment-delete')!.click();
    const data = dialogOpen.calls.mostRecent().args[1].data;
    expect(data.message).toContain("Rosa Lindqvist's comment will be removed");
    expect(data.message).toContain('audit log');
    expect(decisionService.deleteComment).not.toHaveBeenCalled();
    expect(all(root, 'comment').length).toBe(1);
  });

  it('shows the server refusal of a delete in a message and keeps the comment', () => {
    decisionService.deleteComment.and.returnValue(throwError(() => new HttpErrorResponse({
      status: 403, error: { error: 'Only the person who wrote a comment, or an admin or steward, can delete it.' }
    })));
    const root = render([comment({ id: 1, can_delete: true })]);
    byTestId(root, 'comment-delete')!.click();
    fixture.detectChanges();
    expect(snackOpen).toHaveBeenCalledWith(
      'Only the person who wrote a comment, or an admin or steward, can delete it.', 'Close', jasmine.anything());
    expect(all(root, 'comment').length).toBe(1);
  });

  it('a comment already deleted elsewhere leaves the list', () => {
    decisionService.deleteComment.and.returnValue(throwError(() => new HttpErrorResponse({ status: 404 })));
    const root = render([comment({ id: 1, can_delete: true })]);
    byTestId(root, 'comment-delete')!.click();
    fixture.detectChanges();
    expect(snackOpen).toHaveBeenCalledWith('That comment had already been deleted.', 'Close', jasmine.anything());
    expect(all(root, 'comment').length).toBe(0);
  });

  it('read only: no box and no Delete', () => {
    const root = render([comment({ can_delete: true })], { readOnly: true });
    expect(byTestId(root, 'comment-form')).toBeNull();
    expect(byTestId(root, 'comment-delete')).toBeNull();
  });

  it('another decision on the same page starts with an empty box', () => {
    const root = render([comment()]);
    type(root, 'Draft for 56');
    fixture.componentRef.setInput('decisionId', 57);
    fixture.componentRef.setInput('comments', []);
    fixture.detectChanges();
    expect((byTestId(root, 'comment-input') as HTMLTextAreaElement).value).toBe('');
    expect(text(byTestId(root, 'comments-empty'))).toBe('No comments yet.');
  });
});
