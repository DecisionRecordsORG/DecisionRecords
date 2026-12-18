"""
Tests for MCP (Model Context Protocol) server implementation (Enterprise Edition).

Tests cover:
1. Tool definitions in ee/backend/ai/mcp/tools.py
2. MCP server handler in ee/backend/ai/mcp/server.py
3. MCP API endpoint in app.py

Note: These tests require Enterprise Edition modules from ee/backend/ai/
"""
import pytest
import json
from datetime import datetime, timedelta, timezone
from flask import Flask

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mcp_test_utils import mcp_space_id
from models import (
    db, User, Tenant, TenantMembership, SystemConfig, GlobalRole, MaturityState,
    AIApiKey, ArchitectureDecision, DecisionHistory, DecisionComment
)

# Enterprise Edition imports - skip tests if not available
try:
    from ee.backend.ai import AIConfig, AIApiKeyService
    from ee.backend.ai.mcp.tools import get_tools, get_tool_by_name, validate_tool_input, TOOLS
    from ee.backend.ai.mcp.server import MCPToolHandler, authenticate_mcp_request, handle_mcp_request
    EE_AVAILABLE = True
except ImportError:
    EE_AVAILABLE = False
    AIConfig = None
    AIApiKeyService = None
    get_tools = None
    get_tool_by_name = None
    validate_tool_input = None
    TOOLS = None
    MCPToolHandler = None
    authenticate_mcp_request = None
    handle_mcp_request = None

EE_TESTS_ENABLED = EE_AVAILABLE and os.environ.get('DECISION_RECORDS_EDITION', 'community') == 'enterprise'
pytestmark = pytest.mark.skipif(
    not EE_TESTS_ENABLED,
    reason="Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules",
)


# ============================================================================
# TOOLS.PY TESTS
# ============================================================================

class TestGetTools:
    """Test get_tools() function."""

    def test_get_tools_returns_list(self, app, session):
        """get_tools returns a list."""
        tools = get_tools()
        assert isinstance(tools, list)

    def test_get_tools_returns_correct_number(self, app, session):
        """get_tools returns all relationship-aware MCP tools."""
        tools = get_tools()
        assert len(tools) == 15

    def test_get_tools_returns_expected_tool_names(self, app, session):
        """get_tools returns tools with expected names."""
        tools = get_tools()
        tool_names = [t['name'] for t in tools]
        expected_names = [
            'search_decisions',
            'get_decision',
            'list_decisions',
            'list_spaces',
            'create_decision',
            'get_decision_history',
            'list_decision_comments',
            'add_decision_comment',
            'get_relationship_catalog',
            'get_decision_template',
            'list_decision_relationships',
            'link_decisions',
            'supersede_decision',
            'update_decision_status',
            'unlink_decisions',
        ]
        assert tool_names == expected_names

    def test_get_tools_each_tool_has_required_fields(self, app, session):
        """Each tool has name, description, and inputSchema."""
        tools = get_tools()
        for tool in tools:
            assert 'name' in tool
            assert 'description' in tool
            assert 'inputSchema' in tool

    def test_get_tools_input_schemas_are_valid(self, app, session):
        """Each tool's inputSchema has type object and properties."""
        tools = get_tools()
        for tool in tools:
            schema = tool['inputSchema']
            assert schema.get('type') == 'object'
            assert 'properties' in schema


class TestGetToolByName:
    """Test get_tool_by_name() function."""

    def test_get_tool_by_name_returns_correct_tool(self, app, session):
        """get_tool_by_name returns the correct tool for valid name."""
        tool = get_tool_by_name('search_decisions')
        assert tool is not None
        assert tool['name'] == 'search_decisions'

    def test_get_tool_by_name_returns_none_for_invalid(self, app, session):
        """get_tool_by_name returns None for invalid tool name."""
        tool = get_tool_by_name('invalid_tool_name')
        assert tool is None

    def test_get_tool_by_name_returns_none_for_empty(self, app, session):
        """get_tool_by_name returns None for empty string."""
        tool = get_tool_by_name('')
        assert tool is None

    def test_get_tool_by_name_is_case_sensitive(self, app, session):
        """get_tool_by_name is case sensitive."""
        tool = get_tool_by_name('SEARCH_DECISIONS')
        assert tool is None

    def test_get_tool_by_name_all_tools(self, app, session):
        """get_tool_by_name works for all defined tools."""
        for defined_tool in TOOLS:
            tool = get_tool_by_name(defined_tool['name'])
            assert tool is not None
            assert tool['name'] == defined_tool['name']


class TestValidateToolInput:
    """Test validate_tool_input() function."""

    def test_validate_unknown_tool_returns_error(self, app, session):
        """validate_tool_input returns error for unknown tool."""
        error = validate_tool_input('unknown_tool', {})
        assert error is not None
        assert 'Unknown tool' in error

    def test_validate_search_decisions_valid(self, app, session):
        """validate_tool_input returns None for valid search_decisions input."""
        error = validate_tool_input('search_decisions', {'query': 'test'})
        assert error is None

    def test_validate_search_decisions_missing_query(self, app, session):
        """validate_tool_input returns error when query is missing."""
        error = validate_tool_input('search_decisions', {})
        assert error is not None
        assert 'Missing required field: query' in error

    def test_validate_search_decisions_null_query(self, app, session):
        """validate_tool_input returns error when query is None."""
        error = validate_tool_input('search_decisions', {'query': None})
        assert error is not None
        assert 'Missing required field: query' in error

    def test_validate_search_decisions_invalid_query_type(self, app, session):
        """validate_tool_input returns error for non-string query."""
        error = validate_tool_input('search_decisions', {'query': 123})
        assert error is not None
        assert "must be a string" in error

    def test_validate_search_decisions_invalid_status(self, app, session):
        """validate_tool_input returns error for invalid status enum."""
        error = validate_tool_input('search_decisions', {
            'query': 'test',
            'status': 'invalid_status'
        })
        assert error is not None
        assert 'must be one of' in error

    def test_validate_search_decisions_valid_status(self, app, session):
        """validate_tool_input accepts valid status enum values."""
        for status in ['proposed', 'accepted', 'archived', 'superseded']:
            error = validate_tool_input('search_decisions', {
                'query': 'test',
                'status': status
            })
            assert error is None

    def test_validate_search_decisions_limit_below_minimum(self, app, session):
        """validate_tool_input returns error for limit below minimum."""
        error = validate_tool_input('search_decisions', {
            'query': 'test',
            'limit': 0
        })
        assert error is not None
        assert 'at least 1' in error

    def test_validate_search_decisions_limit_above_maximum(self, app, session):
        """validate_tool_input returns error for limit above maximum."""
        error = validate_tool_input('search_decisions', {
            'query': 'test',
            'limit': 100
        })
        assert error is not None
        assert 'at most 50' in error

    def test_validate_get_decision_valid(self, app, session):
        """validate_tool_input returns None for valid get_decision input."""
        error = validate_tool_input('get_decision', {'id': '42'})
        assert error is None

    def test_validate_get_decision_missing_id(self, app, session):
        """validate_tool_input returns error when id is missing."""
        error = validate_tool_input('get_decision', {})
        assert error is not None
        assert 'Missing required field: id' in error

    def test_validate_list_decisions_valid_empty(self, app, session):
        """validate_tool_input returns None for list_decisions with no args."""
        error = validate_tool_input('list_decisions', {})
        assert error is None

    def test_validate_list_decisions_valid_with_all_params(self, app, session):
        """validate_tool_input returns None for list_decisions with all params."""
        error = validate_tool_input('list_decisions', {
            'status': 'accepted',
            'limit': 20,
            'offset': 10,
            'order_by': 'created_at',
            'order': 'desc'
        })
        assert error is None

    def test_validate_list_decisions_invalid_order_by(self, app, session):
        """validate_tool_input returns error for invalid order_by."""
        error = validate_tool_input('list_decisions', {
            'order_by': 'invalid_field'
        })
        assert error is not None
        assert 'must be one of' in error

    def test_validate_list_decisions_invalid_order(self, app, session):
        """validate_tool_input returns error for invalid order."""
        error = validate_tool_input('list_decisions', {
            'order': 'invalid'
        })
        assert error is not None
        assert 'must be one of' in error

    def test_validate_create_decision_valid(self, app, session):
        """validate_tool_input returns None for valid create_decision input."""
        error = validate_tool_input('create_decision', {
            'space_id': 1,
            'title': 'Test Decision',
            'context': 'Some context',
            'decision': 'The decision',
            'consequences': 'Expected consequences'
        })
        assert error is None

    def test_validate_create_decision_missing_required_fields(self, app, session):
        """validate_tool_input returns error for missing required fields."""
        for field in ['space_id', 'title', 'context', 'decision', 'consequences']:
            args = {
                'space_id': 1,
                'title': 'Test',
                'context': 'Context',
                'decision': 'Decision',
                'consequences': 'Consequences'
            }
            del args[field]
            error = validate_tool_input('create_decision', args)
            assert error is not None
            assert f'Missing required field: {field}' in error

    def test_validate_create_decision_title_max_length(self, app, session):
        """validate_tool_input returns error for title exceeding max length."""
        error = validate_tool_input('create_decision', {
            'space_id': 1,
            'title': 'x' * 256,  # maxLength is 255
            'context': 'Context',
            'decision': 'Decision',
            'consequences': 'Consequences'
        })
        assert error is not None
        assert 'exceeds maximum length' in error

    def test_validate_create_decision_valid_status(self, app, session):
        """validate_tool_input accepts valid status for create_decision."""
        for status in ['proposed', 'accepted']:
            error = validate_tool_input('create_decision', {
                'space_id': 1,
                'title': 'Test',
                'context': 'Context',
                'decision': 'Decision',
                'consequences': 'Consequences',
                'status': status
            })
            assert error is None

    def test_validate_create_decision_invalid_status(self, app, session):
        """validate_tool_input returns error for invalid status on create."""
        error = validate_tool_input('create_decision', {
            'space_id': 1,
            'title': 'Test',
            'context': 'Context',
            'decision': 'Decision',
            'consequences': 'Consequences',
            'status': 'archived'  # Not allowed for creation
        })
        assert error is not None
        assert 'must be one of' in error

    def test_validate_create_decision_accepts_supersedes_id(self, app, session):
        """create_decision accepts a supersedes_id helper argument."""
        error = validate_tool_input('create_decision', {
            'space_id': 1,
            'title': 'Test',
            'context': 'Context',
            'decision': 'Decision',
            'consequences': 'Consequences',
            'supersedes_id': 'ADR-42'
        })
        assert error is None

    def test_validate_get_decision_history_valid(self, app, session):
        """validate_tool_input returns None for valid get_decision_history input."""
        error = validate_tool_input('get_decision_history', {'id': 'ADR-42'})
        assert error is None

    def test_validate_get_decision_history_missing_id(self, app, session):
        """validate_tool_input returns error when id is missing."""
        error = validate_tool_input('get_decision_history', {})
        assert error is not None
        assert 'Missing required field: id' in error

    def test_validate_get_decision_history_with_limit(self, app, session):
        """validate_tool_input accepts valid limit for get_decision_history."""
        error = validate_tool_input('get_decision_history', {
            'id': '42',
            'limit': 50
        })
        assert error is None

    def test_validate_list_decision_comments_valid(self, app, session):
        """validate_tool_input returns None for valid list_decision_comments input."""
        error = validate_tool_input('list_decision_comments', {'id': 'ADR-42'})
        assert error is None

    def test_validate_list_decision_comments_invalid_order(self, app, session):
        """validate_tool_input returns error for invalid comment order."""
        error = validate_tool_input('list_decision_comments', {
            'id': '42',
            'order': 'newest'
        })
        assert error is not None
        assert 'must be one of' in error

    def test_validate_add_decision_comment_valid(self, app, session):
        """validate_tool_input returns None for valid add_decision_comment input."""
        error = validate_tool_input('add_decision_comment', {
            'id': '42',
            'body': 'This ADR needs a rollout note.'
        })
        assert error is None

    def test_validate_add_decision_comment_missing_body(self, app, session):
        """validate_tool_input returns error when comment body is missing."""
        error = validate_tool_input('add_decision_comment', {'id': '42'})
        assert error is not None
        assert 'Missing required field: body' in error

    def test_validate_add_decision_comment_body_max_length(self, app, session):
        """validate_tool_input returns error for comments over the max length."""
        error = validate_tool_input('add_decision_comment', {
            'id': '42',
            'body': 'x' * 10001
        })
        assert error is not None
        assert 'exceeds maximum length' in error

    def test_validate_allows_extra_fields(self, app, session):
        """validate_tool_input allows extra fields (ignores them)."""
        error = validate_tool_input('search_decisions', {
            'query': 'test',
            'extra_field': 'ignored'
        })
        assert error is None

    def test_validate_get_relationship_catalog_valid(self, app, session):
        error = validate_tool_input('get_relationship_catalog', {})
        assert error is None

    def test_validate_list_decision_relationships_requires_id(self, app, session):
        error = validate_tool_input('list_decision_relationships', {})
        assert error == 'Missing required field: id'

    def test_validate_link_decisions_requires_fields(self, app, session):
        error = validate_tool_input('link_decisions', {
            'source_decision_id': 'ADR-1',
            'target_decision_id': 'ADR-2',
            'relationship_type': 'related_to'
        })
        assert error is None

    def test_validate_supersede_decision_requires_fields(self, app, session):
        # Step 1b: notes is required (a supersede is a status change of the older decision)
        error = validate_tool_input('supersede_decision', {
            'source_decision_id': 'ADR-10',
            'target_decision_id': 'ADR-2'
        })
        assert error == 'Missing required field: notes'
        error = validate_tool_input('supersede_decision', {
            'source_decision_id': 'ADR-10',
            'target_decision_id': 'ADR-2',
            'notes': 'Replaced after the review'
        })
        assert error is None


# ============================================================================
# SERVER.PY - MCPToolHandler TESTS
# ============================================================================

class TestMCPToolHandlerExecuteTool:
    """Test MCPToolHandler.execute_tool() method."""

    @pytest.fixture
    def ai_enabled_tenant(self, session, sample_tenant):
        """Create a tenant with AI features enabled."""
        sample_tenant.ai_features_enabled = True
        sample_tenant.ai_external_access_enabled = True
        sample_tenant.ai_log_interactions = False  # Disable logging for simpler tests
        session.commit()
        return sample_tenant

    @pytest.fixture
    def api_key_with_read_scope(self, session, sample_user, ai_enabled_tenant, sample_membership):
        """Create an API key with read scope."""
        api_key, full_key = AIApiKeyService.create_key(
            sample_user, ai_enabled_tenant, 'Test Key',
            scopes=['read', 'search']
        )
        return api_key, full_key

    @pytest.fixture
    def api_key_with_write_scope(self, session, sample_user, ai_enabled_tenant, sample_membership):
        """Create an API key with write scope."""
        api_key, full_key = AIApiKeyService.create_key(
            sample_user, ai_enabled_tenant, 'Test Key',
            scopes=['read', 'search', 'write']
        )
        return api_key, full_key

    @pytest.fixture
    def handler_read_only(self, api_key_with_read_scope, ai_enabled_tenant, sample_user):
        """Create handler with read-only API key."""
        api_key, _ = api_key_with_read_scope
        return MCPToolHandler(api_key, ai_enabled_tenant, sample_user)

    @pytest.fixture
    def handler_with_write(self, api_key_with_write_scope, ai_enabled_tenant, sample_user):
        """Create handler with write-capable API key."""
        api_key, _ = api_key_with_write_scope
        return MCPToolHandler(api_key, ai_enabled_tenant, sample_user)

    def test_execute_unknown_tool_returns_error(self, app, session, handler_read_only):
        """execute_tool returns error for unknown tool."""
        success, result = handler_read_only.execute_tool('unknown_tool', {})
        assert success is False
        assert 'error' in result
        assert 'Unknown tool' in result['error']

    def test_execute_tool_validates_input(self, app, session, handler_read_only):
        """execute_tool validates input and returns error for invalid."""
        success, result = handler_read_only.execute_tool('search_decisions', {})
        assert success is False
        assert 'error' in result
        assert 'Missing required field' in result['error']

    def test_execute_search_decisions_success(self, app, session, handler_read_only, sample_decision):
        """execute_tool successfully searches decisions."""
        success, result = handler_read_only.execute_tool('search_decisions', {'query': 'Test'})
        assert success is True
        assert 'decisions' in result
        assert 'count' in result

    def test_execute_search_decisions_with_status_filter(self, app, session, handler_read_only, sample_decision):
        """execute_tool filters search by status."""
        success, result = handler_read_only.execute_tool('search_decisions', {
            'query': 'Test',
            'status': 'proposed'
        })
        assert success is True
        assert result['count'] >= 0

    def test_execute_search_decisions_respects_limit(self, app, session, handler_read_only, ai_enabled_tenant, sample_user):
        """execute_tool respects limit parameter."""
        # Create multiple decisions
        for i in range(5):
            decision = ArchitectureDecision(
                title=f'Test Decision {i}',
                context='Context',
                decision='Decision',
                consequences='Consequences',
                status='proposed',
                domain=ai_enabled_tenant.domain,
                tenant_id=ai_enabled_tenant.id,
                created_by_id=sample_user.id,
                decision_number=i + 1
            )
            session.add(decision)
        session.commit()

        success, result = handler_read_only.execute_tool('search_decisions', {
            'query': 'Test',
            'limit': 3
        })
        assert success is True
        assert len(result['decisions']) <= 3

    def test_execute_get_decision_success(self, app, session, handler_read_only, sample_decision):
        """execute_tool successfully gets a decision by ID."""
        success, result = handler_read_only.execute_tool('get_decision', {
            'id': str(sample_decision.id)
        })
        assert success is True
        assert result['id'] == sample_decision.id
        assert result['title'] == sample_decision.title

    def test_execute_get_decision_by_display_id(self, app, session, handler_read_only, sample_decision):
        """execute_tool finds decision by ADR-XXX format."""
        success, result = handler_read_only.execute_tool('get_decision', {
            'id': f'ADR-{sample_decision.decision_number}'
        })
        assert success is True
        assert result['id'] == sample_decision.id

    def test_execute_get_decision_not_found(self, app, session, handler_read_only):
        """execute_tool returns error for non-existent decision."""
        success, result = handler_read_only.execute_tool('get_decision', {
            'id': '99999'
        })
        assert success is False  # reported to the model as a tool error
        assert 'error' in result
        assert 'not found' in result['error']

    def test_execute_list_decisions_success(self, app, session, handler_read_only, sample_decision):
        """execute_tool successfully lists decisions."""
        success, result = handler_read_only.execute_tool('list_decisions', {})
        assert success is True
        assert 'decisions' in result
        assert 'total' in result
        assert 'offset' in result
        assert 'limit' in result

    def test_execute_list_decisions_with_pagination(self, app, session, handler_read_only, sample_decision):
        """execute_tool handles pagination parameters."""
        success, result = handler_read_only.execute_tool('list_decisions', {
            'limit': 10,
            'offset': 0
        })
        assert success is True
        assert result['limit'] == 10
        assert result['offset'] == 0

    def test_execute_list_decisions_with_ordering(self, app, session, handler_read_only, sample_decision):
        """execute_tool handles ordering parameters."""
        success, result = handler_read_only.execute_tool('list_decisions', {
            'order_by': 'created_at',
            'order': 'desc'
        })
        assert success is True

    def test_execute_create_decision_requires_write_scope(self, app, session, handler_read_only):
        """execute_tool returns error when write scope is missing."""
        success, result = handler_read_only.execute_tool('create_decision', {
            'space_id': mcp_space_id(handler_read_only.tenant.id),
            'title': 'New Decision',
            'context': 'Context',
            'decision': 'Decision text',
            'consequences': 'Consequences'
        })
        assert success is False
        assert 'error' in result
        assert 'write permission' in result['error']

    def test_execute_create_decision_success(self, app, session, handler_with_write, ai_enabled_tenant):
        """execute_tool successfully creates a decision with write scope."""
        success, result = handler_with_write.execute_tool('create_decision', {
            'space_id': mcp_space_id(handler_with_write.tenant.id),
            'title': 'New Decision',
            'context': 'Context for new decision',
            'decision': 'We decided to do X',
            'consequences': 'This will result in Y'
        })
        assert success is True
        assert 'message' in result
        assert 'decision' in result
        assert result['decision']['title'] == 'New Decision'

    def test_execute_create_decision_assigns_number(self, app, session, handler_with_write, ai_enabled_tenant):
        """execute_tool assigns sequential decision number."""
        # Create first decision
        success1, result1 = handler_with_write.execute_tool('create_decision', {
            'space_id': mcp_space_id(handler_with_write.tenant.id),
            'title': 'First Decision',
            'context': 'Context',
            'decision': 'Decision',
            'consequences': 'Consequences'
        })
        assert success1 is True

        # Create second decision
        success2, result2 = handler_with_write.execute_tool('create_decision', {
            'space_id': mcp_space_id(handler_with_write.tenant.id),
            'title': 'Second Decision',
            'context': 'Context',
            'decision': 'Decision',
            'consequences': 'Consequences'
        })
        assert success2 is True
        assert result2['decision']['decision_number'] == result1['decision']['decision_number'] + 1

    def test_execute_get_decision_history_success(self, app, session, handler_read_only, sample_decision):
        """execute_tool successfully gets decision history."""
        success, result = handler_read_only.execute_tool('get_decision_history', {
            'id': str(sample_decision.id)
        })
        assert success is True
        assert 'decision_id' in result
        assert 'history' in result
        assert isinstance(result['history'], list)

    def test_execute_get_decision_history_not_found(self, app, session, handler_read_only):
        """execute_tool returns error for non-existent decision history."""
        success, result = handler_read_only.execute_tool('get_decision_history', {
            'id': '99999'
        })
        assert success is False  # reported to the model as a tool error
        assert 'error' in result
        assert 'not found' in result['error']

    def test_execute_list_decision_comments_success(self, app, session, handler_read_only, sample_decision, ai_enabled_tenant, sample_user):
        """execute_tool successfully lists comments for a decision."""
        comment = DecisionComment(
            decision_id=sample_decision.id,
            tenant_id=ai_enabled_tenant.id,
            user_id=sample_user.id,
            body='Existing comment'
        )
        session.add(comment)
        session.commit()

        success, result = handler_read_only.execute_tool('list_decision_comments', {
            'id': str(sample_decision.id)
        })
        assert success is True
        assert result['decision_id'] == sample_decision.id
        assert result['count'] == 1
        assert result['comments'][0]['body'] == 'Existing comment'

    def test_execute_add_decision_comment_requires_write_scope(self, app, session, handler_read_only, sample_decision):
        """execute_tool returns error when adding a comment without write scope."""
        success, result = handler_read_only.execute_tool('add_decision_comment', {
            'id': str(sample_decision.id),
            'body': 'Needs write permission'
        })
        assert success is False
        assert 'write permission' in result['error']

    def test_execute_add_decision_comment_success(self, app, session, handler_with_write, sample_decision):
        """execute_tool successfully adds a comment with write scope."""
        success, result = handler_with_write.execute_tool('add_decision_comment', {
            'id': str(sample_decision.id),
            'body': 'This should be discussed with platform owners.'
        })
        assert success is True
        assert result['decision_id'] == sample_decision.id
        assert result['comment']['body'] == 'This should be discussed with platform owners.'
        assert DecisionComment.query.filter_by(decision_id=sample_decision.id).count() == 1

    def test_execute_add_decision_comment_records_the_mcp_channel(self, app, session, handler_with_write,
                                                                   sample_decision, sample_user):
        """A comment added through MCP goes through decision_comments and says where it came from,
        so the web decision page can show "via an AI client"."""
        import decision_comments
        success, result = handler_with_write.execute_tool('add_decision_comment', {
            'id': str(sample_decision.id), 'body': 'Checked against the supplier list.'})
        assert success is True
        assert result['comment']['channel'] == 'mcp'
        stored = DecisionComment.query.filter_by(decision_id=sample_decision.id).one()
        assert stored.channel == 'mcp' and stored.user_id == sample_user.id
        [web] = decision_comments.comments_payload(sample_decision, sample_user)
        assert web['channel'] == 'mcp' and web['can_delete'] is True

        success, listed = handler_with_write.execute_tool('list_decision_comments', {'id': str(sample_decision.id)})
        assert success is True and listed['comments'][0]['channel'] == 'mcp'

    def test_execute_add_decision_comment_says_nothing_was_posted_when_refused(
            self, app, session, handler_with_write, sample_decision, monkeypatch):
        """A refusal from decision_comments ends with "Nothing was posted." (The tool's input schema
        stops text over 10,000 characters first; a lower limit shows the module's own refusal.)"""
        import decision_comments
        monkeypatch.setattr(decision_comments, 'MAX_LENGTH', 5)
        success, result = handler_with_write.execute_tool('add_decision_comment', {
            'id': str(sample_decision.id), 'body': 'longer than five'})
        assert success is False
        assert result['error'].endswith('Nothing was posted.')
        assert DecisionComment.query.filter_by(decision_id=sample_decision.id).count() == 0

    def test_execute_add_decision_comment_limit_counts_what_was_written(self, app, session, handler_with_write,
                                                                      sample_decision):
        """The same limit as the web app, counted on what was written (escaping makes "<" longer)."""
        import decision_comments
        success, result = handler_with_write.execute_tool('add_decision_comment', {
            'id': str(sample_decision.id), 'body': '<' * decision_comments.MAX_LENGTH})
        assert success is True, 'escaping does not count against the limit'
        assert result['comment']['body'] == '&lt;' * decision_comments.MAX_LENGTH
        assert DecisionComment.query.filter_by(decision_id=sample_decision.id).count() == 1

    def test_execute_get_relationship_catalog(self, app, session, handler_read_only):
        success, result = handler_read_only.execute_tool('get_relationship_catalog', {})
        assert success is True
        assert any(pack['id'] == 'core' for pack in result['packs'])
        assert any(relationship_type['key'] == 'supersedes' for relationship_type in result['types'])

    def test_execute_create_decision_with_supersedes(self, app, session, handler_with_write, ai_enabled_tenant, sample_user):
        target = ArchitectureDecision(
            title='Legacy decision',
            context='Context',
            decision='Decision',
            status='accepted',
            consequences='Consequences',
            domain=ai_enabled_tenant.domain,
            tenant_id=ai_enabled_tenant.id,
            created_by_id=sample_user.id,
            decision_number=1
        )
        session.add(target)
        session.commit()

        success, result = handler_with_write.execute_tool('create_decision', {
            'space_id': mcp_space_id(handler_with_write.tenant.id),
            'title': 'Replacement decision',
            'context': 'Context',
            'decision': 'Decision',
            'consequences': 'Consequences',
            'status': 'accepted',
            'supersedes_id': str(target.id)
        })

        assert success is True
        session.refresh(target)
        assert target.status == 'superseded'
        assert result['decision']['outgoing_relationships'][0]['relationship_type'] == 'supersedes'

    def test_execute_list_decision_relationships(self, app, session, handler_with_write, ai_enabled_tenant, sample_user):
        source = ArchitectureDecision(
            title='Source decision',
            context='Context',
            decision='Decision',
            status='accepted',
            consequences='Consequences',
            domain=ai_enabled_tenant.domain,
            tenant_id=ai_enabled_tenant.id,
            created_by_id=sample_user.id,
            decision_number=10
        )
        target = ArchitectureDecision(
            title='Target decision',
            context='Context',
            decision='Decision',
            status='accepted',
            consequences='Consequences',
            domain=ai_enabled_tenant.domain,
            tenant_id=ai_enabled_tenant.id,
            created_by_id=sample_user.id,
            decision_number=11
        )
        session.add_all([source, target])
        session.commit()

        success, link_result = handler_with_write.execute_tool('link_decisions', {
            'source_decision_id': str(source.id),
            'target_decision_id': str(target.id),
            'relationship_type': 'related_to'
        })
        assert success is True

        success, result = handler_with_write.execute_tool('list_decision_relationships', {
            'id': str(source.id)
        })
        assert success is True
        assert len(result['outgoing_relationships']) == 1
        assert result['outgoing_relationships'][0]['relationship_type'] == 'related_to'

    def test_execute_supersede_decision(self, app, session, handler_with_write, ai_enabled_tenant, sample_user):
        source = ArchitectureDecision(
            title='Replacement decision',
            context='Context',
            decision='Decision',
            status='accepted',
            consequences='Consequences',
            domain=ai_enabled_tenant.domain,
            tenant_id=ai_enabled_tenant.id,
            created_by_id=sample_user.id,
            decision_number=20
        )
        target = ArchitectureDecision(
            title='Legacy decision',
            context='Context',
            decision='Decision',
            status='accepted',
            consequences='Consequences',
            domain=ai_enabled_tenant.domain,
            tenant_id=ai_enabled_tenant.id,
            created_by_id=sample_user.id,
            decision_number=21
        )
        session.add_all([source, target])
        session.commit()

        success, result = handler_with_write.execute_tool('supersede_decision', {
            'source_decision_id': str(source.id),
            'target_decision_id': str(target.id),
            'notes': 'Replaced after the review'
        })
        assert success is True
        session.refresh(target)
        assert target.status == 'superseded'
        assert result['decision']['outgoing_relationships'][0]['relationship_type'] == 'supersedes'


class TestAuthenticateMCPRequest:
    """Test authenticate_mcp_request() function."""

    @pytest.fixture
    def enable_mcp(self, session):
        """Enable MCP at system level."""
        SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
        SystemConfig.set(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, 'true')
        session.commit()

    @pytest.fixture
    def ai_enabled_tenant(self, session, sample_tenant):
        """Create a tenant with AI features enabled."""
        sample_tenant.ai_features_enabled = True
        sample_tenant.ai_external_access_enabled = True
        session.commit()
        return sample_tenant

    def test_authenticate_returns_error_when_ai_disabled(self, app, session):
        """authenticate_mcp_request returns error when AI is disabled."""
        success, handler, error = authenticate_mcp_request('adr_test_key')
        assert success is False
        assert handler is None
        assert 'AI features are not enabled' in error

    def test_authenticate_returns_error_when_mcp_disabled(self, app, session):
        """authenticate_mcp_request returns error when MCP is disabled."""
        SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
        session.commit()

        success, handler, error = authenticate_mcp_request('adr_test_key')
        assert success is False
        assert handler is None
        assert 'MCP server is not enabled' in error

    def test_authenticate_returns_error_for_invalid_key(self, app, session, enable_mcp):
        """authenticate_mcp_request returns error for invalid API key."""
        success, handler, error = authenticate_mcp_request('adr_invalid_key')
        assert success is False
        assert handler is None
        assert 'Invalid or expired API key' in error

    def test_authenticate_returns_error_when_tenant_ai_disabled(
        self, app, session, enable_mcp, sample_user, sample_tenant, sample_membership
    ):
        """authenticate_mcp_request returns error when tenant AI is disabled."""
        api_key, full_key = AIApiKeyService.create_key(
            sample_user, sample_tenant, 'Test Key'
        )
        success, handler, error = authenticate_mcp_request(full_key)
        assert success is False
        assert handler is None
        assert 'AI features are not enabled for this organization' in error

    def test_authenticate_returns_error_when_user_opted_out(
        self, app, session, enable_mcp, sample_user, ai_enabled_tenant, sample_membership
    ):
        """authenticate_mcp_request returns error when user opted out."""
        sample_membership.ai_opt_out = True
        session.commit()

        api_key, full_key = AIApiKeyService.create_key(
            sample_user, ai_enabled_tenant, 'Test Key'
        )
        success, handler, error = authenticate_mcp_request(full_key)
        assert success is False
        assert handler is None
        assert 'switched off AI Processing' in error

    def test_authenticate_success(
        self, app, session, enable_mcp, sample_user, ai_enabled_tenant, sample_membership
    ):
        """authenticate_mcp_request succeeds with valid key and config."""
        api_key, full_key = AIApiKeyService.create_key(
            sample_user, ai_enabled_tenant, 'Test Key'
        )
        success, handler, error = authenticate_mcp_request(full_key)
        assert success is True
        assert handler is not None
        assert error is None
        assert isinstance(handler, MCPToolHandler)


class TestHandleMCPRequest:
    """Test handle_mcp_request() function."""

    @pytest.fixture
    def enable_mcp(self, session):
        """Enable MCP at system level."""
        SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
        SystemConfig.set(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, 'true')
        session.commit()

    @pytest.fixture
    def ai_enabled_tenant(self, session, sample_tenant):
        """Create a tenant with AI features enabled."""
        sample_tenant.ai_features_enabled = True
        sample_tenant.ai_external_access_enabled = True
        sample_tenant.ai_log_interactions = False
        session.commit()
        return sample_tenant

    @pytest.fixture
    def valid_api_key(self, session, sample_user, ai_enabled_tenant, sample_membership):
        """Create a valid API key."""
        api_key, full_key = AIApiKeyService.create_key(
            sample_user, ai_enabled_tenant, 'Test Key',
            scopes=['read', 'search', 'write']
        )
        return full_key

    def test_handle_request_auth_error(self, app, session, enable_mcp):
        """handle_mcp_request returns error for invalid API key."""
        response = handle_mcp_request(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            'adr_invalid_key'
        )
        assert response['jsonrpc'] == '2.0'
        assert response['id'] == 1
        assert 'error' in response

    def test_handle_request_tools_list(
        self, app, session, enable_mcp, valid_api_key
    ):
        """handle_mcp_request returns tools list for tools/list method."""
        response = handle_mcp_request(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            valid_api_key
        )
        assert response['jsonrpc'] == '2.0'
        assert response['id'] == 1
        assert 'result' in response
        assert 'tools' in response['result']
        assert len(response['result']['tools']) == 15

    def test_handle_request_server_discover(
        self, app, session, enable_mcp, valid_api_key
    ):
        """server/discover (revision 2026-07-28) lists the supported revisions and capabilities."""
        response = handle_mcp_request(
            {
                'jsonrpc': '2.0', 'id': 1, 'method': 'server/discover',
                'params': {'_meta': {
                    'io.modelcontextprotocol/protocolVersion': '2026-07-28',
                    'io.modelcontextprotocol/clientCapabilities': {},
                }},
            },
            valid_api_key
        )
        assert response['jsonrpc'] == '2.0'
        assert response['id'] == 1
        result = response['result']
        assert result['resultType'] == 'complete'
        assert result['supportedVersions'][0] == '2026-07-28'
        assert '2025-11-25' in result['supportedVersions']
        assert result['capabilities']['tools'] == {'listChanged': False}

    def test_handle_request_tools_call_success(
        self, app, session, enable_mcp, valid_api_key, sample_decision
    ):
        """handle_mcp_request executes tool for tools/call method."""
        response = handle_mcp_request(
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'search_decisions',
                    'arguments': {'query': 'Test'}
                }
            },
            valid_api_key
        )
        assert response['jsonrpc'] == '2.0'
        assert response['id'] == 1
        assert 'result' in response
        assert 'content' in response['result']
        assert response['result']['content'][0]['type'] == 'text'

    def test_handle_request_tools_call_error(
        self, app, session, enable_mcp, valid_api_key
    ):
        """An unknown tool is a protocol error: Invalid params."""
        response = handle_mcp_request(
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'unknown_tool',
                    'arguments': {}
                }
            },
            valid_api_key
        )
        assert response['jsonrpc'] == '2.0'
        assert response['id'] == 1
        assert response['error']['code'] == -32602
        assert response['error']['message'] == 'Unknown tool: unknown_tool'

    def test_handle_request_unknown_method(
        self, app, session, enable_mcp, valid_api_key
    ):
        """handle_mcp_request returns error for unknown method."""
        response = handle_mcp_request(
            {'jsonrpc': '2.0', 'id': 1, 'method': 'unknown/method'},
            valid_api_key
        )
        assert response['jsonrpc'] == '2.0'
        assert response['id'] == 1
        assert 'error' in response
        assert response['error']['code'] == -32601
        assert 'Method not found' in response['error']['message']

    def test_handle_request_preserves_request_id(
        self, app, session, enable_mcp, valid_api_key
    ):
        """handle_mcp_request preserves request ID in response."""
        for request_id in [1, 'abc', 123, 0]:
            response = handle_mcp_request(
                {'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/list'},
                valid_api_key
            )
            assert response['id'] == request_id
            assert 'result' in response

    def test_handle_request_refuses_a_null_id(
        self, app, session, enable_mcp, valid_api_key
    ):
        """MCP does not allow a null request id."""
        response = handle_mcp_request(
            {'jsonrpc': '2.0', 'id': None, 'method': 'tools/list'},
            valid_api_key
        )
        assert response['id'] is None
        assert response['error']['code'] == -32600



# ============================================================================
# APP.PY - MCP API ENDPOINT TESTS
# ============================================================================

# NOTE: These tests require FLASK_ENV=testing to be set before the app module
# is first imported to bypass Cloudflare security middleware. We use a module-level
# setup to ensure the environment is configured correctly.


def _ensure_testing_env():
    """Ensure testing environment is set before app import."""
    if os.environ.get('FLASK_ENV') != 'testing':
        os.environ['FLASK_ENV'] = 'testing'
        os.environ['TESTING'] = 'True'


# Set testing environment at module load time
_ensure_testing_env()


class TestMCPAPIEndpoint:
    """Test the /api/mcp endpoint in app.py.

    These tests verify the HTTP layer of the MCP endpoint including:
    - Authorization header validation
    - JSON parsing
    - System configuration checks
    - Proper HTTP status codes
    """

    @pytest.fixture
    def mcp_app(self):
        """Create app with MCP endpoint."""
        _ensure_testing_env()

        # Import the full app to test the actual endpoint
        import app as flask_app
        flask_app.app.config['TESTING'] = True
        flask_app.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
        flask_app.app.config['WTF_CSRF_ENABLED'] = False

        with flask_app.app.app_context():
            db.create_all()
            yield flask_app.app
            db.drop_all()

    @pytest.fixture
    def mcp_client(self, mcp_app):
        """Create test client."""
        return mcp_app.test_client()

    @pytest.fixture
    def enable_mcp_system(self, mcp_app):
        """Enable MCP at system level."""
        with mcp_app.app_context():
            SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
            SystemConfig.set(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, 'true')
            db.session.commit()

    @pytest.fixture
    def mcp_tenant_and_key(self, mcp_app, enable_mcp_system):
        """Create tenant with AI enabled and API key."""
        with mcp_app.app_context():
            tenant = Tenant(
                domain='test.com',
                name='Test Corp',
                status='active',
                maturity_state=MaturityState.BOOTSTRAP,
                ai_features_enabled=True, ai_external_access_enabled=True,
                ai_log_interactions=False
            )
            db.session.add(tenant)
            db.session.flush()

            user = User(
                email='test@test.com',
                sso_domain='test.com',
                auth_type='local',
                email_verified=True
            )
            user.set_name(first_name='Test', last_name='User')
            db.session.add(user)
            db.session.flush()

            membership = TenantMembership(
                user_id=user.id,
                tenant_id=tenant.id,
                global_role=GlobalRole.USER
            )
            db.session.add(membership)
            db.session.commit()

            api_key, full_key = AIApiKeyService.create_key(
                user, tenant, 'Test Key',
                scopes=['read', 'search', 'write']
            )

            # Create a sample decision
            decision = ArchitectureDecision(
                title='Test Decision',
                context='Test context',
                decision='Test decision',
                consequences='Test consequences',
                status='proposed',
                domain=tenant.domain,
                tenant_id=tenant.id,
                created_by_id=user.id,
                decision_number=1
            )
            db.session.add(decision)
            db.session.commit()

            return tenant, user, full_key

    def test_missing_authorization_header(self, mcp_client, enable_mcp_system):
        """Returns 401 when Authorization header is missing."""
        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
        )
        assert response.status_code == 401
        data = response.get_json()
        assert 'error' in data
        assert 'Authorization header' in data['error']['message']

    def test_invalid_authorization_header_format(self, mcp_client, enable_mcp_system):
        """Returns 401 when Authorization header format is wrong."""
        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            headers={'Authorization': 'Basic abc123'}
        )
        assert response.status_code == 401
        data = response.get_json()
        assert 'error' in data
        assert 'Authorization header' in data['error']['message']

    def test_invalid_api_key(self, mcp_client, enable_mcp_system):
        """A wrong API key is 401 with a Bearer challenge, and the request id is echoed."""
        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            headers={'Authorization': 'Bearer adr_invalid_key_12345'}
        )
        assert response.status_code == 401
        assert response.headers['WWW-Authenticate'].startswith('Bearer')
        data = response.get_json()
        assert data['id'] == 1
        assert data['error']['code'] == 401
        assert 'Invalid or expired API key' in data['error']['message']

    def test_get_is_not_allowed(self, mcp_client, enable_mcp_system):
        """The server sends nothing on its own, so there is no GET stream: 405."""
        response = mcp_client.get('/api/mcp', headers={'Accept': 'text/event-stream'})
        assert response.status_code == 405
        assert response.headers['Allow'] == 'POST'

    def test_get_and_delete_are_not_allowed_with_a_key(self, mcp_client, mcp_tenant_and_key):
        """GET (stream) and DELETE (end session) are answered 405, as the transport allows."""
        _, _, api_key = mcp_tenant_and_key
        headers = {'Authorization': f'Bearer {api_key}', 'Accept': 'text/event-stream'}
        for call in (mcp_client.get, mcp_client.delete):
            response = call('/api/mcp', headers=headers)
            assert response.status_code == 405
            assert response.headers['Allow'] == 'POST'
            assert not response.content_type.startswith('text/event-stream')

    def test_invalid_json_body(self, mcp_client, enable_mcp_system, mcp_tenant_and_key):
        """Returns 400 when request body is not valid JSON."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            data='not valid json',
            content_type='application/json',
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 400
        data = response.get_json()
        # Flask's built-in error handler returns a simple error message
        # when JSON parsing fails before reaching our endpoint
        assert 'error' in data

    def test_ai_features_disabled(self, mcp_client, mcp_app):
        """A switched-off installation is 403, and the message says who can switch it on."""
        with mcp_app.app_context():
            # Make sure AI is disabled
            SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'false')
            db.session.commit()

        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            headers={'Authorization': 'Bearer adr_test_key'}
        )
        assert response.status_code == 403
        data = response.get_json()
        assert data['id'] == 1
        assert data['error']['code'] == 403
        assert 'AI features are not enabled' in data['error']['message']
        assert 'super admin' in data['error']['message']

    def test_mcp_server_disabled(self, mcp_client, mcp_app):
        """A switched-off MCP server is 403."""
        with mcp_app.app_context():
            SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
            SystemConfig.set(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, 'false')
            db.session.commit()

        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            headers={'Authorization': 'Bearer adr_test_key'}
        )
        assert response.status_code == 403
        data = response.get_json()
        assert data['error']['code'] == 403
        assert 'MCP server is not enabled' in data['error']['message']

    def test_tools_list_request_success(self, mcp_client, mcp_tenant_and_key):
        """Successfully returns tools list."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        assert 'tools' in data['result']
        assert len(data['result']['tools']) == 15
        # A request without protocol metadata is served under the earlier revisions.
        assert 'resultType' not in data['result']

    def test_initialize_legacy_protocol_is_stateless(self, mcp_client, mcp_tenant_and_key):
        """initialize negotiates the earlier revision and hands out no session."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'initialize',
                'params': {
                    'protocolVersion': '2025-11-25'
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['result']['protocolVersion'] == '2025-11-25'
        assert data['result']['capabilities'] == {'tools': {'listChanged': False}}
        assert data['result']['serverInfo']['name'] == 'decision-records'
        assert 'Mcp-Session-Id' not in response.headers

    def test_modern_protocol_does_not_emit_session_header(self, mcp_client, mcp_tenant_and_key):
        """Current stateless MCP requests should not receive a session header."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list',
                'params': {'_meta': {
                    'io.modelcontextprotocol/protocolVersion': '2026-07-28',
                    'io.modelcontextprotocol/clientCapabilities': {},
                }},
            },
            headers={
                'Authorization': f'Bearer {api_key}',
                'MCP-Protocol-Version': '2026-07-28',
                'Mcp-Method': 'tools/list',
                'Mcp-Session-Id': 'left-over-from-an-older-client',
            }
        )
        assert response.status_code == 200
        assert response.get_json()['result']['resultType'] == 'complete'
        assert 'Mcp-Session-Id' not in response.headers

    def test_unsupported_protocol_version_returns_400(self, mcp_client, mcp_tenant_and_key):
        """Unsupported protocol versions are rejected explicitly."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            headers={
                'Authorization': f'Bearer {api_key}',
                'MCP-Protocol-Version': '2099-01-01'
            }
        )
        assert response.status_code == 400
        data = response.get_json()
        assert data['error']['code'] == -32022
        assert data['error']['data']['requested'] == '2099-01-01'
        assert '2026-07-28' in data['error']['data']['supported']
        assert '2025-11-25' in data['error']['data']['supported']

    def test_mcp_method_header_does_not_replace_the_body_method(self, mcp_client, mcp_tenant_and_key):
        """The body is the request; a header cannot supply a missing JSON-RPC method."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1},
            headers={
                'Authorization': f'Bearer {api_key}',
                'Mcp-Method': 'tools/list'
            }
        )
        assert response.status_code == 400
        assert response.get_json()['error']['code'] == -32600

    def test_server_discover_request_success(self, mcp_client, mcp_tenant_and_key):
        """server/discover answers in the shape revision 2026-07-28 defines."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0', 'id': 1, 'method': 'server/discover',
                'params': {'_meta': {
                    'io.modelcontextprotocol/protocolVersion': '2026-07-28',
                    'io.modelcontextprotocol/clientCapabilities': {},
                }},
            },
            headers={
                'Authorization': f'Bearer {api_key}',
                'MCP-Protocol-Version': '2026-07-28',
                'Mcp-Method': 'server/discover',
            }
        )
        assert response.status_code == 200
        result = response.get_json()['result']
        assert result['resultType'] == 'complete'
        assert result['supportedVersions'] == ['2026-07-28', '2025-11-25', '2025-06-18', '2025-03-26']
        assert result['capabilities'] == {'tools': {'listChanged': False}}
        assert result['_meta']['io.modelcontextprotocol/serverInfo']['name'] == 'decision-records'
        assert result['ttlMs'] >= 0
        assert result['cacheScope'] in ('public', 'private')

    def test_tools_call_search_decisions(self, mcp_client, mcp_tenant_and_key):
        """Successfully calls search_decisions tool."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'search_decisions',
                    'arguments': {'query': 'Test'}
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        content = json.loads(data['result']['content'][0]['text'])
        assert 'decisions' in content

    def test_tools_call_get_decision(self, mcp_client, mcp_tenant_and_key):
        """Successfully calls get_decision tool."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'get_decision',
                    'arguments': {'id': '1'}
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        content = json.loads(data['result']['content'][0]['text'])
        assert 'title' in content or 'error' in content

    def test_tools_call_list_decisions(self, mcp_client, mcp_tenant_and_key):
        """Successfully calls list_decisions tool."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'list_decisions',
                    'arguments': {}
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        content = json.loads(data['result']['content'][0]['text'])
        assert 'decisions' in content
        assert 'total' in content

    def test_tools_call_create_decision(self, mcp_client, mcp_tenant_and_key):
        """Successfully calls create_decision tool."""
        _, _, api_key = mcp_tenant_and_key
        space_id = mcp_space_id(Tenant.query.filter_by(domain='test.com').one().id)
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'create_decision',
                    'arguments': {
                        'space_id': space_id,
                        'title': 'New Decision via MCP',
                        'context': 'Created during test',
                        'decision': 'Test decision text',
                        'consequences': 'Test consequences'
                    }
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        content = json.loads(data['result']['content'][0]['text'])
        assert 'decision' in content
        assert content['decision']['title'] == 'New Decision via MCP'

    def test_tools_call_get_relationship_catalog(self, mcp_client, mcp_tenant_and_key):
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'get_relationship_catalog',
                    'arguments': {}
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        content = json.loads(data['result']['content'][0]['text'])
        assert any(pack['id'] == 'core' for pack in content['packs'])

    def test_tools_call_list_decision_relationships(self, mcp_client, mcp_tenant_and_key):
        _, _, api_key = mcp_tenant_and_key
        with mcp_client.application.app_context():
            tenant = Tenant.query.filter_by(domain='test.com').first()
            user = User.query.filter_by(email='test@test.com').first()
            target = ArchitectureDecision(
                title='Target Decision',
                context='Context',
                decision='Decision',
                consequences='Consequences',
                status='accepted',
                domain=tenant.domain,
                tenant_id=tenant.id,
                created_by_id=user.id,
                decision_number=2
            )
            db.session.add(target)
            db.session.commit()

        link_response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'link_decisions',
                    'arguments': {
                        'source_decision_id': '1',
                        'target_decision_id': '2',
                        'relationship_type': 'related_to'
                    }
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert link_response.status_code == 200

        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 2,
                'method': 'tools/call',
                'params': {
                    'name': 'list_decision_relationships',
                    'arguments': {'id': '1'}
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        content = json.loads(data['result']['content'][0]['text'])
        assert len(content['outgoing_relationships']) == 1

    def test_tools_call_supersede_decision(self, mcp_client, mcp_tenant_and_key):
        _, _, api_key = mcp_tenant_and_key
        with mcp_client.application.app_context():
            tenant = Tenant.query.filter_by(domain='test.com').first()
            user = User.query.filter_by(email='test@test.com').first()
            target = ArchitectureDecision(
                title='Legacy Decision',
                context='Context',
                decision='Decision',
                consequences='Consequences',
                status='accepted',
                domain=tenant.domain,
                tenant_id=tenant.id,
                created_by_id=user.id,
                decision_number=2
            )
            db.session.add(target)
            db.session.commit()

        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'supersede_decision',
                    'arguments': {
                        'source_decision_id': '1',
                        'target_decision_id': '2',
                        'notes': 'Replaced after the review'
                    }
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        content = json.loads(data['result']['content'][0]['text'])
        assert content['decision']['outgoing_relationships'][0]['relationship_type'] == 'supersedes'

    def test_tools_call_get_decision_history(self, mcp_client, mcp_tenant_and_key):
        """Successfully calls get_decision_history tool."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'get_decision_history',
                    'arguments': {'id': '1'}
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        content = json.loads(data['result']['content'][0]['text'])
        assert 'history' in content or 'error' in content

    def test_tools_call_add_decision_comment(self, mcp_client, mcp_tenant_and_key):
        """Successfully calls add_decision_comment tool."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'add_decision_comment',
                    'arguments': {
                        'id': '1',
                        'body': 'Comment created through MCP.'
                    }
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        content = json.loads(data['result']['content'][0]['text'])
        assert content['comment']['body'] == 'Comment created through MCP.'

    def test_tools_call_list_decision_comments(self, mcp_client, mcp_tenant_and_key):
        """Successfully calls list_decision_comments tool."""
        _, _, api_key = mcp_tenant_and_key

        mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'add_decision_comment',
                    'arguments': {
                        'id': '1',
                        'body': 'Comment to list through MCP.'
                    }
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )

        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 2,
                'method': 'tools/call',
                'params': {
                    'name': 'list_decision_comments',
                    'arguments': {'id': '1'}
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'result' in data
        content = json.loads(data['result']['content'][0]['text'])
        assert content['count'] == 1
        assert content['comments'][0]['body'] == 'Comment to list through MCP.'

    def test_unknown_method_is_a_json_rpc_error_for_earlier_revisions(self, mcp_client, mcp_tenant_and_key):
        """Earlier revisions read HTTP 404 as "session ended", so the error travels with 200."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'unknown/method'},
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert data['error']['code'] == -32601
        assert 'Method not found' in data['error']['message']

    def test_unknown_method_returns_404_for_the_current_revision(self, mcp_client, mcp_tenant_and_key):
        """Revision 2026-07-28: an unknown method is 404 with a JSON-RPC error body."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0', 'id': 1, 'method': 'unknown/method',
                'params': {'_meta': {
                    'io.modelcontextprotocol/protocolVersion': '2026-07-28',
                    'io.modelcontextprotocol/clientCapabilities': {},
                }},
            },
            headers={
                'Authorization': f'Bearer {api_key}',
                'MCP-Protocol-Version': '2026-07-28',
                'Mcp-Method': 'unknown/method',
            }
        )
        assert response.status_code == 404
        data = response.get_json()
        assert data['error']['code'] == -32601
        assert 'Method not found' in data['error']['message']

    def test_tool_validation_error_is_a_tool_result_with_is_error(self, mcp_client, mcp_tenant_and_key):
        """A bad argument goes back as a result with isError, so the model can read and fix it."""
        _, _, api_key = mcp_tenant_and_key
        response = mcp_client.post(
            '/api/mcp',
            json={
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'tools/call',
                'params': {
                    'name': 'search_decisions',
                    'arguments': {}  # Missing required 'query'
                }
            },
            headers={'Authorization': f'Bearer {api_key}'}
        )
        assert response.status_code == 200
        data = response.get_json()
        assert 'error' not in data
        assert data['result']['isError'] is True
        assert data['result']['content'][0]['text'] == 'Missing required field: query'
