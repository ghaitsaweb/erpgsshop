"""Bounded, row-scoped analytics for the Human Resources workspace."""

from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db.models import (
    BigIntegerField,
    Case,
    CharField,
    Count,
    DecimalField,
    DurationField,
    ExpressionWrapper,
    F,
    FloatField,
    IntegerField,
    Max,
    Min,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import (
    Cast,
    Coalesce,
    TruncMonth,
    TruncQuarter,
    TruncYear,
)
from django.urls import reverse
from django.utils import timezone

from core.models import Attendance, Employee
from core.pivots import build_pivot_context, resolve_pivot_selection
from modules.finance.models import ExpenseClaim, Loan
from modules.organization.context import get_current_context, scope_queryset as scope_organization_queryset
from modules.organization.dashboard import (
    branch_links,
    branch_nodes,
    money,
    parse_dashboard_period,
    period_label,
    quantity,
    status_rows,
)
from modules.organization.models import Branch

from .access import scope_hr_queryset
from .models import (
    CareerTransitionRequest,
    EmployeeLifecycleTask,
    EmployeeOffboarding,
    EmployeeOnboarding,
    EmploymentContract,
    LeaveRequest,
    OvertimeRequest,
    Payslip,
    TravelRequest,
    LifecycleStatus,
)
from .pivots import LIFECYCLE_ANALYSIS_PIVOT


ANALYTIC_FEATURES = {
    "dashboard",
    "my-dashboard",
    "director-dashboard",
    "hr-operational",
    "organization-chart",
    "onboarding-dashboard",
    "offboarding-dashboard",
    "onboarding-offboarding-analysis",
    "leave-dashboard",
    "leave-reporting",
    "overtime-analysis",
    "loan-analysis",
    "career-transition-analysis",
    "travel-reporting",
    "expense-analysis",
    "employee-analysis",
    "attendance-analysis",
    "leave-analysis",
    "payroll-analysis",
}


def _scoped(user, entity, model):
    return scope_organization_queryset(scope_hr_queryset(user, entity, model.objects.all()))


def _status_rows(queryset):
    rows = queryset.values("status").annotate(total=Count("id")).order_by("status")
    return [{"label": row["status"] or "Unassigned", "total": row["total"]} for row in rows]


def _metric(label, value, detail, tone="blue"):
    return {"label": label, "value": value or 0, "detail": detail, "tone": tone}


def _people_dashboard(user):
    employees = _scoped(user, "employees", Employee)
    leave = _scoped(user, "leave-requests", LeaveRequest)
    overtime = _scoped(user, "overtime", OvertimeRequest)
    attendance = _scoped(user, "attendance", Attendance)
    today = timezone.localdate()
    return {
        "metrics": [
            _metric("Visible Employees", employees.filter(status=Employee.Status.ACTIVE).count(), "Active employees in your access scope", "violet"),
            _metric("Present Today", attendance.filter(attendance_date=today, status=Attendance.Status.PRESENT).count(), "Attendance recorded today", "blue"),
            _metric("Leave Pending", leave.filter(status="submitted").count(), "Waiting for approval", "amber"),
            _metric("Overtime Pending", overtime.filter(status="submitted").count(), "Waiting for approval", "amber"),
        ],
        "breakdown_title": "Employees by department",
        "breakdown": [
            {"label": row["department"] or "Unassigned", "total": row["total"]}
            for row in employees.values("department")
            .annotate(total=Count("id"))
            .order_by("-total", "department")[:24]
        ],
        "recent_title": "Recently updated employees",
        "recent": list(employees.select_related("company").order_by("-updated_at")[:8]),
    }


def _lifecycle_dashboard(feature_slug, user, params=None):
    params = params or {}
    onboarding = feature_slug == "onboarding-dashboard"
    entity = "employee-onboarding" if onboarding else "employee-offboarding"
    model = EmployeeOnboarding if onboarding else EmployeeOffboarding
    parent_field = "onboarding" if onboarding else "offboarding"
    parent_prefix = f"{parent_field}__"
    today = timezone.localdate()
    processes = _scoped(user, entity, model)
    assigned_processes = processes.filter(checklist_tasks__responsible_user=user).distinct()
    tasks = _scoped(user, "employee-lifecycle-tasks", EmployeeLifecycleTask).filter(
        responsible_user=user,
        employee_confirmation=True,
        status=EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION,
        **{f"{parent_prefix}status__in": [LifecycleStatus.CONFIRM, LifecycleStatus.OVERDUE]},
    )
    if onboarding:
        current_month = today.replace(day=1)
        next_month = (current_month + timedelta(days=32)).replace(day=1)
        total_label = "Total New Joiner"
        total_value = processes.filter(
            status=LifecycleStatus.COMPLETED,
            created_at__date__gte=current_month,
            created_at__date__lt=next_month,
        ).count()
        progress_label = "Onboarding In Progress"
        tab_labels = ["Onboarding Checklist", "Asset Checklist", "Training", "E-Learning", "Need to Approve"]
    else:
        total_label = "Total Exit"
        total_value = assigned_processes.count()
        progress_label = "Offboarding In Progress"
        tab_labels = ["Offboarding Checklist", "Asset Checklist", "Exit Interview"]
    metrics = [
        _metric(total_label, total_value, "Records in your responsibility scope", "blue"),
        _metric(
            progress_label,
            assigned_processes.filter(status=LifecycleStatus.CONFIRM).count(),
            "On Going lifecycle processes",
            "violet",
        ),
        _metric(
            "Completed",
            assigned_processes.filter(status=LifecycleStatus.COMPLETED).count(),
            "Completed lifecycle processes",
            "green",
        ),
        _metric(
            "Overdue",
            assigned_processes.filter(
                checklist_tasks__responsible_user=user,
                checklist_tasks__deadline__lt=today,
                checklist_tasks__status__in=[
                    EmployeeLifecycleTask.Status.NOT_COMPLETED,
                    EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION,
                ],
            )
            .distinct()
            .count(),
            "Assigned incomplete tasks past deadline",
            "amber",
        ),
    ]
    tasks = tasks.select_related(
        "responsible_user",
        f"{parent_field}__employee",
        f"{parent_field}__employee__department_record",
    ).defer("attachment_content").order_by(F("deadline").asc(nulls_last=True), "-pk")
    paginator = Paginator(tasks, 20)
    page = paginator.get_page(params.get("page"))
    page.object_list = list(page.object_list)
    return {
        "template_name": "hr/lifecycle_dashboard.html",
        "metrics": metrics,
        "page": page,
        "onboarding": onboarding,
        "parent_field": parent_field,
        "tab_labels": tab_labels,
        "action_required": paginator.count,
        "has_context": assigned_processes.exists(),
    }


def _employee_analysis(user, params=None):
    """Build the HMX Department → Employee pivot with its three measures."""
    params = params or {}
    employees = _scoped(user, "employees", Employee)
    query = params.get("q", "").strip()[:120]
    department_filter = params.get("department", "").strip()
    if query:
        employees = employees.filter(
            Q(employee_id__icontains=query)
            | Q(name__icontains=query)
            | Q(department_record__name__icontains=query)
            | Q(department__icontains=query)
        )
    if department_filter.isdecimal():
        employees = employees.filter(department_record_id=int(department_filter))

    salary_output = DecimalField(max_digits=18, decimal_places=2)
    latest_running_wage = (
        EmploymentContract.objects.filter(
            employee_id=OuterRef("pk"),
            status=EmploymentContract.Status.ACTIVE,
        )
        .order_by("-start_date", "-pk")
        .values("base_salary")[:1]
    )
    employees = employees.annotate(
        analysis_department=Case(
            When(department_record__isnull=False, then=F("department_record__name")),
            When(~Q(department=""), then=F("department")),
            default=Value("Unassigned"),
            output_field=CharField(),
        ),
        analysis_male=Case(
            When(gender=Employee.Gender.MALE, then=Value(1)),
            default=Value(0),
            output_field=IntegerField(),
        ),
        analysis_female=Case(
            When(gender=Employee.Gender.FEMALE, then=Value(1)),
            default=Value(0),
            output_field=IntegerField(),
        ),
        analysis_salary=Coalesce(
            Subquery(latest_running_wage, output_field=salary_output),
            Value(Decimal("0.00")),
            output_field=salary_output,
        ),
    )
    totals = employees.aggregate(
        employees=Count("pk"),
        male=Count("pk", filter=Q(gender=Employee.Gender.MALE)),
        female=Count("pk", filter=Q(gender=Employee.Gender.FEMALE)),
        salary=Coalesce(
            Sum("analysis_salary"),
            Value(Decimal("0.00")),
            output_field=salary_output,
        ),
    )
    departments = list(
        employees.values("department_record_id", "analysis_department")
        .annotate(
            employee_count=Count("pk"),
            male_count=Count("pk", filter=Q(gender=Employee.Gender.MALE)),
            female_count=Count("pk", filter=Q(gender=Employee.Gender.FEMALE)),
            contract_wage=Coalesce(
                Sum("analysis_salary"),
                Value(Decimal("0.00")),
                output_field=salary_output,
            ),
        )
        .order_by("analysis_department", "department_record_id")[:100]
    )
    paginator = Paginator(
        employees.select_related("department_record", "company", "branch").order_by(
            "analysis_department", "name", "pk"
        ),
        50,
    )
    page = paginator.get_page(params.get("page"))
    page.object_list = list(page.object_list)
    return {
        "template_name": "hr/employee_analysis.html",
        "view_type": "employee_analysis",
        "metrics": [
            _metric("Employees", totals["employees"], "Rows in the selected scope", "blue"),
            _metric("Male", totals["male"], "HMX male_count measure", "violet"),
            _metric("Female", totals["female"], "HMX female_count measure", "amber"),
            _metric("Salary", totals["salary"], "Latest active contract wage", "green"),
        ],
        "departments": departments,
        "page": page,
        "query": query,
        "department_filter": department_filter,
    }


def _parse_analysis_date(value):
    value = str(value or "").strip()[:10]
    if not value:
        return "", None
    try:
        return value, date.fromisoformat(value)
    except ValueError:
        return value, None


def _filter_lifecycle_analysis(queryset, params, flow):
    query = str(params.get("q", "")).strip()[:120]
    department_filter = str(params.get("department", "")).strip()
    status_filter = str(params.get("status", "")).strip()
    start_from_value, start_from = _parse_analysis_date(params.get("start_from"))
    start_to_value, start_to = _parse_analysis_date(params.get("start_to"))

    if query:
        reference_prefix = query.split("/", 1)[0].upper()
        expected_prefix = "ONB" if flow == "onboarding" else "OFF"
        reference_id = query.rsplit("/", 1)[-1]
        reference_match = (
            Q(pk=int(reference_id))
            if reference_prefix == expected_prefix and reference_id.isdecimal()
            else Q(pk__in=[])
        )
        queryset = queryset.filter(
            Q(employee__employee_id__icontains=query)
            | Q(employee__name__icontains=query)
            | Q(employee__department_record__name__icontains=query)
            | Q(employee__department__icontains=query)
            | Q(employee__company__name__icontains=query)
            | Q(employee__company__code__icontains=query)
            | reference_match
        )
    if department_filter.isdecimal():
        queryset = queryset.filter(employee__department_record_id=int(department_filter))
    status_map = {
        "completed": (LifecycleStatus.COMPLETED,),
        "in_progress": (LifecycleStatus.SUBMITTED, LifecycleStatus.CONFIRM),
        "overdue": (LifecycleStatus.OVERDUE,),
        "cancelled": (LifecycleStatus.CANCELLED,),
    }
    if status_filter in status_map:
        queryset = queryset.filter(status__in=status_map[status_filter])
    if start_from:
        queryset = queryset.filter(start_date__gte=start_from)
    if start_to:
        queryset = queryset.filter(start_date__lte=start_to)
    return queryset, {
        "query": query,
        "department_filter": department_filter,
        "status_filter": status_filter if status_filter in status_map else "",
        "start_from": start_from_value,
        "start_to": start_to_value,
        "filter_error": (
            "Enter valid start dates in YYYY-MM-DD format."
            if (start_from_value and start_from is None) or (start_to_value and start_to is None)
            else ""
        ),
    }


def _lifecycle_duration_expression(end_field):
    return ExpressionWrapper(
        F(end_field) - F("start_date"),
        output_field=DurationField(),
    )


def _lifecycle_progress_expression(flow):
    progress = Cast("progress", output_field=FloatField())
    if flow == "onboarding":
        return progress
    return ExpressionWrapper(
        progress
        * Cast("checklist_weight", output_field=FloatField())
        / Value(100.0),
        output_field=FloatField(),
    )


def _lifecycle_period_expression(period):
    return {
        "quarter": TruncQuarter("start_date"),
        "year": TruncYear("start_date"),
    }.get(period, TruncMonth("start_date"))


def _lifecycle_task_count(parent_field, filters=None):
    queryset = EmployeeLifecycleTask.objects.filter(
        **{f"{parent_field}_id": OuterRef("pk")}
    )
    if filters is not None:
        queryset = queryset.filter(filters)
    queryset = (
        queryset.order_by()
        .values(parent_field)
        .annotate(total=Count("pk"))
        .values("total")[:1]
    )
    return Coalesce(
        Subquery(queryset, output_field=IntegerField()),
        Value(0),
        output_field=IntegerField(),
    )


def _duration_days(value):
    if not value:
        return 0
    return value.days + round(value.seconds / 86400, 2)


def _lifecycle_flow_totals(queryset, flow, end_field):
    completed_filter = Q(status=LifecycleStatus.COMPLETED) & Q(
        **{f"{end_field}__isnull": False}
    )
    return queryset.aggregate(
        records=Count("pk"),
        completed=Count("pk", filter=Q(status=LifecycleStatus.COMPLETED)),
        in_progress=Count(
            "pk",
            filter=Q(status__in=[LifecycleStatus.SUBMITTED, LifecycleStatus.CONFIRM]),
        ),
        overdue=Count("pk", filter=Q(status=LifecycleStatus.OVERDUE)),
        cancelled=Count("pk", filter=Q(status=LifecycleStatus.CANCELLED)),
        progress=Coalesce(
            Sum(_lifecycle_progress_expression(flow)),
            Value(0.0),
            output_field=FloatField(),
        ),
        duration=Coalesce(
            Sum(_lifecycle_duration_expression(end_field), filter=completed_filter),
            Value(timedelta(0)),
            output_field=DurationField(),
        ),
    )


LIFECYCLE_PIVOT_FACT_LIMIT = 2500


def _lifecycle_department_expression(prefix="employee__"):
    return Case(
        When(
            **{f"{prefix}department_record__isnull": False},
            then=F(f"{prefix}department_record__name"),
        ),
        When(~Q(**{f"{prefix}department": ""}), then=F(f"{prefix}department")),
        default=Value("Unassigned"),
        output_field=CharField(),
    )


def _lifecycle_pivot_facts(queryset, flow, end_field, period, row_dimensions):
    completed_filter = Q(status=LifecycleStatus.COMPLETED) & Q(
        **{f"{end_field}__isnull": False}
    )
    completed_indicator = Case(
        When(status=LifecycleStatus.COMPLETED, then=Value(1.0)),
        default=Value(0.0),
        output_field=FloatField(),
    )
    in_progress_indicator = Case(
        When(
            status__in=[LifecycleStatus.SUBMITTED, LifecycleStatus.CONFIRM],
            then=Value(1.0),
        ),
        default=Value(0.0),
        output_field=FloatField(),
    )
    overdue_indicator = Case(
        When(status=LifecycleStatus.OVERDUE, then=Value(1.0)),
        default=Value(0.0),
        output_field=FloatField(),
    )
    cancelled_indicator = Case(
        When(status=LifecycleStatus.CANCELLED, then=Value(1.0)),
        default=Value(0.0),
        output_field=FloatField(),
    )
    progress_expression = _lifecycle_progress_expression(flow)
    completed_duration = Case(
        When(completed_filter, then=_lifecycle_duration_expression(end_field)),
        default=Value(timedelta(0)),
        output_field=DurationField(),
    )
    annotations = {
        "analysis_period": _lifecycle_period_expression(period),
    }
    value_fields = ["analysis_period"]
    if "department" in row_dimensions:
        annotations["analysis_department"] = _lifecycle_department_expression()
        value_fields.extend(
            [
                "employee__company_id",
                "employee__department_record_id",
                "analysis_department",
            ]
        )
    if "employee" in row_dimensions:
        value_fields.extend(
            ["employee_id", "employee__employee_id", "employee__name"]
        )
    if "company" in row_dimensions:
        value_fields.extend(["employee__company_id", "employee__company__name"])
    if "status" in row_dimensions:
        value_fields.append("status")
    if "start_month" in row_dimensions:
        annotations["analysis_start_month"] = TruncMonth("start_date")
        value_fields.append("analysis_start_month")

    grouped = (
        queryset.annotate(**annotations)
        .values(*dict.fromkeys(value_fields))
        .annotate(
            records=Count("pk"),
            completed_sum=Coalesce(
                Sum(completed_indicator), Value(0.0), output_field=FloatField()
            ),
            completed_min=Min(completed_indicator),
            completed_max=Max(completed_indicator),
            completed_distinct=Count(completed_indicator, distinct=True),
            in_progress_sum=Coalesce(
                Sum(in_progress_indicator), Value(0.0), output_field=FloatField()
            ),
            in_progress_min=Min(in_progress_indicator),
            in_progress_max=Max(in_progress_indicator),
            in_progress_distinct=Count(in_progress_indicator, distinct=True),
            overdue_sum=Coalesce(
                Sum(overdue_indicator), Value(0.0), output_field=FloatField()
            ),
            overdue_min=Min(overdue_indicator),
            overdue_max=Max(overdue_indicator),
            overdue_distinct=Count(overdue_indicator, distinct=True),
            cancelled_sum=Coalesce(
                Sum(cancelled_indicator), Value(0.0), output_field=FloatField()
            ),
            cancelled_min=Min(cancelled_indicator),
            cancelled_max=Max(cancelled_indicator),
            cancelled_distinct=Count(cancelled_indicator, distinct=True),
            progress_sum=Coalesce(
                Sum(progress_expression),
                Value(0.0),
                output_field=FloatField(),
            ),
            progress_min=Min(progress_expression),
            progress_max=Max(progress_expression),
            progress_distinct=Count(progress_expression, distinct=True),
            duration_sum=Coalesce(
                Sum(completed_duration),
                Value(timedelta(0)),
                output_field=DurationField(),
            ),
            duration_min=Min(completed_duration),
            duration_max=Max(completed_duration),
            duration_distinct=Count(completed_duration, distinct=True),
        )
        .order_by(*value_fields)
    )
    rows = list(grouped[: LIFECYCLE_PIVOT_FACT_LIMIT + 1])
    truncated = len(rows) > LIFECYCLE_PIVOT_FACT_LIMIT
    status_labels = dict(LifecycleStatus.choices)
    facts = []
    for row in rows[:LIFECYCLE_PIVOT_FACT_LIMIT]:
        dimensions = {}
        if "flow" in row_dimensions:
            dimensions["flow"] = {"key": flow, "label": flow.title()}
        if "department" in row_dimensions:
            department_id = row["employee__department_record_id"]
            company_id = row["employee__company_id"]
            department_label = row["analysis_department"]
            dimensions["department"] = {
                "key": f"{company_id}:{department_id or department_label}",
                "label": department_label,
            }
        if "employee" in row_dimensions:
            dimensions["employee"] = {
                "key": row["employee_id"],
                "label": (
                    f"{row['employee__name']} · {row['employee__employee_id']}"
                ),
            }
        if "company" in row_dimensions:
            dimensions["company"] = {
                "key": row["employee__company_id"],
                "label": row["employee__company__name"],
            }
        if "status" in row_dimensions:
            dimensions["status"] = {
                "key": row["status"],
                "label": status_labels.get(row["status"], row["status"].title()),
            }
        if "start_month" in row_dimensions:
            start_month = row["analysis_start_month"]
            dimensions["start_month"] = {
                "key": start_month.isoformat(),
                "label": start_month.strftime("%b %Y"),
            }
        facts.append(
            {
                "dimensions": dimensions,
                "period": row["analysis_period"],
                "measures": {
                    measure: {
                        "sum": (
                            _duration_days(row[f"{measure}_sum"])
                            if measure == "duration"
                            else row[f"{measure}_sum"]
                        ),
                        "count": row["records"],
                        "min": (
                            _duration_days(row[f"{measure}_min"])
                            if measure == "duration"
                            else row[f"{measure}_min"]
                        ),
                        "max": (
                            _duration_days(row[f"{measure}_max"])
                            if measure == "duration"
                            else row[f"{measure}_max"]
                        ),
                        "distinct": row[f"{measure}_distinct"],
                    }
                    for measure in (
                        "completed",
                        "in_progress",
                        "overdue",
                        "cancelled",
                        "progress",
                        "duration",
                    )
                },
            }
        )
    return facts, truncated


def _lifecycle_department_options(user):
    employees = _scoped(user, "employees", Employee).annotate(
        analysis_department=_lifecycle_department_expression(prefix="")
    )
    return list(
        employees.values(
            "company_id",
            "company__name",
            "department_record_id",
            "analysis_department",
        )
        .distinct()
        .order_by("company__name", "analysis_department", "department_record_id")[:200]
    )


def _lifecycle_analysis_values(queryset, flow, end_field, parent_field):
    today = timezone.localdate()
    return (
        queryset.order_by()
        .annotate(
            analysis_department=Case(
                When(
                    employee__department_record__isnull=False,
                    then=F("employee__department_record__name"),
                ),
                When(~Q(employee__department=""), then=F("employee__department")),
                default=Value("Unassigned"),
                output_field=CharField(),
            ),
            analysis_job_title=Case(
                When(
                    employee__job_position__isnull=False,
                    then=F("employee__job_position__name"),
                ),
                default=F("employee__position"),
                output_field=CharField(),
            ),
            analysis_progress=_lifecycle_progress_expression(flow),
            analysis_task_total=_lifecycle_task_count(parent_field),
            analysis_task_completed=_lifecycle_task_count(
                parent_field,
                Q(status=EmployeeLifecycleTask.Status.COMPLETED),
            ),
            analysis_task_overdue=_lifecycle_task_count(
                parent_field,
                Q(deadline__lt=today) & ~Q(status=EmployeeLifecycleTask.Status.COMPLETED),
            ),
        )
        .values(
            flow=Value(flow, output_field=CharField()),
            source_id=F("pk"),
            employee_pk=F("employee_id"),
            employee_code=F("employee__employee_id"),
            employee_name=F("employee__name"),
            company_name=F("employee__company__name"),
            company_code=F("employee__company__code"),
            job_title=F("analysis_job_title"),
            department_record_id=F("employee__department_record_id"),
            department_name=F("analysis_department"),
            status_value=F("status"),
            start_date_value=F("start_date"),
            end_date_value=F(end_field),
            progress_value=F("analysis_progress"),
            task_total=F("analysis_task_total"),
            task_completed=F("analysis_task_completed"),
            task_overdue=F("analysis_task_overdue"),
        )
    )


def _onboarding_offboarding_analysis(user, params=None):
    """Build the HMX Flow → Department → Employee lifecycle pivot."""
    params = params or {}
    flow_filter = str(params.get("flow", "")).strip()
    if flow_filter not in {"onboarding", "offboarding"}:
        flow_filter = ""
    period_filter = str(params.get("period", "month")).strip()
    if period_filter not in {"month", "quarter", "year"}:
        period_filter = "month"
    pivot_selection = resolve_pivot_selection(LIFECYCLE_ANALYSIS_PIVOT, params)
    period_filter = pivot_selection["column"]

    onboarding, filters = _filter_lifecycle_analysis(
        _scoped(user, "employee-onboarding", EmployeeOnboarding), params, "onboarding"
    )
    offboarding, offboarding_filters = _filter_lifecycle_analysis(
        _scoped(user, "employee-offboarding", EmployeeOffboarding), params, "offboarding"
    )
    if flow_filter == "onboarding":
        offboarding = offboarding.none()
    elif flow_filter == "offboarding":
        onboarding = onboarding.none()

    onboarding_totals = _lifecycle_flow_totals(onboarding, "onboarding", "end_date")
    offboarding_totals = _lifecycle_flow_totals(
        offboarding, "offboarding", "last_working_date"
    )
    flow_rows = []
    for flow, totals in (
        ("onboarding", onboarding_totals),
        ("offboarding", offboarding_totals),
    ):
        flow_rows.append(
            {
                **totals,
                "flow": flow,
                "flow_label": flow.title(),
                "duration_days": _duration_days(totals["duration"]),
            }
        )

    onboarding_facts, onboarding_truncated = _lifecycle_pivot_facts(
        onboarding,
        "onboarding",
        "end_date",
        period_filter,
        pivot_selection["rows"],
    )
    offboarding_facts, offboarding_truncated = _lifecycle_pivot_facts(
        offboarding,
        "offboarding",
        "last_working_date",
        period_filter,
        pivot_selection["rows"],
    )
    pivot = build_pivot_context(
        LIFECYCLE_ANALYSIS_PIVOT,
        [*onboarding_facts, *offboarding_facts],
        pivot_selection,
        truncated=onboarding_truncated or offboarding_truncated,
    )
    department_options = [
        {
            "id": row["department_record_id"],
            "name": row["analysis_department"],
            "company": row["company__name"],
        }
        for row in _lifecycle_department_options(user)
        if row["department_record_id"]
    ]

    combined_rows = _lifecycle_analysis_values(
        onboarding, "onboarding", "end_date", "onboarding"
    ).union(
        _lifecycle_analysis_values(
            offboarding, "offboarding", "last_working_date", "offboarding"
        ),
        all=True,
    ).order_by("-start_date_value", "flow", "source_id")
    paginator = Paginator(combined_rows, 50)
    page = paginator.get_page(params.get("page"))
    page.object_list = list(page.object_list)
    status_labels = dict(LifecycleStatus.choices)
    for row in page.object_list:
        row["flow_label"] = row["flow"].title()
        row["status_label"] = status_labels.get(row["status_value"], row["status_value"].title())
        row["reference"] = (
            f"{'ONB' if row['flow'] == 'onboarding' else 'OFF'}/"
            f"{row['company_code']}/{row['start_date_value'].year}/{row['source_id']:05d}"
        )
        row["duration_days"] = (
            max((row["end_date_value"] - row["start_date_value"]).days, 0)
            if row["status_value"] == LifecycleStatus.COMPLETED and row["end_date_value"]
            else 0
        )

    totals = {
        key: onboarding_totals[key] + offboarding_totals[key]
        for key in ("records", "completed", "in_progress", "overdue", "cancelled", "progress")
    }
    total_duration = onboarding_totals["duration"] + offboarding_totals["duration"]
    filters["filter_error"] = filters["filter_error"] or offboarding_filters["filter_error"]
    if hasattr(params, "copy") and hasattr(params, "urlencode"):
        pagination_params = params.copy()
        pagination_params.pop("page", None)
        query_string = pagination_params.urlencode()
    else:
        query_string = urlencode(
            [
                (key, item)
                for key, value in params.items()
                if key != "page"
                for item in (value if isinstance(value, (list, tuple)) else [value])
            ]
        )
    return {
        "template_name": "core/pivot_report.html",
        "view_type": "onboarding_offboarding_analysis",
        "metrics": [
            _metric("Completed", totals["completed"], "HMX completed measure", "green"),
            _metric("In Progress", totals["in_progress"], "Submitted and On Going", "violet"),
            _metric("Overdue", totals["overdue"], "Overdue lifecycle processes", "amber"),
            _metric("Cancelled", totals["cancelled"], "Cancelled lifecycle processes", "blue"),
            _metric("Progress", totals["progress"], "Sum of row progress percentages", "violet"),
            _metric("Duration (days)", _duration_days(total_duration), "Completed duration measure", "green"),
        ],
        "flow_rows": flow_rows,
        "department_options": department_options,
        "pivot": pivot,
        "page": page,
        "record_count": totals["records"],
        "flow_filter": flow_filter,
        "period_filter": period_filter,
        "period_label": period_filter.title(),
        "query_string": query_string,
        **filters,
    }


def _hr_dashboard(user, params=None):
    start, end, error = parse_dashboard_period(params)
    employees = _scoped(user, "employees", Employee)
    active_employees = employees.filter(status=Employee.Status.ACTIVE)
    attendance = _scoped(user, "attendance", Attendance).filter(attendance_date__range=(start, end))
    leave = _scoped(user, "leave-requests", LeaveRequest).filter(start_date__lte=end, end_date__gte=start)
    payslips = _scoped(user, "payslips", Payslip).filter(period_end__range=(start, end))
    active_count = active_employees.count()
    payroll = payslips.exclude(status=Payslip.Status.CANCELLED).aggregate(total=Sum("net_salary"))["total"] or Decimal("0")
    main_branch = Subquery(
        Branch.objects.filter(company_id=OuterRef("company_id"), is_main=True)
        .order_by("pk").values("pk")[:1],
        output_field=BigIntegerField(),
    )
    branch_rows = list(
        active_employees.annotate(
            dashboard_branch_id=Coalesce("branch_id", main_branch, output_field=BigIntegerField())
        )
        .values("dashboard_branch_id")
        .annotate(dashboard_value=Count("pk"), dashboard_count=Count("pk"))
        .order_by("-dashboard_value", "dashboard_branch_id")[:8]
    )
    branches = branch_nodes(
        branch_rows, get_current_context(), total_value=active_count,
        value_formatter=quantity, count_suffix="employees",
    )
    department_rows = list(
        active_employees.values("department").annotate(total=Count("pk")).order_by("-total", "department")[:6]
    )
    department_total = sum(row["total"] for row in department_rows)
    departments = [
        {
            "label": row["department"] or "Unassigned",
            "total": row["total"],
            "share": row["total"] / department_total * 100 if department_total else 0,
        }
        for row in department_rows
    ]
    recent = []
    for employee in employees.select_related("company", "branch").order_by("-updated_at")[:8]:
        recent.append({"cells": [
            {"value": employee.employee_id, "url": reverse("entity_edit", args=["employees", employee.pk])},
            {"value": employee.name},
            {"value": employee.department or "Unassigned"},
            {"value": employee.branch.name if employee.branch_id else "Main branch"},
            {"value": employee.join_date.strftime("%d %b %Y")},
            {"value": employee.get_status_display(), "status": employee.status},
        ]})
    return {
        "template_name": "apphub/branch_dashboard.html",
        "feature_slug": "dashboard",
        "app_label": "Human Resources",
        "route_name": "hr_feature",
        "title": "Human Resources Dashboard",
        "live_badge": "Live people operations",
        "intro": f"People visibility across {len(branches)} branches",
        "country": "Indonesia",
        "date_from": start,
        "date_to": end,
        "period_label": period_label(start, end),
        "filter_error": error,
        "branches": branches,
        "branch_links": branch_links(branches),
        "branch_count": len(branches),
        "network_title": "active headcount by branch",
        "scope_pill": "Employee to attendance and payroll visibility",
        "network_total_label": f"{active_count} active employees",
        "network_empty": "No active employee branch data.",
        "primary_entity": "employees",
        "primary_label": "Employees",
        "secondary_entity": "attendance",
        "secondary_label": "Attendance",
        "metrics": [
            _metric("Active Employees", active_count, "Employees in your access scope", "violet"),
            _metric("Present Entries", attendance.filter(status=Attendance.Status.PRESENT).count(), "Attendance records in selected period", "blue"),
            _metric("Leave Pending", leave.filter(status=LeaveRequest.Status.SUBMITTED).count(), "Waiting for approval", "amber"),
            _metric("Payroll Value", money(payroll), "Non-cancelled payslips", "green"),
        ],
        "flow_title": "Employee → Attendance & Leave → Payroll",
        "pipeline": [
            {"label": "Active People", "value": active_count, "detail": "Current workforce", "tone": "blue"},
            {"label": "Attendance", "value": attendance.count(), "detail": "Entries in selected period", "tone": "violet"},
            {"label": "Approved Leave", "value": leave.filter(status=LeaveRequest.Status.APPROVED).count(), "detail": "Approved overlapping leave", "tone": "amber"},
            {"label": "Paid Payslips", "value": payslips.filter(status=Payslip.Status.PAID).count(), "detail": "Payroll completed", "tone": "green"},
        ],
        "breakdown_title": "Employees by department",
        "breakdown": departments,
        "secondary_title": "Payslip status",
        "secondary_rows": status_rows(payslips, Payslip.Status.choices),
        "recent_title": "Recently Updated Employees",
        "table_headers": ["Employee ID", "Name", "Department", "Branch", "Join Date", "Status"],
        "recent_rows": recent,
        "tour_steps": [
            {"target": "overview", "title": "People operations dari satu layar", "copy": "Dashboard menyatukan headcount, attendance, leave, dan payroll sesuai scope akses Anda."},
            {"target": "network", "title": "Headcount aktif per cabang", "copy": "Peta dan ranking memperlihatkan distribusi karyawan aktif di jaringan cabang Indonesia."},
            {"target": "metrics", "title": "KPI HR yang langsung berguna", "copy": "Active Employees, Present Entries, Leave Pending, dan Payroll Value dihitung dari data HR nyata."},
            {"target": "flow", "title": "Alur employee sampai payroll", "copy": "Pipeline memperlihatkan tenaga kerja aktif, attendance, approved leave, dan payslip paid."},
            {"target": "breakdown", "title": "Komposisi organisasi", "copy": "Distribusi department dan status payslip membantu HR menemukan area yang memerlukan perhatian."},
            {"target": "records", "title": "Profil terbaru siap dibuka", "copy": "Klik Employee ID untuk langsung membuka data karyawan yang baru diperbarui."},
        ],
    }


def build_hr_analytics(feature_slug, user, params=None):
    """Return analytics data using a fixed number of aggregate queries."""
    if feature_slug not in ANALYTIC_FEATURES:
        return None

    if feature_slug == "dashboard":
        return _hr_dashboard(user, params)

    if feature_slug == "employee-analysis":
        return _employee_analysis(user, params)

    if feature_slug == "onboarding-offboarding-analysis":
        return _onboarding_offboarding_analysis(user, params)

    if feature_slug in {"onboarding-dashboard", "offboarding-dashboard"}:
        return _lifecycle_dashboard(feature_slug, user, params)

    if feature_slug in {"my-dashboard", "director-dashboard", "hr-operational", "organization-chart"}:
        return _people_dashboard(user)

    definitions = {
        "leave-dashboard": ("leave-requests", LeaveRequest, "Leave requests by status", "days"),
        "leave-reporting": ("leave-requests", LeaveRequest, "Leave requests by status", "days"),
        "leave-analysis": ("leave-requests", LeaveRequest, "Leave requests by status", "days"),
        "overtime-analysis": ("overtime", OvertimeRequest, "Overtime requests by status", "hours"),
        "loan-analysis": ("loans", Loan, "Employee loans by status", "balance"),
        "career-transition-analysis": ("career-transition-requests", CareerTransitionRequest, "Transitions by status", None),
        "travel-reporting": ("travel-requests", TravelRequest, "Travel requests by status", "estimated_amount"),
        "expense-analysis": ("expenses", ExpenseClaim, "Expense claims by status", "amount"),
        "payroll-analysis": ("payslips", Payslip, "Payslips by status", "net_salary"),
    }

    if feature_slug == "attendance-analysis":
        queryset = _scoped(user, "attendance", Attendance).filter(
            attendance_date__gte=timezone.localdate() - timedelta(days=30)
        )
        return {
            "metrics": [
                _metric("Attendance Entries", queryset.count(), "Last 30 days", "blue"),
                _metric("Present", queryset.filter(status=Attendance.Status.PRESENT).count(), "Last 30 days", "violet"),
                _metric("Absent", queryset.filter(status=Attendance.Status.ABSENT).count(), "Last 30 days", "amber"),
                _metric("Leave / Sick", queryset.filter(status__in=[Attendance.Status.LEAVE, Attendance.Status.SICK]).count(), "Last 30 days", "amber"),
            ],
            "breakdown_title": "Attendance by status",
            "breakdown": _status_rows(queryset),
            "recent_title": "Latest attendance",
            "recent": list(queryset.select_related("employee").order_by("-attendance_date", "employee__name")[:8]),
        }

    entity, model, breakdown_title, amount_field = definitions[feature_slug]
    queryset = _scoped(user, entity, model)
    if model is LeaveRequest:
        queryset = queryset.defer("attachment_content")
    aggregate = queryset.aggregate(total=Count("id"), amount=Sum(amount_field) if amount_field else Count("id"))
    return {
        "metrics": [
            _metric("Total Records", aggregate["total"], "Within your permitted scope", "blue"),
            _metric("Draft", queryset.filter(status="draft").count(), "Still being prepared", "violet"),
            _metric("Pending", queryset.filter(status__in=["submitted", "processing", "running"]).count(), "Needs action or processing", "amber"),
            _metric("Total Value", aggregate["amount"], amount_field.replace("_", " ").title() if amount_field else "Tracked records", "blue"),
        ],
        "breakdown_title": breakdown_title,
        "breakdown": _status_rows(queryset),
        "recent_title": "Recently updated records",
        "recent": list(queryset.order_by("-updated_at")[:8]),
    }
