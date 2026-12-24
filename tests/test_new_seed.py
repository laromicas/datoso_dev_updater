"""`datoso-dev new-seed` on a small template."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from datoso_dev import cli
from datoso_dev.new_seed import TEMPLATE

from .conftest import write_package

runner = CliRunner()


@pytest.fixture
def template(sample_workspace: Path) -> Path:
    path = write_package(sample_workspace, TEMPLATE, pypi=False, release=False)
    (path / 'README.md').write_text('<!-- template -->\nabout the template\n<!-- /template -->\n# Seed Template\n')
    (path / 'src' / TEMPLATE / 'seed.py').write_text(f"from {TEMPLATE} import x\nname = 'template'\n")
    (path / 'ci.yml').write_text('# change the template in templates/ci.yml\nrun: datoso doctor template\n')
    (path / 'python-publish.yml').write_text(f"  deploy:\n    if: github.repository != 'me/{TEMPLATE}'\n    steps:\n")
    (path / 'dats.zip').write_bytes(b'\xff\xfe template')
    (path / '.coverage').write_text('')
    return sample_workspace


def run(root: Path, name: str):
    return runner.invoke(cli.app, ['new-seed', name, '--workspace', str(root)])


@pytest.mark.usefixtures('isolated_git')
@pytest.mark.parametrize('name', ['my_dats', 'datoso_seed_my_dats'])
def test_a_new_seed(template: Path, name: str):
    result = run(template, name)
    assert result.exit_code == 0, result.output
    seed = template / 'datoso_seed_my_dats'
    assert (seed / 'src' / seed.name / 'seed.py').read_text() == "from datoso_seed_my_dats import x\nname = 'my_dats'\n"
    assert (seed / 'README.md').read_text() == '# Seed My Dats\n'
    assert (seed / 'ci.yml').read_text() == '# change the template in templates/ci.yml\nrun: datoso doctor my_dats\n'
    assert (seed / 'python-publish.yml').read_text() == '  deploy:\n    steps:\n'
    assert (seed / 'dats.zip').read_bytes() == b'\xff\xfe template'
    assert 'datoso-dev' not in (seed / 'pyproject.toml').read_text()
    assert ((seed / '.git').is_dir(), (seed / '.coverage').exists()) == (True, False)
    again = run(template, name)
    assert again.exit_code == 2
    assert 'exists' in again.output


@pytest.mark.parametrize('name', ['Bad Name', '1st', 'template', 'datoso', '../x'])
def test_a_wrong_name(template: Path, name: str):
    result = run(template, name)
    assert result.exit_code == 2
    assert 'can not be the name' in result.output


def test_no_template(sample_workspace: Path):
    result = run(sample_workspace, 'mine')
    assert result.exit_code == 2
    assert 'git submodule update' in result.output
