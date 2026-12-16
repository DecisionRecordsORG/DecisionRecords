"""
Only decision_comments.py creates decision comments.

Every channel (the web routes, the Enterprise MCP server) adds comments through
decision_comments.add_comment, so the length limit, the sanitising and the
recorded channel are the same everywhere. A static check over the
application's Python files fails when any other file constructs
`DecisionComment(`. Tests and fixtures are not application code and are not
checked.
"""
import ast
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = 'decision_comments.py'
SKIP_DIRS = {'tests', 'node_modules', '.venv', 'venv', '.git', 'marketing', 'frontend', 'e2e', '__pycache__',
             'instance', 'dist'}


def _python_files():
    for directory, subdirectories, files in os.walk(ROOT):
        subdirectories[:] = [d for d in subdirectories if d not in SKIP_DIRS and not d.startswith('.')]
        for name in files:
            if name.endswith('.py'):
                path = Path(directory, name)
                yield path.relative_to(ROOT).as_posix(), path


def _constructions(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            callee = node.func
            name = callee.id if isinstance(callee, ast.Name) else callee.attr if isinstance(callee, ast.Attribute) else None
            if name == 'DecisionComment':
                lines.append(node.lineno)
    return lines


def test_only_the_comments_module_creates_comments():
    offenders = []
    for relative, path in _python_files():
        if relative in (MODULE, 'models.py'):
            continue
        offenders += [f'{relative}:{line}' for line in _constructions(path)]
    assert not offenders, 'Add comments through decision_comments.add_comment:\n' + '\n'.join(offenders)


def test_the_check_finds_what_it_looks_for(tmp_path):
    sample = tmp_path / 'sample.py'
    sample.write_text('def f(models):\n    DecisionComment(body="x")\n    models.DecisionComment(body="y")\n')
    assert _constructions(sample) == [2, 3]


def test_the_module_creates_them():
    assert _constructions(ROOT / MODULE)
