"""`datoso-dev new-seed`: copy the template of the seeds and write the new name everywhere."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from datoso_dev.workspace import CORE, Workspace, WorkspaceError

TEMPLATE = 'datoso_seed_template'
IGNORED = ('.git', '__pycache__', '*.egg-info', 'build', 'dist', 'htmlcov', '.coverage', '.ruff_cache', '.pytest_cache')
_NAME = re.compile(r'[a-z][a-z0-9_]*')
_README_PART = re.compile(r'<!-- template -->.*?<!-- /template -->\n', re.DOTALL)
_PUBLISH_GUARD = re.compile(r'^ *if: github\.repository != .*\n', re.MULTILINE)
_TOOL_PART = re.compile(r'\n\[tool\.datoso-dev\]\n(?:(?!\[).*\n?)*')


def new_seed(ws: Workspace, name: str) -> Path:
    """Create ``datoso_seed_<name>`` in the workspace from the template; return its folder."""
    name = name.removeprefix('datoso_seed_')
    if not _NAME.fullmatch(name) or name in ('template', CORE):
        msg = f'"{name}" can not be the name of a seed: use small letters, numbers and _, and start with a letter'
        raise WorkspaceError(msg)
    source, target = ws.root / TEMPLATE, ws.root / f'datoso_seed_{name}'
    if not (source / 'pyproject.toml').is_file():
        msg = f'{source} is not there: run `git submodule update --init {TEMPLATE}`'
        raise WorkspaceError(msg)
    if target.exists():
        msg = f'{target} exists'
        raise WorkspaceError(msg)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns(*IGNORED))
    (target / 'src' / TEMPLATE).rename(target / 'src' / target.name)
    for path in sorted(target.rglob('*')):
        if path.is_file():
            _write_name(path, target.name, name)
    return target


def _write_name(path: Path, package: str, name: str) -> None:
    try:
        text = path.read_text(encoding='utf-8')
    except UnicodeDecodeError:  # an archive of the tests
        return
    if path.name == 'README.md':
        text = _README_PART.sub('', text)
    if path.name == 'pyproject.toml':
        text = _TOOL_PART.sub('', text)
    if path.name == 'python-publish.yml':  # with the new name, the seed would never be published
        text = _PUBLISH_GUARD.sub('', text)
    if path.suffix in ('.py', '.md', '.toml', '.yml', '.json'):
        text = text.replace(TEMPLATE, package).replace('change the template in', 'change the \0 in')
        text = re.sub(r'\btemplate\b', name, text)
        text = re.sub(r'\bTemplate\b', name.replace('_', ' ').title(), text).replace('\0', 'template')
        path.write_text(text, encoding='utf-8')
