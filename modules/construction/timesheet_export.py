"""Construction Timesheet XLSX export.

This module owns the HMX-style report payload normalization, matrix grouping,
and workbook generation. The apphub view only supplies the already scoped
Construction queryset and streams the resulting bytes.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO

from django.core.exceptions import ValidationError
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


ALLOWED_DIMENSIONS = {"employee", "project", "task", "week", "month", "entry"}
ALLOWED_COLUMN_GROUPS = {"day", "week", "month"}
ALLOWED_VALUE_FORMATS = {"decimal", "hhmm"}
ALLOWED_STATUSES = {"draft", "submitted", "approved"}
PRESET_LABELS = {
    "this_week": "This Week",
    "this_month": "This Month",
    "last_month": "Last Month",
    "last_7_days": "Last 7 Days",
    "last_30_days": "Last 30 Days",
    "ytd": "YTD",
    "all_time": "All Time",
    "custom": "Custom",
}
DIMENSION_LABELS = {
    "employee": "Employee",
    "project": "Project",
    "task": "Task",
    "week": "Date (Week)",
    "month": "Date (Month)",
    "entry": "Entries",
}
XLSX_MIMETYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass
class ColumnMeta:
    key: str
    label: str
    sort_value: str


@dataclass
class MatrixNode:
    key: str
    label: str
    depth: int
    sort_value: str
    cells: dict[str, float] = field(default_factory=dict)
    total: float = 0.0
    children_map: dict[str, "MatrixNode"] = field(default_factory=dict)
    children: list["MatrixNode"] = field(default_factory=list)


def _param_list(params, key):
    getter = getattr(params, "getlist", None)
    if callable(getter):
        values = getter(key)
        if values:
            return values
    value = params.get(key) if params is not None else None
    if value in (None, ""):
        return []
    return value if isinstance(value, (list, tuple)) else [value]


def _parse_date(value, field_name):
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise ValidationError(f"{field_name} must be a valid date.") from exc


def _date_range(params):
    preset = str(
        params.get("preset")
        or params.get("date_preset")
        or ("custom" if params.get("date_from") or params.get("date_to") else "this_month")
    )
    if preset not in PRESET_LABELS:
        raise ValidationError("Unsupported date preset.")
    today = timezone.localdate()
    if preset == "all_time":
        return preset, None, None
    if preset == "this_week":
        start = today - timedelta(days=today.weekday())
        return preset, start, start + timedelta(days=6)
    if preset == "this_month":
        start = today.replace(day=1)
        next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        return preset, start, next_month - timedelta(days=1)
    if preset == "last_month":
        this_month = today.replace(day=1)
        last_day = this_month - timedelta(days=1)
        return preset, last_day.replace(day=1), last_day
    if preset in {"last_7_days", "last_30_days"}:
        days = 7 if preset == "last_7_days" else 30
        return preset, today - timedelta(days=days - 1), today
    if preset == "ytd":
        return preset, today.replace(month=1, day=1), today
    date_from = _parse_date(params.get("date_from"), "Date From")
    date_to = _parse_date(params.get("date_to"), "Date To")
    if not date_from or not date_to:
        raise ValidationError("Date range is required for a custom Timesheet export.")
    if date_from > date_to:
        raise ValidationError("Date From must be before or equal to Date To.")
    return preset, date_from, date_to


def _dimensions(params):
    row_group = str(params.get("row_group") or "employee")
    drilldown = _param_list(params, "row_drilldown") or (
        ["project", "task"] if row_group == "employee" else []
    )
    result = []
    for dimension in [row_group, *drilldown]:
        dimension = str(dimension or "").strip()
        if dimension and dimension not in result:
            if dimension not in ALLOWED_DIMENSIONS:
                raise ValidationError("Unsupported row grouping.")
            result.append(dimension)
    return result or ["employee"]


def _column_group(params):
    value = str(params.get("column_group") or "week")
    if value not in ALLOWED_COLUMN_GROUPS:
        raise ValidationError("Unsupported column grouping.")
    return value


def _normalize_statuses(params):
    statuses = [str(item).strip() for item in _param_list(params, "included_statuses") if str(item).strip()]
    if not statuses:
        statuses = ["approved"]
    invalid = set(statuses) - ALLOWED_STATUSES
    if invalid:
        raise ValidationError("Unsupported timesheet status for export.")
    return list(dict.fromkeys(statuses))


def _project_label(project):
    if not project:
        return "Unassigned"
    code = str(getattr(project, "code", "") or "").strip()
    name = str(getattr(project, "name", "") or "").strip()
    return " · ".join(value for value in (code, name) if value) or f"Project #{project.pk}"


def _job_label(job_order):
    if not job_order:
        return "Unassigned"
    number = str(getattr(job_order, "number", "") or "").strip()
    title = str(getattr(job_order, "title", "") or "").strip()
    return " · ".join(value for value in (number, title) if value) or f"Job Order #{job_order.pk}"


def _normalized_rows(lines):
    rows = []
    for line in lines:
        employee = getattr(line, "employee", None)
        project = getattr(getattr(line, "timesheet", None), "project", None)
        job_order = getattr(line, "job_order", None)
        rows.append({
            "id": line.pk,
            "date": line.work_date,
            "employee_id": getattr(employee, "pk", None),
            "employee_name": str(getattr(employee, "name", "") or "Unassigned"),
            "project_id": getattr(project, "pk", None),
            "project_name": _project_label(project),
            "task_id": getattr(job_order, "pk", None),
            "task_name": _job_label(job_order),
            "name": line.description or "Entry",
            "duration_hours": float(line.hours or Decimal("0")),
            "status": str(getattr(getattr(line, "timesheet", None), "status", "") or "").title(),
        })
    return rows


def _column_meta(day, group):
    if group == "day":
        key = day.isoformat()
        return ColumnMeta(key, day.strftime("%d %b"), key)
    if group == "month":
        key = day.strftime("%Y-%m")
        return ColumnMeta(key, day.strftime("%b %Y"), f"{key}-01")
    week = ((day.day - 1) // 7) + 1
    month = day.strftime("%Y-%m")
    key = f"{month}-W{week}"
    return ColumnMeta(key, f"{day.strftime('%b')} - W{week}", f"{month}-{1 + ((week - 1) * 7):02d}")


def _dimension_meta(row, dimension):
    if dimension == "employee":
        return row["employee_id"] or "unassigned", row["employee_name"] or "Unassigned", row["employee_name"].lower()
    if dimension == "project":
        return row["project_id"] or "unassigned", row["project_name"], row["project_name"].lower()
    if dimension == "task":
        return row["task_id"] or "unassigned", row["task_name"], row["task_name"].lower()
    if dimension == "week":
        column = _column_meta(row["date"], "week")
        return column.key, column.label, column.sort_value
    if dimension == "month":
        column = _column_meta(row["date"], "month")
        return column.key, column.label, column.sort_value
    return row["id"], f"{row['date'].isoformat()} - {row['name']}", row["date"].isoformat()


def _build_matrix(rows, dimensions, column_group):
    columns = {}
    root = MatrixNode("root", "root", -1, "")
    column_totals = {}
    grand_total = 0.0
    for row in rows:
        column = _column_meta(row["date"], column_group)
        columns[column.key] = column
        amount = row["duration_hours"]
        column_totals[column.key] = round(column_totals.get(column.key, 0.0) + amount, 2)
        grand_total = round(grand_total + amount, 2)
        parent = root
        for depth, dimension in enumerate(dimensions):
            value, label, sort_value = _dimension_meta(row, dimension)
            key = f"{parent.key}/{dimension}:{value}"
            node = parent.children_map.get(key)
            if node is None:
                node = MatrixNode(key, label, depth, sort_value)
                parent.children_map[key] = node
            node.cells[column.key] = round(node.cells.get(column.key, 0.0) + amount, 2)
            node.total = round(node.total + amount, 2)
            parent = node
    ordered_columns = sorted(columns.values(), key=lambda item: item.sort_value)
    _finalize(root)
    return root.children, ordered_columns, column_totals, grand_total


def _finalize(node):
    node.children = sorted(node.children_map.values(), key=lambda item: item.sort_value)
    node.children_map = {}
    for child in node.children:
        _finalize(child)


def _flatten(nodes):
    for node in nodes:
        yield node
        yield from _flatten(node.children)


def _styles():
    side = Side(style="thin", color="E6EAF1")
    return {
        "title": Font(name="Calibri", bold=True, size=14, color="1C4F92"),
        "meta_label": Font(name="Cambria", bold=True, size=10, color="5B6776"),
        "meta_value": Font(name="Cambria", size=10, color="1F2733"),
        "header": Font(name="Cambria", bold=True, size=11, color="FFFFFF"),
        "body": Font(name="Cambria", size=10.5, color="1F2733"),
        "total": Font(name="Cambria", bold=True, size=11, color="1C4F92"),
        "title_fill": PatternFill("solid", fgColor="EBF1FD"),
        "header_fill": PatternFill("solid", fgColor="16407A"),
        "header_value_fill": PatternFill("solid", fgColor="2A5EA2"),
        "total_fill": PatternFill("solid", fgColor="EAF0FB"),
        "border": Border(left=side, right=side, top=side, bottom=side),
    }


def _duration(cell, value, value_format, styles, total=False):
    cell.value = float(value or 0)
    cell.number_format = "[h]:mm" if value_format == "hhmm" else "0.00"
    if value_format == "hhmm":
        cell.value = cell.value / 24
    cell.font = styles["total"] if total else styles["body"]
    cell.fill = styles["total_fill"] if total else PatternFill(fill_type=None)
    cell.border = styles["border"]
    cell.alignment = Alignment(horizontal="right", vertical="center")


def build_construction_timesheet_xlsx(lines, params, *, user=None, company_name=""):
    """Return ``(workbook_bytes, filename)`` for a scoped Timesheet queryset."""
    preset, date_from, date_to = _date_range(params)
    statuses = _normalize_statuses(params)
    dimensions = _dimensions(params)
    column_group = _column_group(params)
    value_format = str(params.get("value_format") or "decimal")
    if value_format not in ALLOWED_VALUE_FORMATS:
        raise ValidationError("Unsupported value format.")
    lines = lines.filter(timesheet__status__in=statuses)
    if date_from:
        lines = lines.filter(work_date__gte=date_from)
    if date_to:
        lines = lines.filter(work_date__lte=date_to)
    rows = _normalized_rows(lines.select_related("timesheet__project", "employee", "job_order"))
    nodes, columns, column_totals, grand_total = _build_matrix(rows, dimensions, column_group)
    workbook = Workbook()
    report = workbook.active
    report.title = "Timesheet Report"
    raw = workbook.create_sheet("Raw Lines")
    styles = _styles()
    last_col = max(3, len(columns) + 2)
    report.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    report.sheet_view.showGridLines = False
    report["A1"] = "Construction Timesheet Report"
    report["A1"].font = styles["title"]
    report["A1"].fill = styles["title_fill"]
    report["A1"].alignment = Alignment(indent=1)
    period = "All Time" if preset == "all_time" else f"{date_from:%d %b %Y} - {date_to:%d %b %Y} ({PRESET_LABELS[preset]})"
    metadata = [
        ("Company", company_name or "Construction"),
        ("Period", period),
        ("Rows / Columns", f"{' > '.join(DIMENSION_LABELS[item] for item in dimensions)} x {column_group.title()}"),
        ("Measure", "Sum of Duration (hours)"),
        ("Generated", f"{timezone.localtime():%d %b %Y %H:%M} - {getattr(user, 'username', '')}"),
    ]
    for index, (label, value) in enumerate(metadata, start=2):
        report.cell(index, 1, label).font = styles["meta_label"]
        report.cell(index, 2, value).font = styles["meta_value"]
        if last_col > 2:
            report.merge_cells(start_row=index, start_column=2, end_row=index, end_column=last_col)
    header_row = 8
    report.freeze_panes = "B9"
    headers = [DIMENSION_LABELS[dimensions[0]], *[item.label for item in columns], "Total"]
    for index, value in enumerate(headers, start=1):
        cell = report.cell(header_row, index, value)
        cell.font = styles["header"]
        cell.fill = styles["header_value_fill"] if 1 < index < len(headers) else styles["header_fill"]
        cell.border = styles["border"]
        cell.alignment = Alignment(horizontal="left" if index == 1 else "right", indent=1 if index == 1 else 0)
    current = header_row + 1
    for node in _flatten(nodes):
        label = report.cell(current, 1, node.label)
        label.font = styles["body"]
        label.border = styles["border"]
        label.alignment = Alignment(indent=1 + min(node.depth, 2) * 2)
        for column_index, column in enumerate(columns, start=2):
            _duration(report.cell(current, column_index), node.cells.get(column.key, 0), value_format, styles)
        _duration(report.cell(current, len(columns) + 2), node.total, value_format, styles, total=True)
        current += 1
    label = report.cell(current, 1, "Total")
    label.font = styles["total"]
    label.fill = styles["total_fill"]
    label.border = styles["border"]
    for column_index, column in enumerate(columns, start=2):
        _duration(report.cell(current, column_index), column_totals.get(column.key, 0), value_format, styles, total=True)
    _duration(report.cell(current, len(columns) + 2), grand_total, value_format, styles, total=True)
    report.column_dimensions["A"].width = 38
    for column_index in range(2, len(columns) + 2):
        report.column_dimensions[get_column_letter(column_index)].width = 15
    report.column_dimensions[get_column_letter(len(columns) + 2)].width = 13

    raw_headers = ["Date", "Employee", "Project", "Task", "Duration (h)", "Status"]
    raw.freeze_panes = "A2"
    raw.sheet_view.showGridLines = False
    for index, value in enumerate(raw_headers, start=1):
        cell = raw.cell(1, index, value)
        cell.font = styles["header"]
        cell.fill = styles["header_value_fill"]
        cell.border = styles["border"]
    for row_index, row in enumerate(rows, start=2):
        values = [row["date"].isoformat(), row["employee_name"], row["project_name"], row["task_name"], row["duration_hours"], row["status"]]
        for column_index, value in enumerate(values, start=1):
            cell = raw.cell(row_index, column_index, value)
            cell.font = styles["body"]
            cell.border = styles["border"]
            if column_index == 5:
                _duration(cell, value, value_format, styles)
    for index, width in enumerate((12, 24, 30, 30, 14, 14), start=1):
        raw.column_dimensions[get_column_letter(index)].width = width
    output = BytesIO()
    workbook.save(output)
    if preset == "all_time" or not date_from or not date_to:
        filename = "Construction_Timesheet_Report_all_time.xlsx"
    else:
        filename = f"Construction_Timesheet_Report_{date_from.isoformat()}_{date_to.isoformat()}.xlsx"
    return output.getvalue(), filename
