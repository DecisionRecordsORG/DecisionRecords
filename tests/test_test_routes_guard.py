"""
Every test-only route (/api/test/*) answers 403 and writes nothing outside FLASK_ENV=testing.

The routes seed data for the browser tests (accounts, comments from other channels,
a retention backlog, a database reset). Each one checks FLASK_ENV itself, so the check is
made for every rule the app registers under /api/test/: a new test route is covered
without anyone adding it here.
"""
import ast
from pathlib import Path

import pytest
from sqlalchemy import func, select

from models import db
from tests.test_api_integration import api_app, api_client  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent


def _test_routes_in_source():
    """(path, methods) for every @app.route('/api/test/...') in app.py, read without importing it."""
    tree = ast.parse((ROOT / 'app.py').read_text(encoding='utf-8'))
    routes = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == 'route' and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)):
                continue
            path = decorator.args[0].value
            if not str(path).startswith('/api/test/'):
                continue
            methods = ['GET']
            for keyword in decorator.keywords:
                if keyword.arg == 'methods':
                    methods = [element.value for element in keyword.value.elts]
            for method in methods:
                routes.append((path, method))
    return sorted(routes)


TEST_ROUTES = _test_routes_in_source()


def _row_counts():
    return {table.name: db.session.execute(select(func.count()).select_from(table)).scalar()
            for table in db.metadata.sorted_tables}


def test_the_list_matches_the_apps_url_map(api_app):
    """The parametrised list is every /api/test/ rule the running app has (Enterprise blueprints too)."""
    registered = sorted(
        (rule.rule, method) for rule in api_app.url_map.iter_rules() if rule.rule.startswith('/api/test/')
        for method in rule.methods - {'HEAD', 'OPTIONS'})
    assert registered == TEST_ROUTES
    assert ('/api/test/add-comment', 'POST') in TEST_ROUTES


@pytest.mark.parametrize('environment', ['production', 'development', ''])
@pytest.mark.parametrize('path,method', TEST_ROUTES)
def test_a_test_route_is_closed_outside_testing(api_app, api_client, monkeypatch, path, method, environment):
    before = _row_counts()
    monkeypatch.setenv('FLASK_ENV', environment)
    response = api_client.open(path, method=method, json={
        'email': 'probe@example.org', 'password': 'Probe-password-1', 'domain': 'example.org',
        'decision_id': 1, 'body': 'probe', 'channel': 'web', 'tenants': 1, 'state': 'MATURE'})
    assert response.status_code == 403, (path, response.status_code, response.data[:200])
    assert response.get_json() == {'error': 'Not available'}
    db.session.expire_all()
    assert _row_counts() == before
