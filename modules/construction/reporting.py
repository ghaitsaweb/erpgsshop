"""Canonical Construction reporting primitives used by the workspace dashboards."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum

from .models import (
    ConstructionBOQ,
    ConstructionBOQItem,
    ConstructionCostSheetItem,
    ConstructionEquipmentFacility,
    ConstructionIssueLog,
    ConstructionJobOrder,
    ConstructionProgressLog,
    ConstructionResourceActualizationLine,
    ConstructionTimesheetLine,
)


ZERO = Decimal("0")
HUNDRED = Decimal("100")


def _as_date(value, fallback):
    if not value:
        return fallback
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return fallback


def _current_boq(project):
    return (
        ConstructionBOQ.objects.filter(project_id=project.pk)
        .exclude(status="cancelled")
        .order_by("-revision", "-id")
        .first()
    )


def _weighted_boq_rows(project):
    boq = _current_boq(project)
    if boq is None:
        return []
    items = list(
        ConstructionBOQItem.objects.filter(boq_id=boq.pk, is_leaf_node=True)
        .values("id", "description", "quantity", "unit", "budget_cost", "unit_price")
        .order_by("sequence", "id")
    )
    if not items:
        return []
    cost_sheet_dates = {}
    for row in ConstructionCostSheetItem.objects.filter(
        cost_sheet__project_id=project.pk, boq_item_id__in=[item["id"] for item in items]
    ).values("boq_item_id", "planned_start", "planned_end").order_by("cost_sheet_id", "id"):
        current = cost_sheet_dates.get(row["boq_item_id"])
        if current is None:
            cost_sheet_dates[row["boq_item_id"]] = (row["planned_start"], row["planned_end"])
    rows = []
    for item in items:
        weight = (item["quantity"] or ZERO) * (item["budget_cost"] or item["unit_price"] or ZERO)
        rows.append({
            **item,
            "weight": weight,
            "planned_start": (cost_sheet_dates.get(item["id"]) or (None, None))[0] or project.start_date,
            "planned_end": (cost_sheet_dates.get(item["id"]) or (None, None))[1] or project.end_date or project.start_date,
        })
    return rows


def _latest_progress_by_job(project_id, cutoff=None):
    logs = ConstructionProgressLog.objects.filter(job_order__project_id=project_id)
    if cutoff:
        logs = logs.filter(log_date__lte=cutoff)
    latest = {}
    for row in logs.values("job_order_id", "progress", "completed_quantity", "cumulative_quantity", "log_date", "id").order_by("job_order_id", "log_date", "id"):
        latest[row["job_order_id"]] = row
    return latest


def build_construction_s_curve(project, start_date=None, end_date=None, points=30):
    """Return budget-weighted planned and actual progress over a date spine."""
    rows = _weighted_boq_rows(project)
    if not rows:
        return {"project": project, "rows": [], "planned": [], "actual": [], "weight": ZERO}
    start_date = start_date or min(row["planned_start"] for row in rows)
    end_date = end_date or max(row["planned_end"] for row in rows)
    if end_date < start_date:
        end_date = start_date
    day_count = (end_date - start_date).days
    step = max(1, (day_count + max(points, 2) - 1) // max(points, 2))
    spine = []
    cursor = start_date
    while cursor < end_date:
        spine.append(cursor)
        cursor += timedelta(days=step)
    spine.append(end_date)
    total_weight = sum((row["weight"] for row in rows), ZERO)
    if total_weight <= ZERO:
        total_weight = sum((row["quantity"] or ZERO for row in rows), ZERO) or Decimal("1")
        for row in rows:
            row["weight"] = row["quantity"] or ZERO
    jobs = list(
        ConstructionJobOrder.objects.filter(
            project_id=project.pk,
            boq_item_id__in=[row["id"] for row in rows],
        ).exclude(status="cancelled").values("id", "boq_item_id", "planned_quantity")
    )
    jobs_by_item = defaultdict(list)
    for job in jobs:
        jobs_by_item[job["boq_item_id"]].append(job)
    progress_rows = list(
        ConstructionProgressLog.objects.filter(job_order__project_id=project.pk)
        .values("job_order_id", "progress", "log_date", "id")
        .order_by("log_date", "id")
    )
    latest_by_job = {}
    progress_cursor = 0
    series = []
    for point in spine:
        planned_weight = ZERO
        actual_weight = ZERO
        while progress_cursor < len(progress_rows) and progress_rows[progress_cursor]["log_date"] <= point:
            log = progress_rows[progress_cursor]
            latest_by_job[log["job_order_id"]] = log
            progress_cursor += 1
        for row in rows:
            if point >= row["planned_end"]:
                planned_fraction = Decimal("1")
            elif point <= row["planned_start"]:
                planned_fraction = ZERO
            else:
                duration = max((row["planned_end"] - row["planned_start"]).days, 1)
                planned_fraction = Decimal((point - row["planned_start"]).days) / Decimal(duration)
            planned_weight += row["weight"] * planned_fraction
            item_jobs = jobs_by_item.get(row["id"], [])
            planned_job_qty = sum((job["planned_quantity"] or ZERO for job in item_jobs), ZERO)
            if item_jobs:
                actual_job_qty = sum(
                    (job["planned_quantity"] or ZERO)
                    * min(max((latest_by_job.get(job["id"], {}).get("progress") or ZERO) / HUNDRED, ZERO), Decimal("1"))
                    for job in item_jobs
                )
                item_fraction = actual_job_qty / planned_job_qty if planned_job_qty else max(
                    (latest_by_job.get(job["id"], {}).get("progress") or ZERO) / HUNDRED for job in item_jobs
                )
                actual_weight += row["weight"] * min(max(item_fraction, ZERO), Decimal("1"))
        series.append({
            "date": point,
            "planned": (planned_weight / total_weight * HUNDRED).quantize(Decimal("0.01")),
            "actual": (actual_weight / total_weight * HUNDRED).quantize(Decimal("0.01")),
        })
    return {
        "project": project,
        "rows": series,
        "planned": [(row["date"], row["planned"]) for row in series],
        "actual": [(row["date"], row["actual"]) for row in series],
        "weight": total_weight,
    }


def build_construction_daily_site_report(projects, params=None):
    """Build HMX-style Daily Site Reporting KPIs and project roll-up."""
    params = params or {}
    today = date.today()
    date_from = _as_date(params.get("date_from"), today - timedelta(days=30))
    date_to = _as_date(params.get("date_to"), today)
    if date_to < date_from:
        date_from, date_to = date_to, date_from
    project_id = str(params.get("project") or params.get("project_id") or "").strip()
    customer_id = str(params.get("customer") or params.get("customer_id") or "").strip()
    if project_id.isdigit():
        projects = projects.filter(pk=int(project_id))
    if customer_id.isdigit():
        projects = projects.filter(customer_id=int(customer_id))
    project_rows = list(projects.values("id", "code", "name", "customer__name", "status", "progress"))
    project_ids = [row["id"] for row in project_rows]
    if not project_ids:
        return {
            "date_from": date_from,
            "date_to": date_to,
            "metrics": {"activity_days": 0, "labour_hours": ZERO, "pm_hours": ZERO, "material_lines": 0, "open_issues": 0},
            "projects": [],
            "curve": None,
        }
    progress_logs = ConstructionProgressLog.objects.filter(
        job_order__project_id__in=project_ids, log_date__range=(date_from, date_to)
    )
    timesheets = ConstructionTimesheetLine.objects.filter(
        timesheet__project_id__in=project_ids, work_date__range=(date_from, date_to)
    )
    facilities = ConstructionEquipmentFacility.objects.filter(
        job_order__project_id__in=project_ids, start_date__lte=date_to
    ).filter(end_date__isnull=True) | ConstructionEquipmentFacility.objects.filter(
        job_order__project_id__in=project_ids, start_date__lte=date_to, end_date__gte=date_from
    )
    actual_lines = ConstructionResourceActualizationLine.objects.filter(
        actualization__project_id__in=project_ids,
        actualization__actualization_date__range=(date_from, date_to),
    )
    issue_rows = ConstructionIssueLog.objects.filter(
        project_id__in=project_ids, status__in={"open", "in_progress"}
    ).values("project_id").annotate(total=Count("id"))
    grouped = {row["id"]: {"activity_days": 0, "labour_hours": ZERO, "pm_hours": ZERO, "material_lines": 0, "open_issues": 0} for row in project_rows}
    for project_id_value, activity_day in progress_logs.values_list("job_order__project_id", "log_date").distinct():
        grouped[project_id_value]["activity_days"] += 1
    for project_id_value, hours in timesheets.values("timesheet__project_id").annotate(total=Sum("hours")):
        grouped[project_id_value]["labour_hours"] = hours or ZERO
    for project_id_value, hours in facilities.values("job_order__project_id").annotate(total=Sum("actual_hours")):
        grouped[project_id_value]["pm_hours"] = hours or ZERO
    for project_id_value, total in actual_lines.filter(resource_type="material").values(
        "actualization__project_id"
    ).annotate(total=Count("id")):
        grouped[project_id_value]["material_lines"] = total
    for row in issue_rows:
        grouped[row["project_id"]]["open_issues"] = row["total"]
    for row in project_rows:
        row.update(grouped[row["id"]])
    metrics = {
        "activity_days": progress_logs.values("log_date").distinct().count(),
        "labour_hours": timesheets.aggregate(total=Sum("hours"))["total"] or ZERO,
        "pm_hours": facilities.aggregate(total=Sum("actual_hours"))["total"] or ZERO,
        "material_lines": actual_lines.filter(resource_type="material").count(),
        "open_issues": sum(row["open_issues"] for row in project_rows),
    }
    selected_project = projects.order_by("code").first()
    curve = build_construction_s_curve(selected_project, date_from, date_to) if selected_project else None
    return {"date_from": date_from, "date_to": date_to, "metrics": metrics, "projects": project_rows, "curve": curve}
