import { Pipe, PipeTransform } from '@angular/core';
import { decodeEntities } from './decode-entities';

/**
 * Decision text as the server stores it, and the three ways the app shows it.
 *
 * The server passes the three text fields through bleach, which keeps a few tags
 * (p br b i u strong em ul ol li a code pre; on a only href and title) and escapes
 * every other "<" and "&" ("R&D" is stored as "R&amp;D", a typed "<script>" as
 * "&lt;script&gt;").
 *
 * - decisionTextHtml: the text with those tags as formatting, for the decision page,
 *   history snapshots and wherever the full text is shown. The stored string is read
 *   token by token and the output is built from scratch: only the allowed elements,
 *   no attribute except a checked href on a (http, https or mailto; with rel and
 *   target set here), everything else as escaped text. Entities are decoded exactly
 *   once, so a stored "&lt;b&gt;" is shown as the text "<b>". Bind the result with
 *   [innerHTML] and Angular's own sanitiser, never with bypassSecurityTrust*.
 * - decisionTextPlain: the words without tags, for list cards, previews and search.
 * - storedTextForEditing: the text for the edit form, tags shown as typed text. It
 *   returns to the stored string unchanged when saved (see the function).
 */

const INLINE_TAGS = new Set(['b', 'i', 'u', 'strong', 'em', 'code', 'a']);
const BLOCK_TAGS = new Set(['p', 'ul', 'ol', 'li', 'pre']);
const ALLOWED_TAGS = new Set([...INLINE_TAGS, ...BLOCK_TAGS, 'br']);

/** A tag the server may have kept: <name attrs>, </name>, <br/>. Anything else is text. */
const TAG_PATTERN = /<(\/?)([a-zA-Z][a-zA-Z0-9]*)((?:[\s/][^<>]*)?)>/y;

/** The paragraph the renderer opens itself around loose top-level text. */
const LOOSE_PARAGRAPH = 'p~';
/** A link whose href was refused: its words stay, the element does not. */
const PLAIN_LINK = 'a~';

type Token =
  | { kind: 'text'; text: string }
  | { kind: 'open'; name: string; attrs: string }
  | { kind: 'close'; name: string };

function tokenize(stored: string): Token[] {
  const tokens: Token[] = [];
  let buffer = '';
  let index = 0;
  const flush = () => {
    if (buffer) {
      tokens.push({ kind: 'text', text: decodeEntities(buffer).replace(/\r\n?/g, '\n') });
      buffer = '';
    }
  };
  while (index < stored.length) {
    const lt = stored.indexOf('<', index);
    if (lt < 0) {
      buffer += stored.slice(index);
      break;
    }
    buffer += stored.slice(index, lt);
    TAG_PATTERN.lastIndex = lt;
    const match = TAG_PATTERN.exec(stored);
    const name = match ? match[2].toLowerCase() : '';
    if (match && ALLOWED_TAGS.has(name)) {
      flush();
      tokens.push(match[1] ? { kind: 'close', name } : { kind: 'open', name, attrs: match[3] || '' });
      index = lt + match[0].length;
    } else {
      buffer += '<';
      index = lt + 1;
    }
  }
  flush();
  return tokens;
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** The href of an a tag when it is an http, https or mailto address; otherwise null. */
export function safeHref(attrs: string): string | null {
  const match = /(?:^|[\s/])href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/i.exec(attrs);
  if (!match) {
    return null;
  }
  const value = decodeEntities(match[1] ?? match[2] ?? match[3] ?? '').trim();
  // Browsers ignore control characters and white space inside a scheme ("java\tscript:"):
  // refuse any address that has them instead of guessing how it would be read.
  if (/[\u0000- \u007f-\u009f]/.test(value)) {
    return null;
  }
  if (!/^(?:https?:\/\/[^/]|mailto:[^/])/i.test(value)) {
    return null;
  }
  return value;
}

class HtmlBuilder {
  private readonly out: string[] = [];
  private readonly stack: string[] = [];

  build(tokens: Token[]): string {
    for (const token of tokens) {
      if (token.kind === 'text') {
        this.text(token.text);
      } else if (token.kind === 'open') {
        this.open(token.name, token.attrs);
      } else {
        this.close(token.name);
      }
    }
    while (this.stack.length) {
      this.pop();
    }
    return this.out.join('');
  }

  private get top(): string | undefined {
    return this.stack[this.stack.length - 1];
  }

  /** The block the text is in: a list item, a paragraph, a list, pre, or null at the top level. */
  private container(): string | null {
    for (let i = this.stack.length - 1; i >= 0; i--) {
      const name = this.stack[i];
      if (name === LOOSE_PARAGRAPH) {
        return null;
      }
      if (BLOCK_TAGS.has(name)) {
        return name;
      }
    }
    return null;
  }

  private inPre(): boolean {
    return this.stack.includes('pre');
  }

  private push(name: string, html: string): void {
    this.stack.push(name);
    this.out.push(html);
  }

  private pop(): void {
    const name = this.stack.pop();
    if (name === LOOSE_PARAGRAPH) {
      // A line break just before the paragraph ends shows nothing but space
      while (this.out.length && this.out[this.out.length - 1].endsWith('<br>')) {
        const last = this.out.pop()!.replace(/(?:<br>)+$/, '');
        if (last) {
          this.out.push(last);
          break;
        }
      }
      this.out.push('</p>');
    } else if (name && name !== PLAIN_LINK) {
      this.out.push(`</${name}>`);
    }
  }

  /** Loose text and inline tags at the top level go in a paragraph of their own. */
  private ensureParagraph(): void {
    if (this.stack.length === 0) {
      this.push(LOOSE_PARAGRAPH, '<p>');
    }
  }

  private inlineWithBreaks(text: string): void {
    this.out.push(escapeHtml(text).replace(/\n/g, '<br>'));
  }

  private text(text: string): void {
    if (this.inPre()) {
      this.out.push(escapeHtml(text));
      return;
    }
    const container = this.container();
    if (container === 'ul' || container === 'ol') {
      if (text.trim()) {
        this.out.push(escapeHtml(text));
      }
      return;
    }
    if (container === 'p' || container === 'li') {
      this.inlineWithBreaks(text);
      return;
    }
    // Top level: a blank line starts a new paragraph, a single line break is a <br>.
    const parts = text.split(/\n[ \t]*\n+/);
    parts.forEach((rawPart, index) => {
      let part = rawPart;
      if (index > 0) {
        if (this.stack.length <= 1) {
          while (this.stack.length) {
            this.pop();
          }
        } else {
          // Inside an open <b> or the like: keep the element whole, show the gap as breaks
          this.out.push('<br><br>');
        }
      }
      if (index < parts.length - 1) {
        part = part.replace(/\s+$/, '');
      }
      if (this.stack.length === 0) {
        part = part.replace(/^\s*\n/, '');
        if (!part.trim()) {
          return;
        }
        this.ensureParagraph();
      }
      this.inlineWithBreaks(part);
    });
  }

  private closeInlineAndParagraphs(alsoListItem: boolean): void {
    while (this.top && (INLINE_TAGS.has(this.top) || this.top === PLAIN_LINK || this.top === 'p'
      || this.top === LOOSE_PARAGRAPH || (alsoListItem && this.top === 'li'))) {
      this.pop();
    }
  }

  private open(name: string, attrs: string): void {
    if (name === 'br') {
      const container = this.container();
      if (!this.inPre() && (container === 'ul' || container === 'ol')) {
        return;
      }
      this.ensureParagraph();
      this.out.push('<br>');
      return;
    }
    if (INLINE_TAGS.has(name)) {
      this.ensureParagraph();
      if (name === 'a') {
        const insideLink = this.stack.includes('a') || this.stack.includes(PLAIN_LINK);
        const href = insideLink ? null : safeHref(attrs);
        if (href) {
          this.push('a', `<a href="${escapeHtml(href)}" rel="noopener noreferrer nofollow" target="_blank">`);
        } else {
          this.push(PLAIN_LINK, '');
        }
        return;
      }
      this.push(name, `<${name}>`);
      return;
    }
    // Block elements end any open inline element and paragraph; a list item also ends the one before it.
    this.closeInlineAndParagraphs(name === 'li');
    this.push(name, `<${name}>`);
  }

  private close(name: string): void {
    if (name === 'br') {
      return;
    }
    const matches = (entry: string) => entry === name || (name === 'a' && entry === PLAIN_LINK);
    const at = this.stack.map(matches).lastIndexOf(true);
    if (at < 0) {
      return;
    }
    while (this.stack.length > at) {
      this.pop();
    }
  }
}

/** The stored text as safe HTML with its formatting; '' for no text. Bind with [innerHTML]. */
export function decisionTextHtml(stored: string | null | undefined): string {
  if (!stored) {
    return '';
  }
  return new HtmlBuilder().build(tokenize(stored));
}

/** The stored text's words without tags, entities decoded once; each block and <br> one line break. */
export function decisionTextPlain(stored: string | null | undefined): string {
  if (!stored) {
    return '';
  }
  const parts: string[] = [];
  for (const token of tokenize(stored)) {
    if (token.kind === 'text') {
      parts.push(token.text);
    } else if (token.name === 'br' || BLOCK_TAGS.has(token.name)) {
      parts.push('\n');
    }
  }
  return parts.join('').replace(/\s*\n\s*/g, '\n').trim();
}

/**
 * The stored text for the edit form. Tags the server kept are shown as typed ("<b>x</b>"),
 * and the escapes it added are undone where saving would put them back exactly:
 * "&amp;" becomes "&" unless it stands before something that reads as an entity
 * ("&amp;lt;" stays, so a typed "&lt;" is kept as typed), "&lt;" becomes "<" unless a
 * letter, "/", "!" or "?" follows (which would make it a tag), and "&gt;" becomes ">".
 * Saving the result unchanged stores the same string again.
 */
export function storedTextForEditing(stored: string | null | undefined): string {
  const value = stored ?? '';
  return value.replace(/&(?:amp|lt|gt);/g, (entity: string, offset: number) => {
    const rest = value.slice(offset + entity.length);
    if (entity === '&amp;') {
      return /^(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);/.test(rest) ? entity : '&';
    }
    if (entity === '&lt;') {
      return /^[A-Za-z/!?]/.test(rest) ? entity : '<';
    }
    return '>';
  });
}

@Pipe({ name: 'decisionText', standalone: true })
export class DecisionTextPipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    return decisionTextHtml(value);
  }
}

@Pipe({ name: 'decisionPlainText', standalone: true })
export class DecisionPlainTextPipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    return decisionTextPlain(value);
  }
}
