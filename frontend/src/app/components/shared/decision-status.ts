import { DecisionHistory, DecisionStatus, StatusRules } from '../../models/decision.model';
import { DecisionFormCopy } from './decision-form-copy';

/** How each status is named and drawn, the same everywhere in the app. */
export const STATUS_LABELS: Record<DecisionStatus, string> = {
  proposed: 'Proposed',
  accepted: 'Accepted',
  archived: 'Archived',
  superseded: 'Superseded'
};

export const STATUS_ICONS: Record<DecisionStatus, string> = {
  proposed: 'schedule',
  accepted: 'check_circle',
  archived: 'archive',
  superseded: 'swap_horiz'
};

/** One line under each choice in the Change status dialog. */
export const STATUS_EXPLANATIONS: Record<DecisionStatus, string> = {
  proposed: 'Under discussion. Its text can be changed again.',
  accepted: 'Agreed and in effect.',
  archived: 'No longer in effect, kept for reference. Use it for a decision that was rejected or retired.',
  superseded: 'Replaced by a newer decision.'
};

export function statusLabel(status: string | null | undefined): string {
  if (!status) {
    return '';
  }
  return STATUS_LABELS[status as DecisionStatus] || status.charAt(0).toUpperCase() + status.slice(1);
}

export function statusIcon(status: string | null | undefined): string {
  return STATUS_ICONS[status as DecisionStatus] || 'help';
}

/** A summary of one history entry, shown without expanding it. */
export interface HistorySummary {
  /** The first word: Status, Edited, Created, Replaced by, ... */
  label: string;
  /** For a status move: the statuses before and after. */
  from?: DecisionStatus | null;
  to?: DecisionStatus | null;
  /** For an edit: the fields that changed, in words. */
  fields?: string;
  /** The other decision of the entry, shown as a link. */
  related?: { id: number; display_id: string | null } | null;
  /** Words after the related decision, e.g. "Replacement undone". */
  detail?: string;
}

const FIELD_NAMES: Record<string, string> = {
  title: 'Title',
  context: 'Context',
  decision: 'Decision',
  consequences: 'Consequences',
  decision_type: 'Decision type',
  owner: 'Owner',
  spaces: 'Spaces',
  relationships: 'Relationships'
};

/** The changed fields in words, using the organisation's own headings for the text fields. */
export function changedFieldsText(fields: string[] | null | undefined, copy?: DecisionFormCopy): string {
  if (!fields || fields.length === 0) {
    return '';
  }
  return fields.map((field) => {
    if (copy && (field === 'title' || field === 'context' || field === 'decision' || field === 'consequences')) {
      return copy[field].label;
    }
    return FIELD_NAMES[field] || field;
  }).join(', ');
}

export function historySummary(entry: DecisionHistory, copy?: DecisionFormCopy): HistorySummary {
  const related = entry.related_decision || null;
  switch (entry.event_type) {
    case 'created':
      return { label: 'Created', to: entry.new_status || entry.status };
    case 'status_changed':
      return { label: 'Status', from: entry.previous_status, to: entry.new_status };
    case 'superseded':
      return { label: 'Replaced by', related, from: entry.previous_status, to: entry.new_status || 'superseded' };
    case 'supersede_undone':
      return { label: 'Replacement undone', related, from: entry.previous_status, to: entry.new_status };
    case 'relationship_changed':
      return { label: 'Relationships changed', related };
    case 'deleted':
      return { label: 'Deleted' };
    case 'restored':
      return { label: 'Restored' };
    case 'edited':
    default:
      if (entry.details_recorded === false) {
        return { label: 'Edited (details not recorded)' };
      }
      return { label: 'Edited', fields: changedFieldsText(entry.changed_fields, copy) };
  }
}

/**
 * What happened, in a few words, for the collapsed line of a history entry:
 * "Recorded as Proposed", "Edited", "Replaced by CVN-004". A status move is given as
 * from and to, so it can be shown as "Proposed → Accepted" with the arrow read as "to".
 */
export interface HistoryHeadline {
  text: string;
  from?: DecisionStatus | null;
  to?: DecisionStatus | null;
}

export function historyHeadline(entry: DecisionHistory): HistoryHeadline {
  const ref = entry.related_decision ? entry.related_decision.display_id : undefined;
  // A related decision that was deleted since has no display id any more
  const other = ref || (entry.related_decision ? 'a deleted decision' : '');
  switch (entry.event_type) {
    case 'created': {
      const status = entry.new_status || entry.status;
      return { text: status ? `Recorded as ${statusLabel(status)}` : 'Recorded' };
    }
    case 'status_changed':
      if (entry.previous_status && entry.new_status) {
        return { text: '', from: entry.previous_status, to: entry.new_status };
      }
      return { text: entry.new_status ? `Now ${statusLabel(entry.new_status)}` : 'Status changed' };
    case 'superseded':
      return { text: other ? `Replaced by ${other}` : 'Replaced' };
    case 'supersede_undone':
      return { text: other ? `Replacement by ${other} undone` : 'Replacement undone' };
    case 'relationship_changed':
      return { text: other ? `Links changed: ${other}` : 'Links changed' };
    case 'deleted':
      return { text: 'Deleted' };
    case 'restored':
      return { text: 'Restored' };
    case 'edited':
    default:
      return { text: 'Edited' };
  }
}

/** The channel of an entry by name, for its details: "Web app", "Slack", "AI client (Claude)". */
export function historyChannelName(entry: DecisionHistory): string {
  switch (entry.channel) {
    case 'web':
      return 'Web app';
    case 'slack':
      return 'Slack';
    case 'teams':
      return 'Microsoft Teams';
    case 'mcp':
    case 'api': {
      const name = entry.client?.name;
      return name ? `AI client (${name})` : 'AI client';
    }
    case 'system':
      return 'Automatic';
    default:
      return '';
  }
}

/**
 * "via Slack" and the like, for a history entry or a comment; nothing for the web app or a
 * record that does not say. An AI client's name is added when it is known.
 */
export function channelText(channel: string | null | undefined, clientName?: string | null): string {
  switch (channel) {
    case 'slack':
      return 'via Slack';
    case 'teams':
      return 'via Teams';
    case 'mcp':
    case 'api':
      return clientName ? `via an AI client (${clientName})` : 'via an AI client';
    case 'system':
      return 'automatically';
    default:
      return '';
  }
}

/** "via Slack" and the like; nothing for the web app or an entry that does not say. */
export function historyChannelText(entry: DecisionHistory): string {
  return channelText(entry.channel, entry.client?.name);
}

// Reasons the app writes itself in front of a person's note. The summary line
// already says what they say, so only the note after them is shown.
const GENERATED_REASON_PATTERNS: RegExp[] = [
  /^Superseded by [^\s:]+:?\s*/,
  /^Restored after removing superseding relationship from [^\s:]+?[:.]?(\s+|$)/,
];

export const LEGACY_SUPERSEDED_NOTE = 'Was superseded without a supersedes link.';

/** The reason to show in quotes, and a label to show before it when the app added one. */
export function historyNote(entry: DecisionHistory): { label: string | null; note: string | null } {
  let reason = (entry.change_reason || '').trim();
  let label: string | null = null;
  if (entry.superseded_without_link && reason.startsWith(LEGACY_SUPERSEDED_NOTE)) {
    label = LEGACY_SUPERSEDED_NOTE;
    reason = reason.slice(LEGACY_SUPERSEDED_NOTE.length).trim();
  }
  if (entry.event_type === 'superseded' || entry.event_type === 'supersede_undone') {
    for (const pattern of GENERATED_REASON_PATTERNS) {
      if (pattern.test(reason)) {
        reason = reason.replace(pattern, '').trim();
        break;
      }
    }
  }
  return { label, note: reason || null };
}

/**
 * For a person who may not undo a replacement: who can, and how (the rules say this person
 * may not; the organisation's setting says who may instead).
 */
export function undoSupersedeWhoText(rules: StatusRules): string {
  const ref = rules.superseded_by[0]?.display_id;
  const who = rules.settings?.status_change_authority === 'owner_and_stewards'
    ? "this decision's owner, an admin or a steward"
    : 'an admin or a steward';
  const how = ref ? ` by removing the link from ${ref}` : '';
  return `Only ${who} can undo this${how}.`;
}
