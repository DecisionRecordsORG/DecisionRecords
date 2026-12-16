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


# ---- One listing path ----
#
# Comments are read for display only through decision_comments.py (comment_payload names
# the author without an email address and needs one query for the whole list). These files
# read comment rows for their own named purpose; app.py only to keep the stored copy of a
# renamed person's name current (an UPDATE).
READERS = {
    MODULE: 'the module',
    'organisation_export.py': "the organisation export",
    'data_export.py': "the person's own comments in the personal data export",
    'retention.py': 'account anonymisation and erasure',
}
UPDATE_ONLY = {'app.py'}
# Functions that may read comments in an otherwise checked file
ALLOWED_FUNCTIONS = {('models.py', 'comment_count')}


def _comment_reads(relative, path):
    """(line, what) for every read of comment rows outside the allowed files."""
    source = path.read_text(encoding='utf-8')
    tree = ast.parse(source)
    found = []
    statements = [node for node in ast.walk(tree) if isinstance(node, ast.stmt)]

    def statement_text(node):
        best = None
        for statement in statements:
            if statement.lineno <= node.lineno <= (statement.end_lineno or statement.lineno):
                if best is None or statement.lineno >= best.lineno:
                    best = statement
        return ast.get_source_segment(source, best) or '' if best is not None else ''

    enclosing = {}
    for function in ast.walk(tree):
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for inner in ast.walk(function):
                enclosing[id(inner)] = function.name  # innermost wins: walk visits outer first

    for node in ast.walk(tree):
        what = None
        if (relative, enclosing.get(id(node))) in ALLOWED_FUNCTIONS:
            continue
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id == 'DecisionComment' and node.attr == 'query':
            what = 'DecisionComment.query'
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'query' \
                and any(isinstance(arg, ast.Name) and arg.id == 'DecisionComment' for arg in node.args):
            what = 'session.query(DecisionComment)'
        elif isinstance(node, ast.Attribute) and node.attr in ('comments', 'decision_comments') \
                and not (isinstance(node.value, ast.Name) and node.value.id == 'decision_comments'):
            what = f'.{node.attr}'
        if what is None:
            continue
        if relative in UPDATE_ONLY and what == 'DecisionComment.query' and '.update(' in statement_text(node):
            continue
        found.append((node.lineno, what))
    return sorted(found)


def test_comments_are_listed_only_through_the_module():
    offenders = []
    for relative, path in _python_files():
        if relative in READERS:
            continue
        offenders += [f'{relative}:{line}: {what}' for line, what in _comment_reads(relative, path)]
    assert not offenders, (
        'List comments through decision_comments (comments_payload, visible_comments_query):\n'
        + '\n'.join(offenders))


def test_the_model_has_no_serialiser_of_its_own():
    """DecisionComment.to_dict and get_author_name fell back to the email address; they are gone."""
    from models import DecisionComment
    assert not hasattr(DecisionComment, 'to_dict')
    assert not hasattr(DecisionComment, 'get_author_name')


def test_the_listing_check_finds_what_it_looks_for(tmp_path):
    sample = tmp_path / 'sample.py'
    sample.write_text(
        'def f(decision, tenant, db):\n'
        '    DecisionComment.query.filter_by(decision_id=1).all()\n'
        '    db.session.query(DecisionComment).all()\n'
        '    decision.comments.all()\n'
        '    tenant.decision_comments.count()\n'
        '    decision_comments.visible_comments(decision)\n'
        '    DecisionComment.query.filter_by(user_id=1).update({"author_display": "x"})\n'
    )
    assert [what for _, what in _comment_reads('other.py', sample)] == [
        'DecisionComment.query', 'session.query(DecisionComment)', '.comments', '.decision_comments',
        'DecisionComment.query']
    assert [what for _, what in _comment_reads('app.py', sample)] == [
        'DecisionComment.query', 'session.query(DecisionComment)', '.comments', '.decision_comments']


def test_models_reads_comments_only_to_count_them(tmp_path):
    sample = tmp_path / 'models.py'
    sample.write_text(
        'class A:\n'
        '    def comment_count(self):\n'
        '        return self.comments.filter().count()\n'
        '    def to_dict_with_history(self):\n'
        '        return [c for c in self.comments.all()]\n'
    )
    assert _comment_reads('models.py', sample) == [(5, '.comments')]
