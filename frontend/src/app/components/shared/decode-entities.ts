import { Pipe, PipeTransform } from '@angular/core';

/**
 * The server stores decision text through bleach, which escapes the characters it does not
 * keep as markup: "R&D 5 < 6" is stored as "R&amp;D 5 &lt; 6". Angular interpolation would
 * show that literally, so the text is decoded before it is shown.
 *
 * Only the six entities bleach and the server produce are decoded, in one pass, so
 * "&amp;lt;" becomes "&lt;" (one level) and never "<". The result is still interpolated
 * as text: nothing is parsed as HTML.
 */
const ENTITIES: Record<string, string> = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#x27;': "'",
  '&#39;': "'",
};

const ENTITY_PATTERN = /&(?:amp|lt|gt|quot|#x27|#39);/g;

export function decodeEntities(value: string | null | undefined): string {
  if (!value) {
    return '';
  }
  return value.replace(ENTITY_PATTERN, (entity) => ENTITIES[entity]);
}

@Pipe({ name: 'decodeEntities', standalone: true })
export class DecodeEntitiesPipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    return decodeEntities(value);
  }
}
