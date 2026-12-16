import { DecodeEntitiesPipe, decodeEntities } from './decode-entities';

describe('decodeEntities', () => {
  it('decodes the entities the server stores', () => {
    expect(decodeEntities('R&amp;D 5 &lt; 6 &gt; 4')).toBe('R&D 5 < 6 > 4');
    expect(decodeEntities('&quot;quoted&quot; and it&#x27;s and it&#39;s')).toBe('"quoted" and it\'s and it\'s');
  });

  it('decodes one level only', () => {
    expect(decodeEntities('&amp;lt;')).toBe('&lt;');
    expect(decodeEntities('&amp;amp;')).toBe('&amp;');
  });

  it('leaves other entities, bare ampersands and markup as they are', () => {
    expect(decodeEntities('&nbsp; &copy; &#60; &#x3C;')).toBe('&nbsp; &copy; &#60; &#x3C;');
    expect(decodeEntities('Fish & chips')).toBe('Fish & chips');
    expect(decodeEntities('<strong>bold</strong>')).toBe('<strong>bold</strong>');
  });

  it('returns an empty string for null, undefined and empty text', () => {
    expect(decodeEntities(null)).toBe('');
    expect(decodeEntities(undefined)).toBe('');
    expect(decodeEntities('')).toBe('');
  });

  it('is what the pipe returns', () => {
    expect(new DecodeEntitiesPipe().transform('A &amp; B')).toBe('A & B');
  });
});
