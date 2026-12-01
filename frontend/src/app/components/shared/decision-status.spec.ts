import { DecisionHistory, GovernanceSettings, User } from '../../models/decision.model';
import { DECISION_FORM_COPY } from './decision-form-copy';
import {
  changedFieldsText,
  historyChannelText,
  historyNote,
  historySummary,
  mayCreateAccepted
} from './decision-status';

function entry(fields: Partial<DecisionHistory>): DecisionHistory {
  return {
    id: 1, decision_id: 42, title: 'T', context: '', decision: '', status: 'proposed', consequences: '',
    changed_at: '2026-11-30T14:14:00Z', ...fields
  } as DecisionHistory;
}

describe('decision status helpers', () => {
  describe('historySummary', () => {
    it('summarises a status change with both statuses', () => {
      expect(historySummary(entry({ event_type: 'status_changed', previous_status: 'proposed', new_status: 'accepted' })))
        .toEqual({ label: 'Status', from: 'proposed', to: 'accepted' });
    });

    it('names the edited fields, using the organisation headings for the text', () => {
      const copy = { ...DECISION_FORM_COPY, context: { ...DECISION_FORM_COPY.context, label: 'Matter and background' } };
      const summary = historySummary(entry({ event_type: 'edited', changed_fields: ['context', 'consequences', 'owner'] }), copy);
      expect(summary.label).toBe('Edited');
      expect(summary.fields).toBe('Matter and background, Consequences, Owner');
    });

    it('says when an old edit did not record its details', () => {
      expect(historySummary(entry({ event_type: 'edited', derived: true, details_recorded: false })).label)
        .toBe('Edited (details not recorded)');
    });

    it('links the superseding decision and the undone supersede', () => {
      const superseded = historySummary(entry({
        event_type: 'superseded', previous_status: 'accepted', new_status: 'superseded',
        related_decision: { id: 57, display_id: 'FZV-057' }
      }));
      expect(superseded.label).toBe('Superseded by');
      expect(superseded.related).toEqual({ id: 57, display_id: 'FZV-057' });
      expect(historySummary(entry({ event_type: 'supersede_undone' })).label).toBe('Supersede undone');
    });

    it('names creation, deletion and restoring', () => {
      expect(historySummary(entry({ event_type: 'created', new_status: 'proposed' })))
        .toEqual({ label: 'Created', to: 'proposed' });
      expect(historySummary(entry({ event_type: 'deleted' })).label).toBe('Deleted');
      expect(historySummary(entry({ event_type: 'restored' })).label).toBe('Restored');
    });
  });

  describe('historyChannelText', () => {
    it('says nothing for the web app or an old entry', () => {
      expect(historyChannelText(entry({ channel: 'web' }))).toBe('');
      expect(historyChannelText(entry({ channel: null }))).toBe('');
    });

    it('names Slack, Teams and AI clients', () => {
      expect(historyChannelText(entry({ channel: 'slack' }))).toBe('via Slack');
      expect(historyChannelText(entry({ channel: 'teams' }))).toBe('via Teams');
      expect(historyChannelText(entry({ channel: 'mcp', client: { kind: 'oauth', id: 3, name: 'Claude' } })))
        .toBe('via an AI client (Claude)');
      expect(historyChannelText(entry({ channel: 'api', client: { kind: 'api_key', id: 9, name: null } })))
        .toBe('via an AI client');
    });
  });

  describe('historyNote', () => {
    it('shows only the note after a reason the app wrote', () => {
      expect(historyNote(entry({ event_type: 'superseded', change_reason: 'Superseded by FZV-057: Replaced by the new policy' })).note)
        .toBe('Replaced by the new policy');
      expect(historyNote(entry({ event_type: 'superseded', change_reason: 'Superseded by FZV-057' })).note).toBeNull();
      expect(historyNote(entry({
        event_type: 'supersede_undone', change_reason: 'Restored after removing superseding relationship from FZV-057: Linked by mistake'
      })).note).toBe('Linked by mistake');
    });

    it('keeps a person\'s reason as written', () => {
      expect(historyNote(entry({ event_type: 'status_changed', change_reason: 'Ratified at the review' })))
        .toEqual({ label: null, note: 'Ratified at the review' });
    });

    it('shows the legacy superseded sentence as a label and the rest as the note', () => {
      expect(historyNote(entry({
        event_type: 'status_changed', superseded_without_link: true,
        change_reason: 'Was superseded without a supersedes link. Back in force'
      }))).toEqual({ label: 'Was superseded without a supersedes link.', note: 'Back in force' });
    });
  });

  describe('changedFieldsText', () => {
    it('is empty for no fields', () => {
      expect(changedFieldsText(null)).toBe('');
      expect(changedFieldsText([])).toBe('');
    });
  });

  describe('mayCreateAccepted', () => {
    const member = { id: 3, global_role: 'user' } as User;
    const steward = { id: 4, global_role: 'steward' } as User;
    const settings = (authority: GovernanceSettings['status_change_authority']): GovernanceSettings =>
      ({ status_change_authority: authority, status_change_note_required: false, accepted_text_policy: 'editable' });

    it('lets every member when the organisation keeps the default (or it is not known)', () => {
      expect(mayCreateAccepted(member, settings('members'), null)).toBeTrue();
      expect(mayCreateAccepted(member, null, null)).toBeTrue();
    });

    it('lets admins and stewards only, under stewards', () => {
      expect(mayCreateAccepted(member, settings('stewards'), 3)).toBeFalse();
      expect(mayCreateAccepted(steward, settings('stewards'), null)).toBeTrue();
    });

    it('lets the owner too, under owner and stewards', () => {
      expect(mayCreateAccepted(member, settings('owner_and_stewards'), 3)).toBeTrue();
      expect(mayCreateAccepted(member, settings('owner_and_stewards'), 7)).toBeFalse();
    });
  });
});
