"""
Only decision_lifecycle.py creates decisions, sets their status and writes
their history (the decision integrity design, layer A).

A static check over the application's Python files: it fails when any file
other than the module constructs `ArchitectureDecision(`, assigns `.status`
on a decision, constructs `DecisionHistory(` or calls `save_history(`.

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
DECISION_NAMES = ('decision', 'target', 'source', 'record', 'older', 'newer', 'adr')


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
            if isinstance(target, ast.Attribute) and target.attr == 'status':
                owner = ast.unparse(target.value).lower()
                if any(word in owner for word in DECISION_NAMES):
                    found.append((node.lineno, f'{ast.unparse(target)} = ...', function))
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
    """models.py may define the classes and save_history, nothing more."""
    findings = _findings('models.py', ROOT / 'models.py')
    assert [what for _, what in findings] == ['DecisionHistory(...)'], findings


def test_the_check_finds_what_it_looks_for(tmp_path):
    sample = tmp_path / 'sample.py'
    sample.write_text(
        'def handler(decision, target_decision, tenant):\n'
        '    ArchitectureDecision(title="x")\n'
        '    decision.status = "accepted"\n'
        '    target_decision.status = "superseded"\n'
        '    tenant.status = "deleted"\n'
        '    save_history(decision)\n'
        '    models.DecisionHistory(decision_id=1)\n'
    )
    whats = [what for _, what in _findings('sample.py', sample)]
    assert whats == ['ArchitectureDecision(...)', 'decision.status = ...', 'target_decision.status = ...',
                     'save_history(...)', 'DecisionHistory(...)']


@pytest.mark.parametrize('relative', sorted(EXCEPTED_FILES) + ['app.py'])
def test_named_exceptions_still_exist(relative):
    """An exception for a file or function that is gone must be removed from this test."""
    path = ROOT / relative
    if relative.startswith('ee/') and not path.exists():
        pytest.skip('Enterprise Edition files are not checked out')
    assert path.exists()
    if relative == 'app.py':
        assert 'def create_test_retention_backlog(' in path.read_text(encoding='utf-8')
