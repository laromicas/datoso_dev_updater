"""Maintenance lines (``release --line 1``) and capped floors (``--cap``): 1.4.0 after 2.0.0b1, ``datoso>=1.4.0,<2``."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

from datoso_dev.planner import plan_release
from datoso_dev.policy import FloorChange, current_cap, extras_floor_changes, floor_text, policy_changes
from datoso_dev.pyproject import set_floor
from datoso_dev.release import _edits, pr_body
from datoso_dev.release_menu import target_version
from datoso_dev.state import PackageState, released_in_line, tag_versions
from datoso_dev.versioning import Part, bump_choices, check_custom
from datoso_dev.workspace import discover

V = Version
REDUMP = 'datoso_seed_redump'


@pytest.fixture
def ws(sample_workspace: Path):
    return discover(sample_workspace)


@pytest.fixture
def states(ws):
    """master already on 2.0.0b1 (released); each package's 1.x line ends at its current version."""
    return {
        name: PackageState(
            replace(pkg, version=V('2.0.0b1')),
            branch='master',
            ahead=0,
            behind=0,
            last_tag='v2.0.0b1',
            last_tag_version=V('2.0.0b1'),
            tag_versions=(V('1.0.0'), pkg.version, V('2.0.0b1')),
            pypi_version=V('2.0.0b1') if pkg.pypi else None,
        )
        for name, pkg in ws.packages.items()
    }


# --------------------------------------------------------------------------- state


def test_tag_versions_ignores_other_tags():
    assert tag_versions(['v1.3.0', 'latest', '2.0.0b1', 'v1.0']) == (V('1.0'), V('1.3.0'), V('2.0.0b1'))


def test_released_in_line_uses_only_that_major(states):
    state = states['datoso']
    assert released_in_line(state, 1) == V('1.1.1')
    assert released_in_line(state, 2) == V('2.0.0b1')
    assert released_in_line(state, 3) is None
    assert released_in_line(state, None) == V('2.0.0b1')


def test_released_in_line_counts_pypi_of_that_major(states):
    state = replace(states['datoso'], pypi_version=V('1.2.0'))
    assert released_in_line(state, 1) == V('1.2.0')


# --------------------------------------------------------------------------- pyproject and policy


def test_set_floor_with_cap_replaces_the_upper_bound():
    text = '[project]\ndependencies = ["datoso>=2.0.0b1,<3", "rich"]\n'
    new, edit = set_floor(text, 'datoso', V('1.4.0'), cap=V('2'))
    assert '"datoso>=1.4.0,<2"' in new
    assert edit.new == 'datoso>=1.4.0,<2'
    assert set_floor(new, 'datoso', V('1.4.0'), cap=V('2')) == (new, None)


def test_current_cap():
    assert current_cap(Requirement('datoso>=1.4,<2')) == V('2')
    assert current_cap(Requirement('datoso>=1.4')) is None


def test_policy_on_a_line_lowers_and_caps(ws):
    changes = policy_changes(ws, {REDUMP: V('1.0.2')}, {'datoso': V('1.0.5')}, cap=V('2'), lower=True)
    assert changes[REDUMP] == [FloorChange(REDUMP, 'datoso', 'datoso', V('1.1.0'), V('1.0.5'), cap=V('2'))]


def test_policy_without_lower_never_lowers(ws):
    assert policy_changes(ws, {REDUMP: V('1.0.2')}, {'datoso': V('1.0.5')}) == {REDUMP: []}


def test_cap_alone_changes_a_floor_that_is_already_right(ws):
    changes = policy_changes(ws, {REDUMP: V('1.0.2')}, {'datoso': V('1.1.0')}, cap=V('2.0.0b3'))
    assert [(c.target, c.cap) for c in changes[REDUMP]] == [(V('1.1.0'), V('2.0.0b3'))]


def test_extras_with_cap(ws):
    [change] = extras_floor_changes(ws, {REDUMP: V('1.0.1')}, cap=V('2'), lower=True)
    assert (change.extra, change.target, change.cap) == ('redump', V('1.0.1'), V('2'))


def test_floor_text_shows_the_cap():
    change = FloorChange(REDUMP, 'datoso', 'datoso', V('2.0.0b1'), V('1.4.0'), cap=V('2'))
    assert floor_text(change) == 'datoso>=2.0.0b1 → datoso>=1.4.0,<2'
    assert floor_text(change, code=True) == '`datoso>=2.0.0b1` → `datoso>=1.4.0,<2`'
    assert floor_text(replace(change, current=None, cap=None, extra='all')) == '[all] datoso → datoso>=1.4.0'


# --------------------------------------------------------------------------- planner


def test_line_plan_releases_below_the_latest_with_capped_floors(ws, states):
    plan = plan_release(ws, states, {'datoso': V('1.2.0'), REDUMP: V('1.0.2')}, line=1)
    assert plan.ok, [item.blockers for item in plan.items]
    assert (plan.line, plan.cap, plan.lower) == (1, V('2'), True)
    core, redump = plan.item('datoso'), plan.item(REDUMP)
    assert (core.released, redump.released) == (V('1.1.1'), V('1.0.1'))
    assert [(c.dependency, c.target, c.cap) for c in redump.floor_changes] == [('datoso', V('1.2.0'), V('2'))]
    # core's own release PR caps its extras to the line's published seeds
    assert [(c.extra, c.target, c.cap) for c in core.floor_changes] == [('redump', V('1.0.1'), V('2'))]
    assert [(c.extra, c.target, c.cap) for c in plan.extras] == [('redump', V('1.0.2'), V('2'))]


def test_line_plan_blocks_versions_off_the_line_or_not_newer(ws, states):
    plan = plan_release(ws, states, {REDUMP: V('2.0.0')}, line=1)
    assert plan.item(REDUMP).blockers == ['2.0.0 is not on the 1.x line']
    plan = plan_release(ws, states, {REDUMP: V('1.0.1')}, line=1)
    assert plan.item(REDUMP).blockers == ['1.0.1 is not newer than the released 1.0.1']


def test_normal_plan_still_blocks_a_lower_version(ws, states):
    assert plan_release(ws, states, {REDUMP: V('1.0.2')}).item(REDUMP).blockers == [
        '1.0.2 is not newer than the released 2.0.0b1'
    ]


def test_cap_on_a_normal_release(ws, states):
    plan = plan_release(ws, states, {REDUMP: V('2.0.0b2')}, cap=V('2.0.0b3'))
    assert plan.ok
    assert (plan.cap, plan.lower) == (V('2.0.0b3'), False)
    assert [(c.target, c.cap) for c in plan.item(REDUMP).floor_changes] == [(V('2.0.0b1'), V('2.0.0b3'))]


# --------------------------------------------------------------------------- versions


def test_bump_choices_on_a_line_go_below_master():
    choices = bump_choices(V('2.0.0b1'), released=V('1.3.0'), line=1)
    assert [(c.part, c.version) for c in choices] == [(Part.PATCH, V('1.3.1')), (Part.MINOR, V('1.4.0'))]


def test_bump_choices_on_a_line_keep_a_version_already_on_it():
    choices = bump_choices(V('1.4.0'), released=V('1.3.0'), line=1)
    assert choices[0].part is Part.KEEP


def test_check_custom_on_a_line():
    assert check_custom('1.4.0', V('2.0.0b1'), V('1.3.0'), line=1) is None
    assert check_custom('2.0.0', V('2.0.0b1'), V('1.3.0'), line=1) == 'must be on the 1.x line'
    assert check_custom('1.3.0', V('2.0.0b1'), V('1.3.0'), line=1) == 'must be newer than the last release 1.3.0'
    assert check_custom('1.4.0', V('2.0.0b1'), V('1.3.0')) == 'must not be lower than __version__ 2.0.0b1'


def test_target_version_on_a_line(states):
    assert target_version(states[REDUMP], Part.MINOR, line=1) == V('1.1.0')
    assert target_version(states[REDUMP], Part.MINOR) == V('2.0.0')  # the pending 2.0.0 pre-release


# --------------------------------------------------------------------------- release edits


def test_release_edits_write_the_cap_and_core_extras(ws, states):
    plan = plan_release(ws, states, {'datoso': V('1.2.0'), REDUMP: V('1.0.2')}, line=1)
    core_edits = _edits(plan.item('datoso'), ws.packages['datoso'])
    assert '"datoso-seed-redump>=1.0.1,<2"' in core_edits['pyproject.toml'][1]
    redump_edits = _edits(plan.item(REDUMP), ws.packages[REDUMP])
    assert '"datoso>=1.2.0,<2"' in redump_edits['pyproject.toml'][1]
    assert '`datoso>=1.1.0` → `datoso>=1.2.0,<2`' in pr_body(plan.item(REDUMP), [])
