"""Objective weights and the expression that combines the soft goals of a plan.

The weights are priorities, not legal values. Each is stated per slot (15 minutes) or per shift;
the expression multiplies them by the slot length so that terms measured in minutes stay integer.
Coverage outweighs contracted hours, which outweigh fairness, fewer fragments and stability.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ortools.sat.python import cp_model

if TYPE_CHECKING:
    from collections.abc import Sequence

WEIGHT_UNCOVERED = 1000  # per person-slot of demand nobody covers
WEIGHT_BELOW_TARGET = 10  # per slot below the weekly target
WEIGHT_ABOVE_TARGET = 10  # per slot above the weekly target
WEIGHT_SHORTFALL = 5  # per slot of the largest below-target shortfall among workers with a target
WEIGHT_SPREAD = 1  # per slot between most and least planned flexible worker
WEIGHT_SHIFT = 30  # per generated shift
WEIGHT_OVER_COVERED = 2  # per person-slot above the demand
WEIGHT_MOVED = 3  # per shift of the previous plan that is not reproduced


@dataclass(slots=True)
class ObjectiveTerms:
    """Variables the objective is built from; minute-valued ones are in net minutes."""

    uncovered: list[cp_model.IntVar] = field(default_factory=list)  # (slots,) missing people
    over_covered: list[cp_model.IntVar] = field(default_factory=list)  # (slots,) surplus people
    shifts: list[cp_model.IntVar] = field(default_factory=list)  # (worker_candidates,) booleans
    below_target: list[cp_model.IntVar] = field(default_factory=list)  # (worker weeks,) minutes
    above_target: list[cp_model.IntVar] = field(default_factory=list)  # (worker weeks,) minutes
    shortfall_max: cp_model.IntVar | None = None
    spread: cp_model.LinearExprT | None = None
    reproduced: list[cp_model.IntVar] = field(default_factory=list)  # previous shifts, booleans


def _weighted(variables: Sequence[cp_model.IntVar], weight: int) -> cp_model.LinearExprT:
    return cp_model.LinearExpr.sum(variables) * weight


def build_objective(terms: ObjectiveTerms, slot_minutes: int) -> cp_model.LinearExprT:
    """Combine the terms into the expression to minimise.

    Args:
        terms: The variables of the model.
        slot_minutes: Slot length; per-slot and per-shift weights are scaled by it, per-minute
            terms use the weight directly.

    Returns:
        The linear expression.
    """
    per_slot = slot_minutes
    expression = (
        _weighted(terms.uncovered, WEIGHT_UNCOVERED * per_slot)
        + _weighted(terms.below_target, WEIGHT_BELOW_TARGET)
        + _weighted(terms.above_target, WEIGHT_ABOVE_TARGET)
        + _weighted(terms.shifts, WEIGHT_SHIFT * per_slot)
        + _weighted(terms.over_covered, WEIGHT_OVER_COVERED * per_slot)
    )
    if terms.shortfall_max is not None:
        expression += terms.shortfall_max * WEIGHT_SHORTFALL
    if terms.spread is not None:
        expression += terms.spread * WEIGHT_SPREAD
    moved_weight = WEIGHT_MOVED * per_slot
    if terms.reproduced:
        expression += moved_weight * len(terms.reproduced) - _weighted(
            terms.reproduced, moved_weight
        )
    return expression
