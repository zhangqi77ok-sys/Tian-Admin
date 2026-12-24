"""8-level SQLAlchemy row-level DataScope compiler and field visibility / write-protection filters."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import ColumnElement, false, or_

from tian_auth_sdk.context import TenantContext
from tian_auth_sdk.contracts import (
    DataScopeType,
    FieldVisibility,
    ModuleDataScope,
    most_restrictive_visibility,
)

_SELF_OWNER_COLUMNS = ("reporter_id", "owner_id", "user_id", "created_by")
_PARTICIPANT_COLUMNS = (
    "reporter_id",
    "owner_id",
    "user_id",
    "created_by",
    "rectifier_id",
    "verifier_id",
    "assignee_id",
)


def _match_any_column(
    model_cls: type[Any],
    column_names: tuple[str, ...],
    value: str,
) -> ColumnElement[bool]:
    preds: list[ColumnElement[bool]] = []
    for col_name in column_names:
        col = getattr(model_cls, col_name, None)
        if col is not None:
            preds.append(col == value)
    if not preds:
        return false()
    return preds[0] if len(preds) == 1 else or_(*preds)


def _tenant_subtree_filter(
    model_cls: type[Any],
    scope: ModuleDataScope,
    ctx: TenantContext,
) -> ColumnElement[bool]:
    tenant_col = getattr(model_cls, "tenant_id", None)
    path_col = getattr(model_cls, "tenant_path", None)

    can_subtree = scope.allow_subtree_read or ctx.allow_subtree_read
    if not can_subtree:
        return tenant_col == ctx.effective_tenant_id if tenant_col is not None else false()

    if scope.allowed_tenant_ids and tenant_col is not None:
        return tenant_col.in_(scope.allowed_tenant_ids)

    prefix = (scope.allowed_tenant_path_prefix or ctx.effective_tenant_path or "").strip()
    if any(bad in prefix for bad in ("..", "%")) or prefix == "/":
        return false()
    if prefix and path_col is not None:
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return or_(path_col == prefix, path_col.like(f"{escaped}.%", escape="\\"))

    if tenant_col is not None:
        return tenant_col == ctx.effective_tenant_id
    return false()


def compile_data_scope_filters(
    model_cls: type[Any],
    scope: ModuleDataScope,
    ctx: TenantContext,
) -> list[ColumnElement[bool]]:
    """Compile SQLAlchemy WHERE clauses enforcing root_tenant isolation and 8-level ModuleDataScope."""
    filters: list[ColumnElement[bool]] = []

    # Hard multi-tenant boundary: never cross root_tenant_id
    root_col = getattr(model_cls, "root_tenant_id", None)
    if root_col is not None:
        filters.append(root_col == ctx.root_tenant_id)

    tenant_col = getattr(model_cls, "tenant_id", None)
    dept_col = getattr(model_cls, "dept_id", None)
    site_col = getattr(model_cls, "site_id", None)

    scope_type = scope.scope_type

    if scope_type == DataScopeType.TENANT_SUBTREE:
        filters.append(_tenant_subtree_filter(model_cls, scope, ctx))
        return filters

    if scope_type == DataScopeType.TENANT:
        if tenant_col is not None:
            filters.append(tenant_col == ctx.effective_tenant_id)
        return filters

    if scope_type == DataScopeType.SELF:
        if tenant_col is not None:
            filters.append(tenant_col == ctx.effective_tenant_id)
        filters.append(_match_any_column(model_cls, _SELF_OWNER_COLUMNS, ctx.user_id))
        return filters

    if scope_type == DataScopeType.SELF_AND_PARTICIPANT:
        if tenant_col is not None:
            filters.append(tenant_col == ctx.effective_tenant_id)
        filters.append(_match_any_column(model_cls, _PARTICIPANT_COLUMNS, ctx.user_id))
        return filters

    if scope_type in (DataScopeType.DEPT, DataScopeType.DEPT_SUBTREE):
        if tenant_col is not None:
            if scope.allow_subtree_read and scope.allowed_tenant_ids:
                filters.append(tenant_col.in_(scope.allowed_tenant_ids))
            else:
                filters.append(tenant_col == ctx.effective_tenant_id)

        dept_pred: ColumnElement[bool] = (
            dept_col.in_(scope.allowed_dept_ids)
            if dept_col is not None and scope.allowed_dept_ids
            else false()
        )
        if scope.include_self:
            filters.append(or_(dept_pred, _match_any_column(model_cls, _SELF_OWNER_COLUMNS, ctx.user_id)))
        else:
            filters.append(dept_pred)
        return filters

    if scope_type == DataScopeType.SITE_GRID:
        if tenant_col is not None:
            if scope.allow_subtree_read and scope.allowed_tenant_ids:
                filters.append(tenant_col.in_(scope.allowed_tenant_ids))
            else:
                filters.append(tenant_col == ctx.effective_tenant_id)

        site_pred: ColumnElement[bool] = (
            site_col.in_(scope.allowed_site_ids)
            if site_col is not None and scope.allowed_site_ids
            else false()
        )
        if scope.include_self:
            filters.append(or_(site_pred, _match_any_column(model_cls, _SELF_OWNER_COLUMNS, ctx.user_id)))
        else:
            filters.append(site_pred)
        return filters

    if scope_type == DataScopeType.CUSTOM:
        if tenant_col is not None:
            if scope.allowed_tenant_ids:
                filters.append(tenant_col.in_(scope.allowed_tenant_ids))
            else:
                filters.append(tenant_col == ctx.effective_tenant_id)

        custom_preds: list[ColumnElement[bool]] = []
        if scope.allowed_dept_ids and dept_col is not None:
            custom_preds.append(dept_col.in_(scope.allowed_dept_ids))
        if scope.allowed_site_ids and site_col is not None:
            custom_preds.append(site_col.in_(scope.allowed_site_ids))

        if custom_preds:
            if scope.include_self:
                custom_preds.append(_match_any_column(model_cls, _SELF_OWNER_COLUMNS, ctx.user_id))
            filters.append(custom_preds[0] if len(custom_preds) == 1 else or_(*custom_preds))
        elif not scope.allowed_tenant_ids:
            if scope.include_self:
                filters.append(_match_any_column(model_cls, _SELF_OWNER_COLUMNS, ctx.user_id))
            else:
                filters.append(false())
        return filters

    # Unrecognized scope fallback: deny all
    filters.append(false())
    return filters


def _merge_field_policies(
    policy: Mapping[str, FieldVisibility | str],
    workflow_node_policy: Mapping[str, FieldVisibility | str] | None = None,
) -> dict[str, FieldVisibility]:
    merged: dict[str, FieldVisibility] = {
        field_name: FieldVisibility(vis) for field_name, vis in policy.items()
    }
    if workflow_node_policy:
        for field_name, vis in workflow_node_policy.items():
            if field_name in merged:
                merged[field_name] = most_restrictive_visibility(merged[field_name], vis)
            else:
                merged[field_name] = FieldVisibility(vis)
    return merged


def apply_field_policy(
    payload: Mapping[str, Any],
    policy: Mapping[str, FieldVisibility | str],
    workflow_node_policy: Mapping[str, FieldVisibility | str] | None = None,
    *,
    mask_value: str = "***",
) -> dict[str, Any]:
    """Apply role and optional workflow-node field visibility policies to an outgoing record dict.

    - `HIDDEN`: field is completely omitted from output.
    - `MASKED`: non-None field value is replaced with `mask_value`.
    - `READ_ONLY` / `READ_WRITE`: field is returned unchanged.
    - Supports nested dot-keys like `"form_data.secret_field"` when `form_data` is a dict.
    """
    merged = _merge_field_policies(policy, workflow_node_policy)
    result: dict[str, Any] = {}

    nested_rules: dict[str, dict[str, FieldVisibility]] = {}
    for key, vis in merged.items():
        if "." in key:
            parent, child = key.split(".", 1)
            nested_rules.setdefault(parent, {})[child] = vis

    for key, value in payload.items():
        vis = merged.get(key)
        if vis == FieldVisibility.HIDDEN:
            continue
        if vis == FieldVisibility.MASKED:
            result[key] = None if value is None else mask_value
            continue

        if key in nested_rules and isinstance(value, Mapping):
            result[key] = apply_field_policy(value, nested_rules[key], mask_value=mask_value)
        else:
            result[key] = value

    return result


def filter_writable_fields(
    patch: Mapping[str, Any],
    policy: Mapping[str, FieldVisibility | str],
    workflow_node_policy: Mapping[str, FieldVisibility | str] | None = None,
) -> dict[str, Any]:
    """Strip any field from a PATCH/update payload that is not `READ_WRITE` under merged policies.

    Fields marked `READ_ONLY`, `MASKED`, or `HIDDEN` in either role policy or workflow-node policy
    are removed. Unspecified fields default to writable.
    """
    merged = _merge_field_policies(policy, workflow_node_policy)
    result: dict[str, Any] = {}

    nested_rules: dict[str, dict[str, FieldVisibility]] = {}
    for key, vis in merged.items():
        if "." in key:
            parent, child = key.split(".", 1)
            nested_rules.setdefault(parent, {})[child] = vis

    for key, value in patch.items():
        vis = merged.get(key, FieldVisibility.READ_WRITE)
        if vis != FieldVisibility.READ_WRITE:
            continue

        if key in nested_rules and isinstance(value, Mapping):
            result[key] = filter_writable_fields(value, nested_rules[key])
        else:
            result[key] = value

    return result
