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

/**
 * The attributes of a tag as name and value pairs, read the way a browser reads them:
 * a name, then optionally "=" and a double-quoted, single-quoted or bare value. Text inside
 * a quoted value is never read as another attribute.
 */
export function parseAttributes(attrs: string): Array<[string, string]> {
  const result: Array<[string, string]> = [];
  const length = attrs.length;
  const isSpace = (c: string) => c === ' ' || c === '\t' || c === '\n' || c === '\r' || c === '\f' || c === '/';
  let i = 0;
  while (i < length) {
    while (i < length && isSpace(attrs[i])) {
      i++;
    }
    if (i >= length) {
      break;
    }
    const nameStart = i;
    // A name runs to white space, "/", ">" or "=" (an "=" at the very start belongs to the name)
    i++;
    while (i < length && !isSpace(attrs[i]) && attrs[i] !== '=' && attrs[i] !== '>') {
      i++;
    }
    const name = attrs.slice(nameStart, i).toLowerCase();
    while (i < length && (attrs[i] === ' ' || attrs[i] === '\t' || attrs[i] === '\n' || attrs[i] === '\r' || attrs[i] === '\f')) {
      i++;
    }
    let value = '';
    if (attrs[i] === '=') {
      i++;
      while (i < length && (attrs[i] === ' ' || attrs[i] === '\t' || attrs[i] === '\n' || attrs[i] === '\r' || attrs[i] === '\f')) {
        i++;
      }
      const quote = attrs[i];
      if (quote === '"' || quote === "'") {
        const close = attrs.indexOf(quote, i + 1);
        const stop = close < 0 ? length : close;
        value = attrs.slice(i + 1, stop);
        i = stop + 1;
      } else {
        const valueStart = i;
        while (i < length && !(attrs[i] === ' ' || attrs[i] === '\t' || attrs[i] === '\n' || attrs[i] === '\r' || attrs[i] === '\f')) {
          i++;
        }
        value = attrs.slice(valueStart, i);
      }
    }
    result.push([name, value]);
  }
  return result;
}

/**
 * The href of an a tag when it is an http, https or mailto address; otherwise null. Only the
 * real href attribute counts (the first one, as in a browser), never text inside another value.
 */
export function safeHref(attrs: string): string | null {
  const attribute = parseAttributes(attrs).find(([name]) => name === 'href');
  if (!attribute) {
    return null;
  }
  const value = decodeEntities(attribute[1]).trim();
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

/** Text without white space up to and including its first line break, when only white space comes before it. */
function dropLeadingBlankLine(text: string): string {
  const firstBreak = text.indexOf('\n');
  if (firstBreak < 0 || text.slice(0, firstBreak).trim() !== '') {
    return text;
  }
  return text.slice(firstBreak + 1);
}

/**
 * Splits top-level text at blank lines (a line break, optional spaces or tabs, one or more
 * line breaks), in one pass.
 */
function splitAtBlankLines(text: string): string[] {
  const parts: string[] = [];
  let start = 0;
  let i = text.indexOf('\n');
  while (i >= 0) {
    let j = i + 1;
    while (j < text.length && (text[j] === ' ' || text[j] === '\t')) {
      j++;
    }
    if (j < text.length && text[j] === '\n') {
      parts.push(text.slice(start, i));
      while (j < text.length && text[j] === '\n') {
        j++;
      }
      start = j;
      i = text.indexOf('\n', j);
    } else {
      i = text.indexOf('\n', i + 1);
    }
  }
  parts.push(text.slice(start));
  return parts;
}

interface OpenElement {
  name: string;
  /** The block the text inside this element is in: p, li, ul, ol, pre, or null at the top level. */
  container: string | null;
}

class HtmlBuilder {
  private readonly out: string[] = [];
  private readonly stack: OpenElement[] = [];
  /** How many of each element are open, so a stray closing tag is ignored without a search. */
  private readonly openCounts = new Map<string, number>();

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
    return this.stack[this.stack.length - 1]?.name;
  }

  /** The block the text is in: a list item, a paragraph, a list, pre, or null at the top level. */
  private container(): string | null {
    return this.stack.length ? this.stack[this.stack.length - 1].container : null;
  }

  private count(name: string): number {
    return this.openCounts.get(name) || 0;
  }

  private inPre(): boolean {
    return this.count('pre') > 0;
  }

  private push(name: string, html: string): void {
    let container: string | null;
    if (name === LOOSE_PARAGRAPH) {
      container = null;
    } else if (BLOCK_TAGS.has(name)) {
      container = name;
    } else {
      container = this.container();
    }
    if (this.inPre()) {
      container = 'pre';
    }
    this.stack.push({ name, container });
    this.openCounts.set(name, this.count(name) + 1);
    this.out.push(html);
  }

  private pop(): void {
    const element = this.stack.pop();
    if (!element) {
      return;
    }
    const name = element.name;
    this.openCounts.set(name, this.count(name) - 1);
    if (name === LOOSE_PARAGRAPH) {
      // A line break just before the paragraph ends shows nothing but space
      while (this.out.length) {
        let last = this.out[this.out.length - 1];
        if (!last.endsWith('<br>')) {
          break;
        }
        this.out.pop();
        while (last.endsWith('<br>')) {
          last = last.slice(0, -4);
        }
        if (last) {
          this.out.push(last);
          break;
        }
      }
      this.out.push('</p>');
    } else if (name !== PLAIN_LINK) {
      if (name === 'a') {
        // Every link opens in a new tab: say so to people who cannot see the address
        this.out.push('<span class="visually-hidden"> (opens in a new tab)</span>');
      }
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
    this.out.push(escapeHtml(text).split('\n').join('<br>'));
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
    const parts = splitAtBlankLines(text);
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
        part = part.trimEnd();
      }
      if (this.stack.length === 0) {
        part = dropLeadingBlankLine(part);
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
        const insideLink = this.count('a') > 0 || this.count(PLAIN_LINK) > 0;
        const href = insideLink ? null : safeHref(attrs);
        if (href) {
          const address = escapeHtml(href);
          this.push('a', `<a href="${address}" title="${address}" rel="noopener noreferrer nofollow" target="_blank">`);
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
    const isMatch = (entry: string) => entry === name || (name === 'a' && entry === PLAIN_LINK);
    if (this.count(name) === 0 && !(name === 'a' && this.count(PLAIN_LINK) > 0)) {
      return;
    }
    while (this.stack.length) {
      const top = this.stack[this.stack.length - 1].name;
      this.pop();
      if (isMatch(top)) {
        return;
      }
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
  // Each line trimmed, empty lines dropped: one pass, no backtracking on long runs of spaces
  return parts.join('').split('\n').map((line) => line.trim()).filter((line) => line).join('\n');
}

const ENTITY_AFTER_AMP = /(?:#|[A-Za-z][A-Za-z0-9]*;)/y;
const TAG_AFTER_LT = /[A-Za-z/!?]/y;

/**
 * The stored text for the edit form. Tags the server kept are shown as typed ("<b>x</b>"),
 * and the escapes it added are undone where saving would put them back exactly:
 * "&amp;" becomes "&" unless "#" or a name and ";" follow (then saving could read it as an
 * entity: "&amp;lt;" stays, so a typed "&lt;" is kept as typed), "&lt;" becomes "<" unless a
 * letter, "/", "!" or "?" follows (which would make it a tag), and "&gt;" becomes ">".
 * Saving the result unchanged stores the same string again.
 */
export function storedTextForEditing(stored: string | null | undefined): string {
  const value = stored ?? '';
  return value.replace(/&(?:amp|lt|gt);/g, (entity: string, offset: number) => {
    const after = offset + entity.length;
    if (entity === '&amp;') {
      ENTITY_AFTER_AMP.lastIndex = after;
      return ENTITY_AFTER_AMP.test(value) ? entity : '&';
    }
    if (entity === '&lt;') {
      TAG_AFTER_LT.lastIndex = after;
      return TAG_AFTER_LT.test(value) ? entity : '<';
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
