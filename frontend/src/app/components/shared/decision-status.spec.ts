import { DecisionHistory, GovernanceSettings, StatusRules } from '../../models/decision.model';
import { DECISION_FORM_COPY } from './decision-form-copy';
import {
  changedFieldsText,
  historyChannelName,
  historyChannelText,
  historyHeadline,
  historyNote,
  historySummary,
  undoSupersedeWhoText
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
      expect(superseded.label).toBe('Replaced by');
      expect(superseded.related).toEqual({ id: 57, display_id: 'FZV-057' });
      expect(historySummary(entry({ event_type: 'supersede_undone' })).label).toBe('Replacement undone');
    });

    it('names creation, deletion and restoring', () => {
      expect(historySummary(entry({ event_type: 'created', new_status: 'proposed' })))
        .toEqual({ label: 'Created', to: 'proposed' });
      expect(historySummary(entry({ event_type: 'deleted' })).label).toBe('Deleted');
      expect(historySummary(entry({ event_type: 'restored' })).label).toBe('Restored');
    });
  });

  describe('historyHeadline', () => {
    it('says what happened in a few words', () => {
      expect(historyHeadline(entry({ event_type: 'created', new_status: 'accepted' }))).toEqual({ text: 'Recorded as Accepted' });
      expect(historyHeadline(entry({ event_type: 'status_changed', previous_status: 'proposed', new_status: 'accepted' })))
        .toEqual({ text: '', from: 'proposed', to: 'accepted' });
      expect(historyHeadline(entry({ event_type: 'edited', changed_fields: ['context'] }))).toEqual({ text: 'Edited' });
      expect(historyHeadline(entry({ event_type: 'superseded', related_decision: { id: 4, display_id: 'CVN-004' } })).text)
        .toBe('Replaced by CVN-004');
      expect(historyHeadline(entry({ event_type: 'superseded', related_decision: { id: 4, display_id: null } })).text)
        .toBe('Replaced by a deleted decision');
      expect(historyHeadline(entry({ event_type: 'supersede_undone', related_decision: { id: 4, display_id: 'CVN-004' } })).text)
        .toBe('Replacement by CVN-004 undone');
      expect(historyHeadline(entry({ event_type: 'relationship_changed', related_decision: { id: 4, display_id: 'CVN-004' } })).text)
        .toBe('Links changed: CVN-004');
      expect(historyHeadline(entry({ event_type: 'deleted' })).text).toBe('Deleted');
      expect(historyHeadline(entry({ event_type: 'restored' })).text).toBe('Restored');
    });
  });

  describe('historyChannelName', () => {
    it('names each channel, and nothing for an entry that does not say', () => {
      expect(historyChannelName(entry({ channel: 'web' }))).toBe('Web app');
      expect(historyChannelName(entry({ channel: 'slack' }))).toBe('Slack');
      expect(historyChannelName(entry({ channel: 'teams' }))).toBe('Microsoft Teams');
      expect(historyChannelName(entry({ channel: 'mcp', client: { kind: 'oauth', id: 3, name: 'Claude' } }))).toBe('AI client (Claude)');
      expect(historyChannelName(entry({ channel: 'system' }))).toBe('Automatic');
      expect(historyChannelName(entry({ channel: null }))).toBe('');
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
  describe('undoSupersedeWhoText', () => {
    function rules(authority: GovernanceSettings['status_change_authority'], superseded = true): StatusRules {
      return {
        status: 'superseded', can_change_status: false, allowed_statuses: [], cannot_change_status_reason: null,
        note_required: false, note_max_length: 500, text_locked: false, text_locked_reason: null,
        superseded_by: superseded ? [{ id: 57, display_id: 'FZV-057', title: 'Newer', relationship_id: 9 }] : [],
        superseded_without_link: false, can_undo_supersede: false,
        settings: { status_change_authority: authority, status_change_note_required: false, accepted_text_policy: 'editable' }
      };
    }

    it('names admins and stewards, and the decision to remove the link from', () => {
      expect(undoSupersedeWhoText(rules('stewards')))
        .toBe('Only an admin or a steward can undo this by removing the link from FZV-057.');
      expect(undoSupersedeWhoText(rules('members')))
        .toBe('Only an admin or a steward can undo this by removing the link from FZV-057.');
    });

    it('names the owner too under owner and stewards', () => {
      expect(undoSupersedeWhoText(rules('owner_and_stewards')))
        .toBe("Only this decision's owner, an admin or a steward can undo this by removing the link from FZV-057.");
    });

    it('leaves out the link when no superseding decision is given', () => {
      expect(undoSupersedeWhoText(rules('stewards', false))).toBe('Only an admin or a steward can undo this.');
      expect(undoSupersedeWhoText(rules('owner_and_stewards', false)))
        .toBe("Only this decision's owner, an admin or a steward can undo this.");
    });
  });
});
