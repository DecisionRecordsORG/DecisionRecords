"""Helpers for tests that create decisions through the MCP server.

MCP `create_decision` requires `space_id` (2026-12-18). Tests that are about
something else pass the organisation's default space, which is where MCP put
every new decision before, so what they check is unchanged.
"""

from models import db, Space, VisibilityPolicy


def mcp_space_id(tenant_id):
    """The id of the organisation's default space, made (and committed) when it has none."""
    space = Space.query.filter_by(tenant_id=tenant_id, is_default=True).order_by(Space.id).first()
    if space is None:
        space = Space(tenant_id=tenant_id, name='General', description='The default space',
                      is_default=True, visibility_policy=VisibilityPolicy.TENANT_VISIBLE)
        db.session.add(space)
        db.session.commit()
    return space.id
