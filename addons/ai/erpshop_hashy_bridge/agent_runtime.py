"""Shared governed ERP read tools for in-process AI runtimes.

Both GashyAI chat and AI Coworker use this module. External Hashy Bridge HTTP
requests continue to use the same underlying permission and organization scope.
"""

from __future__ import annotations

import json
from copy import deepcopy

from core.views import ENTITY_CONFIG
from modules.organization.context import OrganizationContext, reset_current_context, set_current_context

from . import api as bridge_api
from .auth import BridgePrincipal, ensure_organization_access
from .errors import BridgeError


MAX_AGENT_FIELDS = 12
MAX_AGENT_CONTEXT_BYTES = 64 * 1024

ERP_SCHEMA_TOOL_DEFINITION = {
    "type": "function",
    "function": {
        "name": "erp_schema",
        "description": (
            "Inspect ERP GSShop entity names and readable fields before reading live data. "
            "Use query to find an entity, then pass its exact entity slug to inspect fields."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "description": "Exact ERP entity slug whose fields should be inspected."},
                "query": {"type": "string", "maxLength": 100, "description": "Keyword used to find matching entity slugs."},
            },
            "additionalProperties": False,
        },
    },
}

ERP_READ_TOOL_DEFINITION = {
    "type": "function",
    "function": {
        "name": "erp_read",
        "description": (
            "Read a bounded, permission-checked live ERP GSShop snapshot. This never changes ERP data. "
            "For employee attendance use entity 'attendance' and fields such as employee, attendance_date, "
            "check_in_at, check_out_at, and status. Use an attendance_date filter for daily questions."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "description": "Exact ERP entity slug to read."},
                "fields": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_AGENT_FIELDS},
                "filters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "field": {"type": "string"},
                            "op": {"type": "string", "enum": sorted(bridge_api.FILTER_OPERATORS)},
                            "value": {},
                        },
                        "required": ["field", "value"],
                        "additionalProperties": False,
                    },
                    "maxItems": bridge_api.MAX_FILTERS,
                },
                "page_size": {"type": "integer", "minimum": 1, "maximum": bridge_api.MAX_PAGE_SIZE},
            },
            "required": ["entity"],
            "additionalProperties": False,
        },
    },
}


def provider_tool_definitions():
    """Return isolated provider definitions so callers cannot mutate globals."""
    return deepcopy([ERP_SCHEMA_TOOL_DEFINITION, ERP_READ_TOOL_DEFINITION])


def bridge_principal(*, user, company, branch, run_id):
    if branch is None:
        raise BridgeError("branch_required", "Select an active branch before reading ERP data.", 400)
    ensure_organization_access(user, company, branch)
    context = OrganizationContext(
        company_id=company.pk,
        branch_id=branch.pk,
        allowed_company_ids=(company.pk,),
        allowed_branch_ids=(branch.pk,),
        selected_company_ids=(company.pk,),
        selected_branch_ids=(branch.pk,),
    )
    return BridgePrincipal(
        user=user,
        company=company,
        branch=branch,
        context=context,
        claims={"run": str(run_id)},
    )


def _bounded_fields(entity, selected_fields):
    config = ENTITY_CONFIG.get(entity)
    if config is None:
        raise BridgeError("invalid_request", "The selected ERP entity is unavailable.", 400)
    if selected_fields is None:
        selected_fields = []
    if not isinstance(selected_fields, list) or len(selected_fields) > MAX_AGENT_FIELDS:
        raise BridgeError("invalid_request", f"Choose at most {MAX_AGENT_FIELDS} ERP fields.", 400)
    selected_fields = [str(field).strip() for field in selected_fields if str(field).strip()]
    if len(selected_fields) != len(set(selected_fields)):
        raise BridgeError("invalid_request", "ERP fields must be unique.", 400)
    exposed = bridge_api.exposed_fields(config)
    if selected_fields and any(field not in exposed for field in selected_fields):
        raise BridgeError("invalid_request", "One or more requested ERP fields are unavailable.", 400)
    return config, selected_fields or list(exposed)[:8]


def read_erp_snapshot(
    *,
    user,
    company,
    branch,
    run_id,
    entity,
    selected_fields=None,
    filters=None,
    page_size=50,
    max_context_bytes=MAX_AGENT_CONTEXT_BYTES,
):
    """Read one bounded page through the same bridge used by external Hashy OS."""
    entity = str(entity or "").strip()
    config, selected_fields = _bounded_fields(entity, selected_fields)
    filters = [] if filters is None else filters
    if not isinstance(filters, list) or len(filters) > bridge_api.MAX_FILTERS:
        raise BridgeError("invalid_request", "ERP filters are invalid.", 400)
    try:
        bridge_api._apply_filters(config["model"].objects.none(), config, filters)
        page_size = max(1, min(int(page_size or 50), bridge_api.MAX_PAGE_SIZE))
    except (TypeError, ValueError, OverflowError) as exc:
        raise BridgeError("invalid_request", "ERP read arguments are invalid.", 400) from exc

    principal = bridge_principal(user=user, company=company, branch=branch, run_id=run_id)
    context_token = set_current_context(principal.context)
    try:
        response = bridge_api.search_read(
            principal,
            {
                "entity": entity,
                "fields": selected_fields,
                "filters": filters,
                "page_size": page_size,
                "include_relation_labels": True,
            },
        )
    finally:
        reset_current_context(context_token)

    included = []
    used_bytes = 2
    for record in response["records"]:
        encoded = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if used_bytes + len(encoded) + 1 > max_context_bytes:
            break
        included.append(record)
        used_bytes += len(encoded) + 1
    truncated = bool(response.get("has_more") or len(included) < len(response["records"]))
    snapshot = {
        "entity": entity,
        "fields": selected_fields,
        "records": included,
        "truncated": truncated,
        "scope": {"company_id": company.pk, "branch_id": branch.pk},
    }
    return snapshot, len(included), truncated


def read_erp_schema(*, user, company, branch, run_id, entity=None, query=None):
    principal = bridge_principal(user=user, company=company, branch=branch, run_id=run_id)
    entity = str(entity or "").strip()
    query = str(query or "").strip()
    payload = {"entity": entity} if entity else {"catalog_only": True, "query": query, "page_size": 50}
    context_token = set_current_context(principal.context)
    try:
        return bridge_api.schema(principal, payload)
    finally:
        reset_current_context(context_token)


def execute_read_tool(*, user, company, branch, run_id, name, arguments, page_size=50):
    """Execute only allow-listed read tools; no write adapter exists here."""
    if not isinstance(arguments, dict):
        return {"status": "error", "message": "Tool arguments must be a JSON object."}
    try:
        if name == "erp_schema":
            return {
                "status": "completed",
                "schema": read_erp_schema(
                    user=user,
                    company=company,
                    branch=branch,
                    run_id=run_id,
                    entity=arguments.get("entity"),
                    query=arguments.get("query"),
                ),
            }
        if name == "erp_read":
            snapshot, record_count, truncated = read_erp_snapshot(
                user=user,
                company=company,
                branch=branch,
                run_id=run_id,
                entity=arguments.get("entity"),
                selected_fields=arguments.get("fields"),
                filters=arguments.get("filters"),
                page_size=arguments.get("page_size", page_size),
            )
            return {
                "status": "completed",
                "snapshot": snapshot,
                "record_count": record_count,
                "truncated": truncated,
            }
        return {"status": "denied", "message": "Only governed ERP read tools are available."}
    except BridgeError as exc:
        return {"status": "error", "message": str(exc)}
