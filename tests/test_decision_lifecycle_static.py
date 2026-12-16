"""
Only decision_lifecycle.py creates decisions, sets their status and writes
their history (the decision integrity design, layer A).

A static check over the application's Python files: it fails when any file
other than the module constructs `ArchitectureDecision(`, constructs
`DecisionHistory(`, calls `save_history(`, or assigns `.status`, a text field
(`.title`, `.context`, `.decision`, `.consequences`) or `.deleted_at` on
anything that is not known to be another kind of record. The check does not
guess from the variable's name: every assignment of those attributes is
flagged unless the object it is made on is in KNOWN_OTHER_RECORDS for that
file (a tenant, a workspace, a comment, ...).

Named exceptions:
- app.py, `create_test_retention_backlog`: a test-only route that seeds
  already-deleted organisations for the retention tests;
- ee/scripts/seed_screenshot_demo.py: seeds demo data for screenshots;
- models.py: defines the models and keeps `save_history` for older tests.

Tests and fixtures are not application code and are not checked.
"""
import ast
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE = 'decision_lifecycle.py'
SKIP_DIRS = {'tests', 'node_modules', '.venv', 'venv', '.git', 'marketing', 'frontend', 'e2e', '__pycache__',
             'instance', 'dist'}
EXCEPTED_FILES = {'ee/scripts/seed_screenshot_demo.py'}
EXCEPTED_FUNCTIONS = {('app.py', 'create_test_retention_backlog')}
GUARDED_ATTRIBUTES = ('status', 'title', 'context', 'decision', 'consequences', 'deleted_at')

# Assignments of a guarded attribute that are made on another kind of record,
# by file: (expression the attribute is set on, attribute). Each entry was read
# and is not a decision. A new entry must be checked the same way.
KNOWN_OTHER_RECORDS = {
    'app.py': {
        ('access_request', 'status'), ('role_request', 'status'), ('approval', 'status'),
        ('domain_approval', 'status'), ('tenant', 'status'), ('tenant', 'deleted_at'),
        ('existing_by_workspace', 'status'), ('existing_by_tenant', 'status'), ('workspace', 'status'),
    },
    'decision_comments.py': {('comment', 'deleted_at')},
    'retention.py': {('stored', 'status'), ('run', 'status'), ('user', 'deleted_at')},
    'ee/infra/scripts/smoke_check.py': {('self', 'status')},
    'ee/backend/oauth_server/errors.py': {('self', 'status')},
    'ee/backend/oauth_server/client_metadata.py': {('error', 'status')},
}


def _python_files():
    for directory, subdirectories, files in os.walk(ROOT):
        subdirectories[:] = [d for d in subdirectories if d not in SKIP_DIRS and not d.startswith('.')]
        for name in files:
            if name.endswith('.py'):
                path = Path(directory, name)
                yield path.relative_to(ROOT).as_posix(), path


def _findings(relative, path):
    """(line, what) for every forbidden construct in the file, with the enclosing function."""
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=relative)
    found = []

    def visit(node, function):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if isinstance(node, ast.Call):
            callee = node.func
            name = callee.id if isinstance(callee, ast.Name) else callee.attr if isinstance(callee, ast.Attribute) else None
            if name in ('ArchitectureDecision', 'DecisionHistory', 'save_history'):
                found.append((node.lineno, f'{name}(...)', function))
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        for target in targets:
            for element in (target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]):
                if isinstance(element, ast.Attribute) and element.attr in GUARDED_ATTRIBUTES:
                    owner = ast.unparse(element.value)
                    if (owner, element.attr) not in KNOWN_OTHER_RECORDS.get(relative, set()):
                        found.append((node.lineno, f'{ast.unparse(element)} = ...', function))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'setattr' \
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) \
                and node.args[1].value in GUARDED_ATTRIBUTES:
            found.append((node.lineno, f'setattr(..., {node.args[1].value!r}, ...)', function))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree, None)
    return [(line, what) for line, what, function in found
            if (relative, function) not in EXCEPTED_FUNCTIONS]


def test_only_the_lifecycle_module_creates_decisions_sets_status_or_writes_history():
    offenders = []
    for relative, path in _python_files():
        if relative in (MODULE, 'models.py') or relative in EXCEPTED_FILES:
            continue
        for line, what in _findings(relative, path):
            offenders.append(f'{relative}:{line}: {what}')

    assert not offenders, (
        'Create decisions, change their status and write their history through decision_lifecycle.py '
        '(see its docstring):\n' + '\n'.join(offenders))


def test_models_only_defines_and_keeps_save_history():
    """models.py may define the classes and save_history, and remove relationships; nothing more."""
    findings = _findings('models.py', ROOT / 'models.py')
    assert [what for _, what in findings] == [
        'existing_relationship.deleted_at = ...', 'DecisionHistory(...)'], findings


def test_the_check_finds_what_it_looks_for(tmp_path):
    sample = tmp_path / 'sample.py'
    sample.write_text(
        'def handler(decision, target_decision, tenant, x, rows):\n'
        '    ArchitectureDecision(title="x")\n'
        '    decision.status = "accepted"\n'
        '    target_decision.status = "superseded"\n'
        '    x.status = "archived"\n'
        '    rows[0].status = "accepted"\n'
        '    x.title = "Renamed"\n'
        '    x.context = "c"\n'
        '    x.decision = "d"\n'
        '    x.consequences = "e"\n'
        '    x.deleted_at = None\n'
        '    x.status, x.title = "a", "b"\n'
        '    setattr(x, "status", "accepted")\n'
        '    x.owner_id = 3\n'
        '    save_history(decision)\n'
        '    models.DecisionHistory(decision_id=1)\n'
    )
    whats = [what for _, what in _findings('sample.py', sample)]
    assert whats == ['ArchitectureDecision(...)', 'decision.status = ...', 'target_decision.status = ...',
                     'x.status = ...', 'rows[0].status = ...', 'x.title = ...', 'x.context = ...',
                     'x.decision = ...', 'x.consequences = ...', 'x.deleted_at = ...', 'x.status = ...',
                     'x.title = ...', "setattr(..., 'status', ...)", 'save_history(...)', 'DecisionHistory(...)']


def test_known_other_records_are_not_flagged(tmp_path):
    """A listed (object, attribute) pair is allowed only in the file it is listed for."""
    sample = tmp_path / 'app.py'
    sample.write_text('def handler(tenant, decision):\n    tenant.status = "deleted"\n    decision.status = "x"\n')
    assert [what for _, what in _findings('app.py', sample)] == ['decision.status = ...']
    assert [what for _, what in _findings('other.py', sample)] == ['tenant.status = ...', 'decision.status = ...']


def test_every_known_other_record_is_still_there():
    """An allowance for an assignment that is gone must be removed from KNOWN_OTHER_RECORDS."""
    for relative, pairs in KNOWN_OTHER_RECORDS.items():
        path = ROOT / relative
        if relative.startswith('ee/') and not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        seen = set()
        for node in ast.walk(tree):
            targets = node.targets if isinstance(node, ast.Assign) else (
                [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else [])
            for target in targets:
                if isinstance(target, ast.Attribute):
                    seen.add((ast.unparse(target.value), target.attr))
        assert pairs <= seen, (relative, sorted(pairs - seen))


@pytest.mark.parametrize('relative', sorted(EXCEPTED_FILES) + ['app.py'])
def test_named_exceptions_still_exist(relative):
    """An exception for a file or function that is gone must be removed from this test."""
    path = ROOT / relative
    if relative.startswith('ee/') and not path.exists():
        pytest.skip('Enterprise Edition files are not checked out')
    assert path.exists()
    if relative == 'app.py':
        assert 'def create_test_retention_backlog(' in path.read_text(encoding='utf-8')
