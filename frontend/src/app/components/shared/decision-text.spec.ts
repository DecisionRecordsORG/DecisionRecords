import { Component, Input } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import {
  DecisionTextPipe,
  decisionTextHtml,
  decisionTextPlain,
  safeHref,
  storedTextForEditing
} from './decision-text';

/** Renders the pipe's output the way the app does: [innerHTML] with Angular's own sanitiser. */
@Component({
  standalone: true,
  imports: [DecisionTextPipe],
  template: `<div class="out" [innerHTML]="text | decisionText"></div>`
})
class HostComponent {
  @Input() text = '';
}

function renderInDom(text: string): HTMLElement {
  const fixture = TestBed.createComponent(HostComponent);
  fixture.componentInstance.text = text;
  fixture.detectChanges();
  return fixture.nativeElement.querySelector('.out');
}

describe('decision text', () => {
  describe('decisionTextHtml', () => {
    it('keeps the allowed formatting', () => {
      expect(decisionTextHtml('<b>bold</b> and <i>italic</i> and <u>u</u> and <strong>s</strong> <em>e</em>'))
        .toBe('<p><b>bold</b> and <i>italic</i> and <u>u</u> and <strong>s</strong> <em>e</em></p>');
      expect(decisionTextHtml('<ul><li>one</li><li>two</li></ul>')).toBe('<ul><li>one</li><li>two</li></ul>');
      expect(decisionTextHtml('<ol>\n<li>one</li>\n<li>two</li>\n</ol>')).toBe('<ol><li>one</li><li>two</li></ol>');
      expect(decisionTextHtml('Run <code>make test</code>')).toBe('<p>Run <code>make test</code></p>');
      expect(decisionTextHtml('<pre>line 1\n  line 2</pre>')).toBe('<pre>line 1\n  line 2</pre>');
      expect(decisionTextHtml('<p>one</p>\n<p>two</p>')).toBe('<p>one</p><p>two</p>');
    });

    it('turns plain text with blank lines and line breaks into paragraphs and breaks', () => {
      expect(decisionTextHtml('First paragraph\nsecond line\n\nSecond paragraph'))
        .toBe('<p>First paragraph<br>second line</p><p>Second paragraph</p>');
      expect(decisionTextHtml('One\r\n\r\n\r\nTwo')).toBe('<p>One</p><p>Two</p>');
      expect(decisionTextHtml('')).toBe('');
      expect(decisionTextHtml(null)).toBe('');
      expect(decisionTextHtml(undefined)).toBe('');
    });

    it('keeps a formatted span whole across a blank line', () => {
      expect(decisionTextHtml('<b>one\n\ntwo</b>')).toBe('<p><b>one<br><br>two</b></p>');
    });

    it('decodes entities exactly once and shows encoded tags as text', () => {
      expect(decisionTextHtml('R&amp;D 5 &lt; 6')).toBe('<p>R&amp;D 5 &lt; 6</p>');
      expect(decisionTextHtml('&lt;b&gt;not bold&lt;/b&gt;')).toBe('<p>&lt;b&gt;not bold&lt;/b&gt;</p>');
      expect(decisionTextHtml('a &amp;lt; b')).toBe('<p>a &amp;lt; b</p>');
      const shown = renderInDom('&lt;b&gt;not bold&lt;/b&gt; and &amp;lt;i&amp;gt;');
      expect(shown.querySelector('b')).toBeNull();
      expect(shown.textContent).toBe('<b>not bold</b> and &lt;i&gt;');
    });

    it('shows tags that are not allowed, and their contents, as text', () => {
      expect(decisionTextHtml('x <script>alert(1)</script> y'))
        .toBe('<p>x &lt;script&gt;alert(1)&lt;/script&gt; y</p>');
      expect(decisionTextHtml('<img src=x onerror="alert(1)">'))
        .toBe('<p>&lt;img src=x onerror=&quot;alert(1)&quot;&gt;</p>');
      expect(decisionTextHtml('<iframe src="https://evil.example"></iframe>'))
        .toBe('<p>&lt;iframe src=&quot;https://evil.example&quot;&gt;&lt;/iframe&gt;</p>');
      expect(decisionTextHtml('<style>body{}</style><svg onload=alert(1)>'))
        .toBe('<p>&lt;style&gt;body{}&lt;/style&gt;&lt;svg onload=alert(1)&gt;</p>');
      expect(decisionTextHtml('a < b > c')).toBe('<p>a &lt; b &gt; c</p>');
      expect(decisionTextHtml('<!-- note -->')).toBe('<p>&lt;!-- note --&gt;</p>');
      const shown = renderInDom('<script>window.__pwned = 1</script><img src=x onerror="window.__pwned = 1">');
      expect(shown.querySelector('script, img')).toBeNull();
      expect((window as any).__pwned).toBeUndefined();
    });

    it('drops every attribute on allowed tags', () => {
      expect(decisionTextHtml('<b onclick="alert(1)" style="color:red">x</b>')).toBe('<p><b>x</b></p>');
      expect(decisionTextHtml('<p class="a" id="b">x</p>')).toBe('<p>x</p>');
      expect(decisionTextHtml('<code title="t">x</code>')).toBe('<p><code>x</code></p>');
      expect(decisionTextHtml('<a href="https://example.org" title="Example" onmouseover="alert(1)">x</a>'))
        .toBe('<p><a href="https://example.org" rel="noopener noreferrer nofollow" target="_blank">x</a></p>');
      expect(decisionTextHtml('one<br class="x"/>two')).toBe('<p>one<br>two</p>');
    });

    it('keeps only http, https and mailto links', () => {
      const link = (href: string) => decisionTextHtml(`<a href="${href}">site</a>`);
      expect(link('https://example.org/a?b=1&amp;c=2'))
        .toBe('<p><a href="https://example.org/a?b=1&amp;c=2" rel="noopener noreferrer nofollow" target="_blank">site</a></p>');
      expect(link('http://example.org')).toContain('href="http://example.org"');
      expect(link('mailto:team@example.org')).toContain('href="mailto:team@example.org"');
      expect(link('javascript:alert(1)')).toBe('<p>site</p>');
      expect(link('JavaScript:alert(1)')).toBe('<p>site</p>');
      expect(link(' javascript:alert(1)')).toBe('<p>site</p>');
      expect(link('java\tscript:alert(1)')).toBe('<p>site</p>');
      expect(link('&#106;avascript:alert(1)')).toBe('<p>site</p>');
      expect(link('data:text/html,<script>alert(1)</script>')).toBe('<p>&lt;a href=&quot;data:text/html,&lt;script&gt;alert(1)&lt;/script&gt;&quot;&gt;site</p>');
      expect(link('data:text/html;base64,PHNjcmlwdD4=')).toBe('<p>site</p>');
      expect(link('vbscript:msgbox')).toBe('<p>site</p>');
      expect(link('/relative/path')).toBe('<p>site</p>');
      expect(link('//evil.example')).toBe('<p>site</p>');
      expect(link('https:alert(1)')).toBe('<p>site</p>');
      expect(decisionTextHtml('<a>no address</a>')).toBe('<p>no address</p>');
      expect(decisionTextHtml("<a href='https://example.org'>single</a>")).toContain('href="https://example.org"');
      expect(decisionTextHtml('<a href="https://example.org/&quot; onclick=&quot;x">q</a>'))
        .toBe('<p>q</p>');
    });

    it('checks the address with safeHref', () => {
      expect(safeHref(' href="https://example.org"')).toBe('https://example.org');
      expect(safeHref(' title="x"')).toBeNull();
      expect(safeHref(' href="javascript:alert(1)"')).toBeNull();
      expect(safeHref(' href="data:image/png;base64,AAA"')).toBeNull();
    });

    it('does not nest one link in another', () => {
      expect(decisionTextHtml('<a href="https://a.example">a <a href="https://b.example">b</a> c</a>'))
        .toBe('<p><a href="https://a.example" rel="noopener noreferrer nofollow" target="_blank">a b c</a></p>');
    });

    it('closes unclosed tags and ignores stray closing tags', () => {
      expect(decisionTextHtml('<b>never closed')).toBe('<p><b>never closed</b></p>');
      expect(decisionTextHtml('<ul><li>one<li>two')).toBe('<ul><li>one</li><li>two</li></ul>');
      expect(decisionTextHtml('stray</b> close</i>')).toBe('<p>stray close</p>');
      expect(decisionTextHtml('<b><i>mixed</b> order</i>')).toBe('<p><b><i>mixed</i></b> order</p>');
      expect(decisionTextHtml('<p><b>bold<p>next')).toBe('<p><b>bold</b></p><p>next</p>');
    });

    it('handles nesting', () => {
      expect(decisionTextHtml('<ul><li><b>x</b><ul><li>y</li></ul></li></ul>'))
        .toBe('<ul><li><b>x</b><ul><li>y</li></ul></li></ul>');
      expect(decisionTextHtml('<pre><code>a &lt; b\n</code></pre>')).toBe('<pre><code>a &lt; b\n</code></pre>');
      expect(decisionTextHtml('Intro\n<ul><li>a</li></ul>\nAfter')).toBe('<p>Intro</p><ul><li>a</li></ul><p>After</p>');
    });

    it('keeps links, rel and target through Angular’s sanitiser', () => {
      const shown = renderInDom('<b>Bold</b> <a href="https://example.org">site</a> <a href="javascript:alert(1)">bad</a>');
      const links = shown.querySelectorAll('a');
      expect(links.length).toBe(1);
      expect(links[0].getAttribute('href')).toBe('https://example.org');
      expect(links[0].getAttribute('rel')).toBe('noopener noreferrer nofollow');
      expect(links[0].getAttribute('target')).toBe('_blank');
      expect(shown.querySelector('b')?.textContent).toBe('Bold');
      expect(shown.textContent).toContain('bad');
    });
  });

  describe('decisionTextPlain', () => {
    it('removes tags and decodes entities once', () => {
      expect(decisionTextPlain('<b>Bold</b> R&amp;D &lt;b&gt;')).toBe('Bold R&D <b>');
      expect(decisionTextPlain('<ul><li>one</li><li>two</li></ul>')).toBe('one\ntwo');
      expect(decisionTextPlain('<p>one</p>\n<p>two</p>')).toBe('one\ntwo');
      expect(decisionTextPlain('x <script>alert(1)</script>')).toBe('x <script>alert(1)</script>');
      expect(decisionTextPlain(null)).toBe('');
    });
  });

  describe('storedTextForEditing', () => {
    it('shows tags as typed and undoes the escapes the server adds', () => {
      expect(storedTextForEditing('<b>bold</b> R&amp;D 5 &lt; 6 &gt; 4')).toBe('<b>bold</b> R&D 5 < 6 > 4');
      expect(storedTextForEditing('<a href="https://x.org/?a=1&amp;b=2">l</a>')).toBe('<a href="https://x.org/?a=1&b=2">l</a>');
      expect(storedTextForEditing(null)).toBe('');
    });

    it('keeps escapes that would read differently when saved again', () => {
      // A typed "&lt;b&gt;" is stored as is: undoing it would make it a tag
      expect(storedTextForEditing('typed &lt;b&gt; literally')).toBe('typed &lt;b> literally');
      // A typed "&amp;lt;" is stored as is: undoing it would turn it into "&lt;"
      expect(storedTextForEditing('a &amp;lt; b')).toBe('a &amp;lt; b');
      expect(storedTextForEditing('&amp;#60;')).toBe('&amp;#60;');
      expect(storedTextForEditing('a&lt;b')).toBe('a&lt;b');
      expect(storedTextForEditing('&lt;/p&gt;')).toBe('&lt;/p>');
    });
  });
});
