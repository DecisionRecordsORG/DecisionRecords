"""
The Teams tab's create route in app.py goes through decision_lifecycle.py:
a `created` history entry with channel 'teams', the next number of the
organisation and, as before, no updated_by (Enterprise Edition).
"""
import os

import pytest

from models import ArchitectureDecision, DecisionHistory

try:
    from tests.test_teams_tab_auth import (  # noqa: F401  (fixtures)
        ALICE, EE_TESTS_ENABLED, client, real_app, tab_headers, tab_token_for, two_orgs,
    )
except ImportError:
    EE_TESTS_ENABLED = False

pytestmark = pytest.mark.skipif(
    not EE_TESTS_ENABLED or os.environ.get('DECISION_RECORDS_EDITION', 'community') != 'enterprise',
    reason='Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules',
)


def test_tab_create_writes_a_created_entry(client, two_orgs):
    tenant_a, _ = two_orgs
    response = client.post('/api/teams/tab/decisions', headers=tab_headers(tab_token_for(ALICE)),
                           json={'title': 'From the tab', 'status': 'accepted'})
    assert response.status_code == 201, response.get_json()

    decision = ArchitectureDecision.query.filter_by(title='From the tab').one()
    assert decision.tenant_id == tenant_a.id
    assert decision.decision_number == 2
    assert decision.updated_by_id is None
    [entry] = DecisionHistory.query.filter_by(decision_id=decision.id).all()
    assert (entry.event_type, entry.channel, entry.new_status) == ('created', 'teams', 'accepted')
    assert entry.changed_by_id == decision.created_by_id == decision.owner_id
