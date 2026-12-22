"""Release planner (pure): repository states + selected versions → ordered steps of package plans.

Nothing here touches git, GitHub or PyPI; the CLI collects :class:`~datoso_dev.state.PackageState` first.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from packaging.utils import canonicalize_name
from packaging.version import Version

from datoso_dev.policy import FloorChange, current_floor, extras_floor_changes, policy_changes
from datoso_dev.state import DEFAULT_BRANCH, PackageState, released_in_line, released_version
from datoso_dev.workspace import CORE, Workspace, release_steps

__all__ = ['PackagePlan', 'Plan', 'PlanError', 'plan_release', 'released_version']


class PlanError(ValueError):
    """The selection can't be planned (unknown package, nothing selected)."""


@dataclass(frozen=True)
class PackagePlan:
    """What will happen to one package."""

    name: str
    current: Version  # __version__ in the working tree
    released: Version | None  # latest release (tag or PyPI)
    target: Version
    step: int  # 1-based
    floor_changes: list[FloorChange] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

    @property
    def tag(self) -> str:
        """Git tag / GitHub Release name."""
        return f'v{self.target}'

    @property
    def branch(self) -> str:
        """Release branch the PR is opened from."""
        return f'release/{self.tag}'

    @property
    def title(self) -> str:
        """Commit message and PR title."""
        return f'Release {self.name} {self.tag}'


@dataclass(frozen=True)
class Plan:
    """Steps in dependency order, plus core extras floors to raise after the releases."""

    steps: list[list[PackagePlan]]
    extras: list[FloorChange] = field(default_factory=list)
    line: int | None = None  # a maintenance line (``--line 1``: 1.x) instead of the latest versions
    cap: Version | None = None  # upper bound written on the core/IA floors and core's extras
    branch: str = DEFAULT_BRANCH  # the branch released from (``--branch v1.x`` for a maintenance line)

    @property
    def lower(self) -> bool:
        """Floors may go down (a maintenance line sets them to exactly its versions)."""
        return self.line is not None

    @property
    def items(self) -> list[PackagePlan]:
        """Every package plan, in step order."""
        return [item for step in self.steps for item in step]

    def item(self, name: str) -> PackagePlan:
        """Return the plan for one package."""
        return next(item for item in self.items if item.name == name)

    @property
    def ok(self) -> bool:
        """Nothing is blocked."""
        return not any(item.blockers for item in self.items)

    @property
    def runnable_now(self) -> list[PackagePlan]:
        """Unblocked packages of step 1: later steps need earlier ones merged and published first."""
        return [item for item in self.steps[0] if not item.blockers]

    @property
    def waiting(self) -> list[PackagePlan]:
        """Packages of later steps."""
        return [item for step in self.steps[1:] for item in step]


def _repo_blockers(state: PackageState, default_branch: str) -> list[str]:
    if state.error:
        return [state.error]
    blockers = []
    if state.changed_files:
        blockers.append(f'{len(state.changed_files)} uncommitted file(s)')
    if state.branch != default_branch:
        blockers.append(f'on branch {state.branch}, not {default_branch}')
    if state.ahead is None or state.behind is None:
        blockers.append('no upstream')
    else:
        if state.behind:
            blockers.append(f'{state.behind} behind origin (pull first)')
        if state.ahead:
            blockers.append(f'{state.ahead} unpushed commit(s)')
    return blockers


def _unreleased_extras(ws: Workspace, released: Mapping[str, Version | None]) -> list[str]:
    """Core extras whose floor isn't released yet: publishing core then would ship an uninstallable extra."""
    index = ws.by_dist_name()
    problems: dict[str, str] = {}
    for _extra, reqs in ws.packages[CORE].extras:
        for req in reqs:
            dependency = index.get(canonicalize_name(req.name))
            floor = current_floor(req)
            if dependency is None or floor is None or dependency in problems:
                continue
            latest = released.get(dependency)
            if latest is None or latest < floor:
                problems[dependency] = (
                    f'extra needs {req.name}>={floor}, not released yet (latest {latest or "none"}): '
                    f'release {dependency} first'
                )
    return list(problems.values())


def _check_selection(ws: Workspace, selection: Mapping[str, Version]) -> None:
    if not selection:
        msg = 'nothing selected to release'
        raise PlanError(msg)
    unknown = sorted(set(selection) - set(ws.packages))
    if unknown:
        msg = f'unknown package(s): {", ".join(unknown)}'
        raise PlanError(msg)
    templates = sorted(name for name in selection if not ws.packages[name].release)
    if templates:
        msg = f'{", ".join(templates)} is a template (release = false), not released'
        raise PlanError(msg)


def _version_blockers(target: Version, released: Version | None, line: int | None) -> list[str]:
    blockers = []
    if line is not None and target.major != line:
        blockers.append(f'{target} is not on the {line}.x line')
    if released is not None and target <= released:
        blockers.append(f'{target} is not newer than the released {released}')
    return blockers


def plan_release(  # noqa: PLR0913
    ws: Workspace,
    states: Mapping[str, PackageState],
    selection: Mapping[str, Version],
    *,
    include_skipped: bool = False,
    default_branch: str = DEFAULT_BRANCH,
    line: int | None = None,
    cap: Version | None = None,
) -> Plan:
    """Plan releasing ``selection`` (package name → target version).

    ``line`` releases a maintenance line (1 for 1.x): each target must be on that major and newer than the line's
    latest release (not the overall latest), floors are set to exactly the line's versions, and ``cap`` (default the
    next major) bounds them, also in core's extras. ``cap`` alone bounds the floors of a normal release.
    """
    _check_selection(ws, selection)

    if line is not None and cap is None:
        cap = Version(str(line + 1))
    lower = line is not None
    released = {name: released_in_line(state, line) for name, state in states.items()}
    floors = policy_changes(ws, selection, released, cap=cap, lower=lower)
    if lower and CORE in selection:
        published = {name: version for name, version in released.items() if version is not None and name != CORE}
        floors[CORE] = [*floors[CORE], *extras_floor_changes(ws, published, cap=cap, lower=True)]
    blocked: set[str] = set()
    steps: list[list[PackagePlan]] = []
    for number, names in enumerate(release_steps(ws, selection), start=1):
        step = []
        for name in names:
            pkg, state = ws.packages[name], states[name]
            target = selection[name]
            blockers = _repo_blockers(state, default_branch)
            if pkg.skip and not include_skipped:
                blockers.append('skip = true (use --include-skipped)')
            blockers += _version_blockers(target, released[name], line)
            if name == CORE and not lower:  # a line rewrites core's extras to its own releases
                blockers += _unreleased_extras(ws, released)
            blockers += [f'depends on {dep}, which is blocked' for dep in sorted(ws.deps_of(name) & blocked)]
            if blockers:
                blocked.add(name)
            step.append(PackagePlan(name, pkg.version, released[name], target, number, floors[name], blockers))
        steps.append(step)
    extras = extras_floor_changes(ws, selection, cap=cap, lower=lower) if default_branch == DEFAULT_BRANCH else []
    return Plan(steps, extras, line=line, cap=cap, branch=default_branch)  # a branch release leaves core's extras
