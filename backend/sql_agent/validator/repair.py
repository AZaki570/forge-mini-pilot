"""Compatibility entry point for the SQL agent's deterministic query repairs.

Implementations live in focused modules under :mod:`repair_parts`; imports from
this module remain stable for validators, agents, and existing tests.
"""
from __future__ import annotations

import logging
import re
from typing import Callable

import sqlglot
from sqlglot import exp

from ..tools.database import TABLE_NAME, read_data
from . import facts
from .repair_parts.helpers import (
    logger,
    _constant_per_entity,
    _is_id,
    _GROUP_SHAPES,
    _group_keys,
    _keeps_entity_grain,
    _steps,
    _sources,
    _plain_projection,
    _alias_targets,
    _join_on_identifier,
    _bare_columns,
    _unaliased,
    _one_row_per_entity,
    _is_aggregate_item,
    _column_facts,
    _day_level,
)
from .repair_parts.missing_columns import (
    MAX_REPAIRS,
    _MISSING,
    missing_column,
    _repair_once,
    _other_missing_columns,
    repair_missing_columns,
)
from .repair_parts.column_context import _STAR, _Ctx, _own_columns, _join_equates, _binary_day_flag
from .repair_parts.column_restoration import _add_column, _distinct_to_group, _lookup_join, _join_patient_step
from .repair_parts.aggregates import (
    _step_constant_columns,
    _constant_outputs,
    _passed_through,
    _drop_unused_items,
    fix_ungrouped,
    fix_summary_source,
    _SUMMARY_PREFIXES,
    summary_flag_expression,
    fix_summary_aggregate_columns,
    fix_aggregate_where,
)
from .repair_parts.identifier_count import fix_distinct_identifier_count
from .repair_parts.grouping import _ordinal_group, fix_group_ordinals, out_of_range_group_hint, fix_extra_group_keys
from .repair_parts.day_grain import _per_patient_aggregate, _split_columns, day_columns_splitting_patients, fix_split_by_day_column
from .repair_parts.flags import (
    _is_zero_one_flag,
    condition_is_applied,
    _case_condition,
    _EVER_HELD,
    _EVER_HELD_FLIPPED,
    _tests_same_condition,
    apply_unused_flag,
    _AVERAGING,
    _constant_set,
    fix_repeated_attributes,
)
