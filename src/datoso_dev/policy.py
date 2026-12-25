"""Dependency policy (pure): every package being released follows the latest core and IA library.

For each released package ``P`` and each *followed* package ``F`` it depends on, ``P``'s ``>=`` floor on ``F`` is
raised to the version of ``F`` that will be the latest: the new one if ``F`` is in the same batch, else ``F``'s latest
release. Floors are never lowered, and packages outside the batch are never modified.

A maintenance line (``release --line 1``) sets the floors to exactly that version, lower if needed, and ``cap``
writes an upper bound (``datoso>=1.4.0,<2``), so a 1.x package never installs a 2.x core.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from datoso_dev.workspace import CORE, Workspace

FOLLOWED = (CORE, 'datoso_fetch_internetarchive')


@dataclass(frozen=True)
class FloorChange:
    """``package``'s requirement on ``dependency`` goes from ``>=current`` to ``>=target``."""

    package: str
    dependency: str  # workspace package name
    dist: str  # requirement name as written in pyproject.toml
    current: Version | None
    target: Version
    extra: str | None = None  # set for an optional-dependency (core extras), None for runtime dependencies
    cap: Version | None = None  # upper bound ``<cap`` to write, if any


def current_cap(req: Requirement) -> Version | None:
    """Lowest ``<`` bound of a requirement, or ``None`` when it has none."""
    caps = [Version(spec.version) for spec in req.specifier if spec.operator == '<']
    return min(caps, default=None)


def _needs_change(req: Requirement, target: Version, *, cap: Version | None, lower: bool) -> bool:
    floor = current_floor(req)
    wrong_floor = floor is None or floor < target or (lower and floor != target)
    return wrong_floor or (cap is not None and current_cap(req) != cap)


def current_floor(req: Requirement) -> Version | None:
    """Highest ``>=`` bound of a requirement, or ``None`` when it has none."""
    floors = [Version(spec.version) for spec in req.specifier if spec.operator == '>=']
    return max(floors, default=None)


def _changes_for(
    ws: Workspace,
    name: str,
    targets: Mapping[str, Version | None],
    *,
    cap: Version | None = None,
    lower: bool = False,
) -> list[FloorChange]:
    index = ws.by_dist_name()
    changes = []
    for req in ws.packages[name].requirements:
        dependency = index.get(canonicalize_name(req.name))
        if dependency not in FOLLOWED or dependency == name:
            continue
        target = targets.get(dependency)
        if target is not None and _needs_change(req, target, cap=cap, lower=lower):
            changes.append(FloorChange(name, dependency, req.name, current_floor(req), target, cap=cap))
    return changes


def policy_changes(
    ws: Workspace,
    batch: Mapping[str, Version],
    released: Mapping[str, Version | None],
    *,
    cap: Version | None = None,
    lower: bool = False,
) -> dict[str, list[FloorChange]]:
    """Floor changes for every package in ``batch`` (name → new version), given each package's latest release.

    ``lower`` (a maintenance line) sets the floors to exactly the target, even below the current floor; ``cap`` writes
    the upper bound ``<cap``.
    """
    targets = {name: batch.get(name, released.get(name)) for name in FOLLOWED}
    return {name: _changes_for(ws, name, targets, cap=cap, lower=lower) for name in batch}


def violations(
    ws: Workspace, released: Mapping[str, Version | None], *, include_skipped: bool = False
) -> dict[str, list[FloorChange]]:
    """Return packages whose floors lag the latest *released* core/library (``datoso-dev deps``)."""
    targets = {name: released.get(name) for name in FOLLOWED}
    found = {}
    for name, pkg in ws.packages.items():
        if pkg.skip and not include_skipped:
            continue
        changes = _changes_for(ws, name, targets)
        if changes:
            found[name] = changes
    return found


def extras_floor_changes(
    ws: Workspace, batch: Mapping[str, Version], *, cap: Version | None = None, lower: bool = False
) -> list[FloorChange]:
    """Core's ``[project.optional-dependencies]`` floors to raise for the seeds/plugin released in ``batch``.

    Applied after those releases (direct commit to core's master), so a floor never points at a version that isn't
    published yet. ``cap`` and ``lower`` work as in :func:`policy_changes`.
    """
    if CORE not in ws.packages:
        return []
    index = ws.by_dist_name()
    changes = []
    for extra, reqs in ws.packages[CORE].extras:
        for req in reqs:
            dependency = index.get(canonicalize_name(req.name))
            if dependency is None or dependency == CORE or dependency not in batch:
                continue
            if _needs_change(req, batch[dependency], cap=cap, lower=lower):
                changes.append(
                    FloorChange(CORE, dependency, req.name, current_floor(req), batch[dependency], extra, cap)
                )
    return changes


def floor_text(change: FloorChange, *, code: bool = False) -> str:
    """``datoso>=1.1.0 → datoso>=1.1.1`` (``[extra]`` for core extras; ``,<2`` with a cap); ``code``: in backticks."""
    before = f'{change.dist}>={change.current}' if change.current else change.dist
    after = f'{change.dist}>={change.target}' + (f',<{change.cap}' if change.cap is not None else '')
    extra = f'[{change.extra}] ' if change.extra else ''
    if code:
        return f'{extra}`{before}` → `{after}`'
    return f'{extra}{before} → {after}'
