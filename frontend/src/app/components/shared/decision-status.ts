import { DecisionHistory, DecisionStatus, GovernanceSettings, User } from '../../models/decision.model';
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
  /** The first word: Status, Edited, Created, Superseded by, ... */
  label: string;
  /** For a status move: the statuses before and after. */
  from?: DecisionStatus | null;
  to?: DecisionStatus | null;
  /** For an edit: the fields that changed, in words. */
  fields?: string;
  /** The other decision of the entry, shown as a link. */
  related?: { id: number; display_id: string | null } | null;
  /** Words after the related decision, e.g. "Supersede undone". */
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
      return { label: 'Superseded by', related, from: entry.previous_status, to: entry.new_status || 'superseded' };
    case 'supersede_undone':
      return { label: 'Supersede undone', related, from: entry.previous_status, to: entry.new_status };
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

/** "via Slack" and the like; nothing for the web app or an entry that does not say. */
export function historyChannelText(entry: DecisionHistory): string {
  switch (entry.channel) {
    case 'slack':
      return 'via Slack';
    case 'teams':
      return 'via Teams';
    case 'mcp':
    case 'api': {
      const name = entry.client?.name;
      return name ? `via an AI client (${name})` : 'via an AI client';
    }
    case 'system':
      return 'automatically';
    default:
      return '';
  }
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
 * Whether this person may create a decision directly as accepted, under the
 * organisation's "Who may change a decision's status" setting. The same rule as
 * the server's: admins and stewards always (a provisional admin while the
 * organisation is new); the decision's owner too under owner_and_stewards; every
 * member under members. Unknown settings count as the default (members): the
 * server has the last word and its refusal is shown.
 */
export function mayCreateAccepted(
  user: User | null | undefined,
  settings: GovernanceSettings | null | undefined,
  ownerId: number | null | undefined
): boolean {
  const authority = settings?.status_change_authority || 'members';
  if (authority === 'members') {
    return true;
  }
  if (!user) {
    return false;
  }
  const role = user.global_role || user.membership?.global_role;
  if (role === 'admin' || role === 'steward') {
    return true;
  }
  if (role === 'provisional_admin' && user.tenant_info?.maturity_state === 'bootstrap') {
    return true;
  }
  return authority === 'owner_and_stewards' && ownerId != null && ownerId === user.id;
}

/** Why "Accepted" cannot be chosen when creating, in words. */
export function createAcceptedRefusal(settings: GovernanceSettings | null | undefined): string {
  const who = settings?.status_change_authority === 'owner_and_stewards'
    ? "the decision's owner, an admin or a steward"
    : 'an admin or a steward';
  return `In your organisation only ${who} may record a decision as accepted. Create it as proposed and ask them to accept it.`;
}
