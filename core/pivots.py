"""Generic, inheritable pivot definitions and bounded matrix rendering.

Business modules own their datasets and register only metadata here.  The
core never imports a module model; it receives already aggregated facts and
turns them into the same reusable pivot presentation for every installed
module.
"""

import re
from collections.abc import Mapping
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse


_PIVOT_DEFINITIONS = {}
_SEQUENCE_KEYS = ("dimensions", "columns", "measures")


def _merge_keyed_sequence(inherited, additions, section):
    merged = [deepcopy(item) for item in inherited]
    positions = {item.get("key"): index for index, item in enumerate(merged)}
    for item in additions:
        if not isinstance(item, dict) or not item.get("key"):
            raise ImproperlyConfigured(
                f"Pivot {section} entries must be mappings with a stable key."
            )
        item = deepcopy(item)
        position = positions.get(item["key"])
        if position is None:
            positions[item["key"]] = len(merged)
            merged.append(item)
        else:
            merged[position] = {**merged[position], **item}
    return merged


def _merge_definition(parent, definition):
    merged = deepcopy(parent)
    for key, value in definition.items():
        if key in _SEQUENCE_KEYS:
            merged[key] = _merge_keyed_sequence(merged.get(key, ()), value, key)
        elif key == "defaults":
            merged[key] = {**merged.get(key, {}), **deepcopy(value)}
        else:
            merged[key] = deepcopy(value)
    return merged


def _validate_definition(key, definition):
    if not definition.get("title"):
        raise ImproperlyConfigured(f"Pivot '{key}' requires a title.")
    for section in _SEQUENCE_KEYS:
        entries = definition.get(section, ())
        if not isinstance(entries, (list, tuple)):
            raise ImproperlyConfigured(f"Pivot '{key}' {section} must be a list.")
        keys = [entry.get("key") for entry in entries if isinstance(entry, dict)]
        if len(keys) != len(entries) or any(not item for item in keys):
            raise ImproperlyConfigured(
                f"Pivot '{key}' {section} entries require stable keys."
            )
        if len(keys) != len(set(keys)):
            raise ImproperlyConfigured(f"Pivot '{key}' has duplicate {section} keys.")
        for entry in entries:
            if not entry.get("label"):
                raise ImproperlyConfigured(
                    f"Pivot '{key}' {section} '{entry['key']}' requires a label."
                )

    defaults = definition.get("defaults", {})
    dimension_keys = {item["key"] for item in definition.get("dimensions", ())}
    column_keys = {item["key"] for item in definition.get("columns", ())}
    measure_keys = {item["key"] for item in definition.get("measures", ())}
    if any(item not in dimension_keys for item in defaults.get("rows", ())):
        raise ImproperlyConfigured(f"Pivot '{key}' has an unknown default row.")
    if defaults.get("column") not in column_keys:
        raise ImproperlyConfigured(f"Pivot '{key}' has an unknown default column.")
    if any(item not in measure_keys for item in defaults.get("measures", ())):
        raise ImproperlyConfigured(f"Pivot '{key}' has an unknown default measure.")


def register_pivot_definition(key, definition, *, extends=None, override=False):
    """Register a module pivot, optionally inheriting a core or add-on pivot.

    Keyed dimensions, columns, and measures are merged in place, so an add-on
    can modify one inherited entry without copying the full base definition.
    Repeating an identical registration is safe for Django app reloads.
    """

    if not isinstance(definition, dict):
        raise ImproperlyConfigured(f"Pivot '{key}' definition must be a mapping.")
    parent = {}
    if extends:
        parent = _PIVOT_DEFINITIONS.get(extends)
        if parent is None:
            raise ImproperlyConfigured(
                f"Pivot '{key}' extends unknown definition '{extends}'."
            )
    registered = _merge_definition(parent, definition)
    registered["key"] = str(key)
    registered["extends"] = extends
    _validate_definition(key, registered)
    existing = _PIVOT_DEFINITIONS.get(key)
    if existing is not None and existing != registered and not override:
        raise ImproperlyConfigured(f"Pivot '{key}' is already registered.")
    _PIVOT_DEFINITIONS[key] = registered
    return deepcopy(registered)


def get_pivot_definition(key):
    definition = _PIVOT_DEFINITIONS.get(key)
    if definition is None:
        raise ImproperlyConfigured(f"Pivot '{key}' is not registered.")
    return deepcopy(definition)


def _parameter_values(params, key):
    if hasattr(params, "getlist"):
        return [str(value) for value in params.getlist(key)]
    value = params.get(key)
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]


def resolve_pivot_selection(key, params=None):
    definition = get_pivot_definition(key)
    params = params or {}
    defaults = definition["defaults"]
    dimension_keys = [item["key"] for item in definition["dimensions"]]
    column_keys = [item["key"] for item in definition["columns"]]
    measure_keys = [item["key"] for item in definition["measures"]]

    requested_rows = _parameter_values(params, "row")
    rows = [item for item in requested_rows if item in dimension_keys]
    if not rows:
        rows = list(defaults["rows"])
    column = str(params.get("period", defaults["column"]))
    if column not in column_keys:
        column = defaults["column"]
    requested_measures = _parameter_values(params, "measure")
    measures = [item for item in requested_measures if item in measure_keys]
    if not measures:
        measures = list(defaults["measures"])
    calculation = str(params.get("calculation", defaults.get("calculation", "sum")))
    if calculation not in {"sum", "count", "avg", "min", "max", "distinct"}:
        calculation = defaults.get("calculation", "sum")
    sort = str(params.get("sort", defaults.get("sort", "desc")))
    if sort not in {"asc", "desc"}:
        sort = defaults.get("sort", "desc")
    try:
        show = int(params.get("show", defaults.get("show", 25)))
    except (TypeError, ValueError):
        show = defaults.get("show", 25)
    if show not in {25, 50, 100}:
        show = defaults.get("show", 25)

    def enabled(name):
        return str(params.get(name, "")).lower() in {"1", "true", "on", "yes"}

    return {
        "rows": tuple(dict.fromkeys(rows)),
        "column": column,
        "measures": tuple(dict.fromkeys(measures)),
        "calculation": calculation,
        "sort": sort,
        "show": show,
        "swap": enabled("swap"),
        "heatmap": enabled("heatmap"),
        "trend": enabled("trend"),
        "chart_type": str(params.get("chart_type", "bar")),
    }


def _number(value):
    if value is None:
        return 0.0
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _measure_stats(value):
    if isinstance(value, Mapping):
        total = _number(value.get("sum", 0))
        count = _number(value.get("count", 0))
        minimum = value.get("min")
        maximum = value.get("max")
        return {
            "sum": total,
            "count": count,
            "min": None if minimum is None else _number(minimum),
            "max": None if maximum is None else _number(maximum),
            "distinct": _number(value.get("distinct", 0)),
        }
    numeric = _number(value)
    return {
        "sum": numeric,
        "count": 1.0,
        "min": numeric,
        "max": numeric,
        "distinct": 1.0,
    }


def _empty_stats():
    return {"sum": 0.0, "count": 0.0, "min": None, "max": None, "distinct": 0.0}


def _combine_stats(target, source):
    target["sum"] += source["sum"]
    target["count"] += source["count"]
    target["distinct"] += source["distinct"]
    if source["min"] is not None:
        target["min"] = source["min"] if target["min"] is None else min(target["min"], source["min"])
    if source["max"] is not None:
        target["max"] = source["max"] if target["max"] is None else max(target["max"], source["max"])


def _calculated_value(stats, calculation):
    if calculation == "avg":
        return stats["sum"] / stats["count"] if stats["count"] else 0.0
    if calculation == "min":
        return stats["min"] or 0.0
    if calculation == "max":
        return stats["max"] or 0.0
    return stats.get(calculation, stats["sum"])


def _display_number(value, style):
    if style == "integer":
        return str(int(round(value)))
    rendered = f"{value:.2f}".rstrip("0").rstrip(".")
    if style == "percent":
        return f"{rendered}%"
    return rendered


def _period_label(value, interval):
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        return str(value or "Unassigned")
    if interval == "year":
        return str(value.year)
    if interval == "quarter":
        return f"Q{((value.month - 1) // 3) + 1} {value.year}"
    return value.strftime("%b %Y")


def build_pivot_context(key, facts, selection, *, truncated=False):
    """Build a hierarchy and period matrix from bounded aggregate facts.

    Each fact contains ``dimensions`` (stable key/label pairs), ``period``, and
    numeric ``measures``. Querying and row-level security remain module-owned.
    """

    definition = get_pivot_definition(key)
    dimension_map = {item["key"]: item for item in definition["dimensions"]}
    measure_map = {item["key"]: item for item in definition["measures"]}
    column_map = {item["key"]: item for item in definition["columns"]}
    periods = sorted(
        {fact.get("period") for fact in facts if fact.get("period") is not None}
    )
    period_entries = [
        {
            "key": value.isoformat() if hasattr(value, "isoformat") else str(value),
            "value": value,
            "label": _period_label(value, selection["column"]),
        }
        for value in periods
    ]

    aggregates = {}
    rows = selection["rows"]
    for fact in facts:
        dimensions = fact.get("dimensions", {})
        period = fact.get("period")
        if period is None:
            continue
        for depth in range(1, len(rows) + 1):
            path = tuple(
                (
                    str(dimensions.get(dimension, {}).get("key", "")),
                    str(dimensions.get(dimension, {}).get("label", "Unassigned")),
                )
                for dimension in rows[:depth]
            )
            bucket = aggregates.setdefault((depth, path), {})
            cell = bucket.setdefault(
                period,
                {measure: _empty_stats() for measure in selection["measures"]},
            )
            for measure in selection["measures"]:
                _combine_stats(
                    cell[measure],
                    _measure_stats(fact.get("measures", {}).get(measure, 0)),
                )

    unsorted_rows = []
    for (depth, path), cells in sorted(
        aggregates.items(), key=lambda item: (item[0][1], item[0][0])
    ):
        rendered_cells = []
        totals = {measure: _empty_stats() for measure in selection["measures"]}
        previous = {measure: None for measure in selection["measures"]}
        for period in periods:
            values = cells.get(period, {})
            rendered_values = []
            for measure in selection["measures"]:
                stats = values.get(measure, _empty_stats())
                _combine_stats(totals[measure], stats)
                value = _calculated_value(stats, selection["calculation"])
                prior = previous[measure]
                rendered_values.append(
                    {
                        "key": measure,
                        "value": value,
                        "display": _display_number(
                            value,
                            "integer"
                            if selection["calculation"] in {"count", "distinct"}
                            else measure_map[measure].get("format", "number"),
                        ),
                        "trend": (
                            "up" if prior is not None and value > prior
                            else "down" if prior is not None and value < prior
                            else "flat"
                        ),
                    }
                )
                previous[measure] = value
            rendered_cells.append({"period": period, "values": rendered_values})
        total_values = {
            measure: _calculated_value(totals[measure], selection["calculation"])
            for measure in selection["measures"]
        }
        unsorted_rows.append(
            {
                "depth": depth,
                "path": path,
                "label": path[-1][1],
                "dimension_label": dimension_map[rows[depth - 1]]["label"],
                "cells": rendered_cells,
                "totals": [
                    {
                        "key": measure,
                        "display": _display_number(
                            total_values[measure],
                            "integer"
                            if selection["calculation"] in {"count", "distinct"}
                            else measure_map[measure].get("format", "number"),
                        ),
                        "value": total_values[measure],
                    }
                    for measure in selection["measures"]
                ],
                "sort_value": sum(total_values.values()),
            }
        )

    children = {}
    for row in unsorted_rows:
        children.setdefault(row["path"][:-1], []).append(row)
    matrix_rows = []

    def append_children(parent_path):
        siblings = sorted(
            children.get(parent_path, ()),
            key=lambda item: (item["sort_value"], item["label"]),
            reverse=selection["sort"] == "desc",
        )
        for child in siblings:
            matrix_rows.append(child)
            append_children(child["path"])

    append_children(())
    matrix_row_count = len(matrix_rows)
    matrix_rows = matrix_rows[: selection["show"]]
    maximum_value = max(
        (
            abs(value["value"])
            for row in matrix_rows
            for cell in row["cells"]
            for value in cell["values"]
        ),
        default=0,
    )
    for row in matrix_rows:
        for cell in row["cells"]:
            for value in cell["values"]:
                value["heat"] = (
                    round(abs(value["value"]) / maximum_value * 100)
                    if maximum_value
                    else 0
                )
                value["heat_alpha"] = round(0.08 + (value["heat"] / 100 * 0.32), 2)

    swapped_rows = []
    for index, period in enumerate(period_entries):
        swapped_rows.append(
            {
                "label": period["label"],
                "groups": [
                    {"label": row["label"], "values": row["cells"][index]["values"]}
                    for row in matrix_rows
                ],
            }
        )

    top_level_rows = [row for row in matrix_rows if row["depth"] == 1]
    chart_maximum = max((abs(row["sort_value"]) for row in top_level_rows), default=0)
    chart_rows = [
        {
            "label": row["label"],
            "value": row["sort_value"],
            "width": round(abs(row["sort_value"]) / chart_maximum * 100)
            if chart_maximum
            else 0,
        }
        for row in top_level_rows
    ]

    selected_measures = [
        {**measure_map[key], "selected": True} for key in selection["measures"]
    ]
    selected_row_keys = set(selection["rows"])
    selected_measure_keys = set(selection["measures"])
    return {
        **definition,
        "selection": selection,
        "dimensions": [
            {**item, "selected": item["key"] in selected_row_keys}
            for item in definition["dimensions"]
        ],
        "columns": [
            {**item, "selected": item["key"] == selection["column"]}
            for item in definition["columns"]
        ],
        "measures": [
            {**item, "selected": item["key"] in selected_measure_keys}
            for item in definition["measures"]
        ],
        "selected_measures": selected_measures,
        "selected_dimensions": [
            dimension_map[item] for item in selection["rows"]
        ],
        "periods": period_entries,
        "matrix_rows": matrix_rows,
        "matrix_row_count": matrix_row_count,
        "has_more_rows": matrix_row_count > len(matrix_rows),
        "swapped_rows": swapped_rows,
        "chart_rows": chart_rows,
        "truncated": bool(truncated),
    }


def _xlsx_column_name(index):
    value = index + 1
    label = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        label = chr(65 + remainder) + label
    return label


def _xlsx_cell(reference, value):
    if isinstance(value, (int, float, Decimal)):
        return f'<c r="{reference}"><v>{value}</v></c>'
    return (
        f'<c r="{reference}" t="inlineStr"><is><t xml:space="preserve">'
        f"{escape(str(value or ''))}</t></is></c>"
    )


def rows_xlsx_response(title, rows, *, sheet_name="Report"):
    """Build one bounded XLSX worksheet from plain scalar rows."""
    sheet_name = re.sub(r"[\\/*?:\[\]]", "-", str(sheet_name or "Report"))[:31] or "Report"
    sheet_rows = []
    for row_index, row in enumerate(rows, start=1):
        cells = "".join(
            _xlsx_cell(f"{_xlsx_column_name(column_index)}{row_index}", value)
            for column_index, value in enumerate(row)
        )
        sheet_rows.append(f'<row r="{row_index}">{cells}</row>')
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(sheet_rows)}</sheetData></worksheet>"
    )
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as workbook:
        workbook.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '</Types>',
        )
        workbook.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        )
        workbook.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{escape(sheet_name)}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        workbook.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '</Relationships>',
        )
        workbook.writestr("xl/worksheets/sheet1.xml", sheet_xml)

    filename = re.sub(r"[^a-z0-9]+", "-", str(title).lower()).strip("-") or "report"
    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return response


def pivot_xlsx_response(pivot):
    """Export the current bounded pivot matrix without module dependencies."""

    headers = ["Group"]
    for period in pivot["periods"]:
        headers.extend(
            f"{period['label']} · {measure['label']}"
            for measure in pivot["selected_measures"]
        )
    headers.extend(
        f"Total · {measure['label']}" for measure in pivot["selected_measures"]
    )
    rows = [headers]
    for row in pivot["matrix_rows"]:
        values = [f"{'  ' * max(row['depth'] - 1, 0)}{row['label']}"]
        values.extend(
            value["value"]
            for cell in row["cells"]
            for value in cell["values"]
        )
        values.extend(total["value"] for total in row["totals"])
        rows.append(values)

    return rows_xlsx_response(pivot["title"], rows, sheet_name="Pivot")


def maybe_export_pivot(request, analytics):
    if (
        request.GET.get("export") != "xlsx"
        or not analytics
        or not analytics.get("pivot")
    ):
        return None
    return pivot_xlsx_response(analytics["pivot"])


register_pivot_definition(
    "core.periodic",
    {
        "title": "Periodic Analysis",
        "dimensions": [],
        "columns": [
            {"key": "month", "label": "Month"},
            {"key": "quarter", "label": "Quarter"},
            {"key": "year", "label": "Year"},
        ],
        "measures": [],
        "defaults": {
            "rows": (),
            "column": "month",
            "measures": (),
            "calculation": "sum",
            "sort": "desc",
            "show": 25,
        },
    },
)
