"""Bounded, row-scoped analytics for the Human Resources workspace."""

from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.db import connection
from django.db.models import (
    Avg,
    BigIntegerField,
    Case,
    CharField,
    Count,
    DecimalField,
    DurationField,
    Exists,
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
    Window,
    RowRange,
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
from django.utils.dateparse import parse_date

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
    Department,
    EmployeeLifecycleTask,
    EmployeeOffboarding,
    EmployeeOnboarding,
    EmploymentContract,
    LeaveRequest,
    LeaveBucket,
    LeaveMovement,
    LeaveType,
    OvertimeRequest,
    Payslip,
    PayslipLine,
    RecruitmentApplication,
    TravelRequest,
    LifecycleStatus,
    AttendanceStatusLine,
)
from .pivots import ATTENDANCE_ANALYSIS_PIVOT, LIFECYCLE_ANALYSIS_PIVOT, PAYROLL_ANALYSIS_PIVOT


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
    "leave-balance",
    "leave-count",
    "leave-movement",
    "my-leave-balance",
    "payroll-analysis",
    "recruitment-analytics",
    "hr-intelligence",
}

ANALYTIC_BUILDERS = {}
ANALYTIC_ACTIONS = {}


def register_hr_analytics_builder(feature_slug, builder):
    """Register an add-on-owned HR analytics feature without core branching."""
    if not isinstance(feature_slug, str) or not feature_slug.strip():
        raise ValueError("HR analytics feature slug must be a non-empty string.")
    if not callable(builder):
        raise TypeError("HR analytics builder must be callable.")
    existing = ANALYTIC_BUILDERS.get(feature_slug)
    if existing is not None and existing is not builder:
        raise ValueError(f"HR analytics feature '{feature_slug}' is already registered.")
    ANALYTIC_FEATURES.add(feature_slug)
    ANALYTIC_BUILDERS[feature_slug] = builder


def register_hr_analytics_action(feature_slug, handler):
    """Register an add-on-owned POST action for an HR analytics feature."""
    if not isinstance(feature_slug, str) or not feature_slug.strip():
        raise ValueError("HR analytics action feature slug must be a non-empty string.")
    if not callable(handler):
        raise TypeError("HR analytics action handler must be callable.")
    existing = ANALYTIC_ACTIONS.get(feature_slug)
    if existing is not None and existing is not handler:
        raise ValueError(f"HR analytics action '{feature_slug}' is already registered.")
    ANALYTIC_ACTIONS[feature_slug] = handler


def dispatch_hr_analytics_action(feature_slug, request):
    """Dispatch a registered feature action without coupling HR to an add-on."""
    handler = ANALYTIC_ACTIONS.get(feature_slug)
    return handler(request) if handler is not None else None


def _scoped(user, entity, model):
    return scope_organization_queryset(scope_hr_queryset(user, entity, model.objects.all()))


def _status_rows(queryset):
    rows = queryset.values("status").annotate(total=Count("id")).order_by("status")
    return [{"label": row["status"] or "Unassigned", "total": row["total"]} for row in rows]


def _metric(label, value, detail, tone="blue"):
    return {"label": label, "value": value or 0, "detail": detail, "tone": tone}


def _recruitment_period(params):
    params = params or {}
    period = str(params.get("period", "month")).strip().lower()
    today = timezone.localdate()
    if period == "week":
        start = today - timedelta(days=today.weekday())
        label = "This week"
    elif period == "quarter":
        start = today.replace(month=((today.month - 1) // 3) * 3 + 1, day=1)
        label = "This quarter"
    else:
        period = "month"
        start = today.replace(day=1)
        label = "This month"
    return period, start, today, label


def _recruitment_analytics(user, params=None):
    """Build company-scoped recruitment KPIs with bounded aggregate queries."""
    period, period_start, period_end, period_label_value = _recruitment_period(params)
    applications = _scoped(user, "recruitment-applications", RecruitmentApplication)
    departments = _scoped(user, "departments", Department)
    department_options = list(departments.values("pk", "name").order_by("name", "pk")[:100])
    department_value = str((params or {}).get("department", "")).strip()
    department_filter = None
    filter_error = ""
    if department_value:
        if not department_value.isdigit() or not departments.filter(pk=int(department_value)).exists():
            filter_error = "Choose a department in your access scope."
            applications = applications.none()
        else:
            department_filter = int(department_value)
            applications = applications.filter(job_position__department_id=department_filter)

    cohort = applications.filter(applied_date__range=(period_start, period_end))
    status_counts = {row["status"]: row["total"] for row in cohort.values("status").annotate(total=Count("pk"))}
    status_labels = dict(RecruitmentApplication.Status.choices)
    funnel = [
        {"key": status, "label": status_labels[status], "count": status_counts.get(status, 0)}
        for status in status_labels
    ]
    active_statuses = {
        RecruitmentApplication.Status.APPLIED,
        RecruitmentApplication.Status.SCREENING,
        RecruitmentApplication.Status.INTERVIEW,
        RecruitmentApplication.Status.OFFER,
    }
    active_candidates = applications.filter(status__in=active_statuses).count()
    hired_count = status_counts.get(RecruitmentApplication.Status.HIRED, 0)
    cohort_count = sum(status_counts.values())
    hire_rate = round(hired_count / cohort_count * 100, 2) if cohort_count else 0
    average_score = cohort.aggregate(value=Avg("score"))["value"]
    source_rows = list(
        cohort.values("source").annotate(total=Count("pk")).order_by("-total", "source")[:12]
    )
    recruiter_rows = list(
        cohort.values("recruiter__username").annotate(total=Count("pk")).order_by("-total", "recruiter__username")[:12]
    )
    return {
        "template_name": "hr/recruitment_analytics.html",
        "view_type": "recruitment_analytics",
        "period": period,
        "period_label": period_label_value,
        "period_start": period_start,
        "period_end": period_end,
        "period_options": (("week", "This week"), ("month", "This month"), ("quarter", "This quarter")),
        "department_filter": department_filter,
        "departments": department_options,
        "filter_error": filter_error,
        "metrics": [
            _metric("Applications", cohort_count, "Applications received in the selected period", "blue"),
            _metric("Active Candidates", active_candidates, "Candidates still moving through the pipeline", "violet"),
            _metric("Hired", hired_count, "Applications currently marked as hired", "green"),
            _metric("Hire Rate", f"{hire_rate:.2f}%", "Hired divided by applications in the selected period", "amber"),
        ],
        "average_score": round(float(average_score), 2) if average_score is not None else None,
        "time_to_hire_available": False,
        "historical_kpis": {
            "application_count": cohort_count,
            "hired_count": hired_count,
            "time_to_hire_days": None,
            "hire_rate": hire_rate,
        },
        "funnel": funnel,
        "source_rows": [{"label": row["source"] or "Other", "total": row["total"]} for row in source_rows],
        "recruiter_rows": [
            {"label": row["recruiter__username"] or "Unassigned", "total": row["total"]}
            for row in recruiter_rows
        ],
        "record_count": cohort_count,
    }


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


def _period_expression(field, period):
    return {
        "quarter": TruncQuarter(field),
        "year": TruncYear(field),
    }.get(period, TruncMonth(field))


def _lifecycle_period_expression(period):
    return _period_expression("start_date", period)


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


def _attendance_analysis(user, params=None):
    """Build the HMX Employee × Working Month attendance pivot."""
    params = params or {}
    queryset = _scoped(user, "attendance", Attendance).select_related("employee")
    filter_error = ""
    date_from_value = str(params.get("date_from", "")).strip()
    date_to_value = str(params.get("date_to", "")).strip()
    date_from = parse_date(date_from_value) if date_from_value else None
    date_to = parse_date(date_to_value) if date_to_value else None
    if (date_from_value and date_from is None) or (date_to_value and date_to is None):
        filter_error = "Enter valid start and end dates."
        queryset = queryset.none()
    elif date_from and date_to and date_from > date_to:
        filter_error = "The start date must be on or before the end date."
        queryset = queryset.none()
    else:
        if date_from:
            queryset = queryset.filter(attendance_date__gte=date_from)
        if date_to:
            queryset = queryset.filter(attendance_date__lte=date_to)

    status_value = str(params.get("status", "")).strip()
    allowed_statuses = {value for value, _label in Attendance.Status.choices}
    if status_value and status_value not in allowed_statuses:
        filter_error = filter_error or "Choose a valid attendance status."
        queryset = queryset.none()
    elif status_value:
        queryset = queryset.filter(status=status_value)

    employee_scope = _scoped(user, "employees", Employee)
    employee_value = str(params.get("employee", "")).strip()
    if employee_value:
        employee_filter = Q(employee_id__iexact=employee_value) | Q(name__icontains=employee_value)
        if len(employee_value) > 100 or not employee_scope.filter(employee_filter).exists():
            filter_error = filter_error or "Choose an employee in your access scope."
            queryset = queryset.none()
        else:
            queryset = queryset.filter(employee__in=employee_scope.filter(employee_filter))

    company_options = list(
        employee_scope.values("company_id", "company__code", "company__name")
        .distinct()
        .order_by("company__name", "company__code")[:100]
    )
    company_value = str(params.get("company", "")).strip()
    if company_value:
        if not company_value.isdigit() or not employee_scope.filter(
            company_id=company_value
        ).exists():
            filter_error = filter_error or "Choose a company in your access scope."
            queryset = queryset.none()
        else:
            queryset = queryset.filter(employee__company_id=company_value)

    selection = resolve_pivot_selection(ATTENDANCE_ANALYSIS_PIVOT, params)
    work_status_lines = AttendanceStatusLine.objects.filter(
        attendance_id=OuterRef("pk"),
        status_definition__analysis_category="work",
    )
    late_status_lines = AttendanceStatusLine.objects.filter(
        attendance_id=OuterRef("pk"),
    ).filter(Q(status_definition__code__iexact="LAT") | Q(status_definition__name__iexact="Late"))
    raw_work_duration = ExpressionWrapper(
        F("check_out_at") - F("check_in_at"),
        output_field=DurationField(),
    )
    time_work_duration = ExpressionWrapper(
        F("check_out") - F("check_in"),
        output_field=DurationField(),
    )
    calculated_minutes = F("calculation__worked_minutes") + F("calculation__break_minutes")
    if connection.vendor == "sqlite":
        # SQLite stores Django DurationField values as integer microseconds and
        # cannot multiply a numeric expression by a timedelta literal.
        calculated_work_duration = ExpressionWrapper(
            calculated_minutes * Value(60 * 1000000),
            output_field=DurationField(),
        )
    else:
        calculated_work_duration = ExpressionWrapper(
            calculated_minutes * Value(timedelta(minutes=1)),
            output_field=DurationField(),
        )
    worked_duration = Case(
        When(
            check_in_at__isnull=False,
            check_out_at__isnull=False,
            then=raw_work_duration,
        ),
        When(calculation__isnull=False, then=calculated_work_duration),
        When(
            check_in__isnull=False,
            check_out__isnull=False,
            then=time_work_duration,
        ),
        default=Value(timedelta(0)),
        output_field=DurationField(),
    )
    grouped = (
        queryset.annotate(
            analysis_period=_period_expression("attendance_date", selection["column"]),
            has_work_status=Exists(work_status_lines),
            has_late_status=Exists(late_status_lines),
        )
        .values("analysis_period", "employee_id", "employee__employee_id", "employee__name")
        .annotate(
            records=Count("pk"),
            present_sum=Sum(
                Case(
                    When(Q(status=Attendance.Status.PRESENT) | Q(has_work_status=True), then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            present_min=Min(
                Case(
                    When(Q(status=Attendance.Status.PRESENT) | Q(has_work_status=True), then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            present_max=Max(
                Case(
                    When(Q(status=Attendance.Status.PRESENT) | Q(has_work_status=True), then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            present_distinct=Count(
                Case(
                    When(Q(status=Attendance.Status.PRESENT) | Q(has_work_status=True), then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                ),
                distinct=True,
            ),
            absence_sum=Sum(
                Case(
                    When(status=Attendance.Status.ABSENT, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            absence_min=Min(
                Case(
                    When(status=Attendance.Status.ABSENT, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            absence_max=Max(
                Case(
                    When(status=Attendance.Status.ABSENT, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            absence_distinct=Count(
                Case(
                    When(status=Attendance.Status.ABSENT, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                ),
                distinct=True,
            ),
            late_sum=Sum(
                Case(
                    When(has_late_status=True, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            late_min=Min(
                Case(
                    When(has_late_status=True, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            late_max=Max(
                Case(
                    When(has_late_status=True, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                )
            ),
            late_distinct=Count(
                Case(
                    When(has_late_status=True, then=Value(1)),
                    default=Value(0),
                    output_field=IntegerField(),
                ),
                distinct=True,
            ),
            worked_hours_sum=Sum(worked_duration),
            worked_hours_min=Min(worked_duration),
            worked_hours_max=Max(worked_duration),
            worked_hours_distinct=Count(worked_duration, distinct=True),
        )
        .order_by("analysis_period", "employee__name", "employee__employee_id")
    )
    rows = list(grouped[: LIFECYCLE_PIVOT_FACT_LIMIT + 1])
    truncated = len(rows) > LIFECYCLE_PIVOT_FACT_LIMIT
    facts = []
    for row in rows[:LIFECYCLE_PIVOT_FACT_LIMIT]:
        measures = {}
        for measure in ("present", "absence", "late", "worked_hours"):
            value_sum = row[f"{measure}_sum"]
            value_min = row[f"{measure}_min"]
            value_max = row[f"{measure}_max"]
            if measure == "worked_hours":
                value_sum = value_sum.total_seconds() / 3600 if value_sum else 0.0
                value_min = value_min.total_seconds() / 3600 if value_min else 0.0
                value_max = value_max.total_seconds() / 3600 if value_max else 0.0
            measures[measure] = {
                "sum": value_sum or 0,
                "count": row["records"],
                "min": value_min or 0,
                "max": value_max or 0,
                "distinct": row[f"{measure}_distinct"],
            }
        facts.append(
            {
                "dimensions": {
                    "employee": {
                        "key": row["employee_id"],
                        "label": f"{row['employee__name']} · {row['employee__employee_id']}",
                    }
                },
                "period": row["analysis_period"],
                "measures": measures,
            }
        )

    pivot = build_pivot_context(
        ATTENDANCE_ANALYSIS_PIVOT, facts, selection, truncated=truncated
    )
    return {
        "template_name": "core/pivot_report.html",
        "view_type": "attendance_analysis",
        "pivot": pivot,
        "record_count": queryset.count(),
        "record_label": "scoped attendance records",
        "period_label": selection["column"].title(),
        "filter_error": filter_error,
        "date_from": date_from,
        "date_to": date_to,
        "status_value": status_value,
        "employee_value": employee_value,
        "company_value": company_value,
        "company_options": company_options,
        "status_choices": Attendance.Status.choices,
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

    builder = ANALYTIC_BUILDERS.get(feature_slug)
    if builder is not None:
        return builder(user, params)

    if feature_slug == "dashboard":
        return _hr_dashboard(user, params)

    if feature_slug == "employee-analysis":
        return _employee_analysis(user, params)

    if feature_slug == "onboarding-offboarding-analysis":
        return _onboarding_offboarding_analysis(user, params)

    if feature_slug == "attendance-analysis":
        return _attendance_analysis(user, params)

    if feature_slug == "payroll-analysis":
        return _payroll_analysis(user, params)

    if feature_slug == "recruitment-analytics":
        return _recruitment_analytics(user, params)

    if feature_slug in {"onboarding-dashboard", "offboarding-dashboard"}:
        return _lifecycle_dashboard(feature_slug, user, params)

    if feature_slug in {"my-dashboard", "director-dashboard", "hr-operational", "organization-chart"}:
        return _people_dashboard(user)

    if feature_slug in {"leave-balance", "leave-count", "leave-movement", "my-leave-balance"}:
        return _leave_report(feature_slug, user, params)

    if feature_slug == "leave-analysis":
        return _leave_analysis(user, params)

    definitions = {
        "leave-dashboard": ("leave-requests", LeaveRequest, "Leave requests by status", "days"),
        "leave-reporting": ("leave-requests", LeaveRequest, "Leave requests by status", "days"),
        "leave-analysis": ("leave-requests", LeaveRequest, "Leave requests by status", "days"),
        "overtime-analysis": ("overtime", OvertimeRequest, "Overtime requests by status", "hours"),
        "loan-analysis": ("loans", Loan, "Employee loans by status", "balance"),
        "career-transition-analysis": ("career-transition-requests", CareerTransitionRequest, "Transitions by status", None),
        "travel-reporting": ("travel-requests", TravelRequest, "Travel requests by status", "estimated_amount"),
        "expense-analysis": ("expenses", ExpenseClaim, "Expense claims by status", "amount"),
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


def _payroll_analysis(user, params=None):
    params = params or {}
    selection = resolve_pivot_selection(PAYROLL_ANALYSIS_PIVOT, params)
    period_expression = {
        "month": TruncMonth("payslip__period_start"),
        "quarter": TruncQuarter("payslip__period_start"),
        "year": TruncYear("payslip__period_start"),
    }[selection["column"]]
    queryset = _scoped(user, "payslip-lines", PayslipLine).exclude(
        payslip__status__in=[Payslip.Status.DRAFT, Payslip.Status.CANCELLED, Payslip.Status.REJECTED]
    )
    date_from = parse_date((params.get("date_from") or "").strip())
    date_to = parse_date((params.get("date_to") or "").strip())
    if date_from:
        queryset = queryset.filter(payslip__period_end__gte=date_from)
    if date_to:
        queryset = queryset.filter(payslip__period_start__lte=date_to)
    employee_value = (params.get("employee") or "").strip()
    if employee_value:
        queryset = queryset.filter(
            Q(employee__name__icontains=employee_value)
            | Q(employee__employee_id__icontains=employee_value)
        )
    component_value = (params.get("component") or "").strip()
    if component_value:
        queryset = queryset.filter(
            Q(component_code__icontains=component_value) | Q(name__icontains=component_value)
        )
    grouped = list(
        queryset.annotate(analysis_period=period_expression)
        .order_by()
        .values(
            "analysis_period", "currency", "employee_id", "employee__name", "employee__employee_id",
            "salary_component_id", "component_code", "name", "line_group", "component_category",
            "payslip_id", "payslip__number",
        )
        .annotate(
            component_count=Count("pk"),
            amount_sum=Sum("amount"), amount_min=Min("amount"), amount_max=Max("amount"),
            quantity_sum=Sum("quantity"), quantity_min=Min("quantity"), quantity_max=Max("quantity"),
        )[:5001]
    )
    truncated = len(grouped) > 5000
    facts = []
    for row in grouped[:5000]:
        component_label = row["component_code"]
        if row["name"]:
            component_label = f"{component_label} · {row['name']}"
        facts.append({
            "dimensions": {
                "currency": {"key": row["currency"], "label": row["currency"]},
                "employee": {
                    "key": row["employee_id"],
                    "label": f"{row['employee__name']} · {row['employee__employee_id']}",
                },
                "salary_component": {
                    "key": row["salary_component_id"] or row["component_code"],
                    "label": component_label,
                },
                "payroll_group": {"key": row["line_group"], "label": row["line_group"].replace("_", " ").title()},
                "component_category": {"key": row["component_category"] or "unassigned", "label": (row["component_category"] or "Unassigned").replace("_", " ").title()},
                "payslip": {"key": row["payslip_id"], "label": row["payslip__number"]},
            },
            "period": row["analysis_period"],
            "measures": {
                "component_count": {"sum": row["component_count"], "count": row["component_count"], "min": 1, "max": 1, "distinct": row["component_count"]},
                "amount": {"sum": row["amount_sum"] or 0, "count": row["component_count"], "min": row["amount_min"], "max": row["amount_max"], "distinct": row["component_count"]},
                "quantity": {"sum": row["quantity_sum"] or 0, "count": row["component_count"], "min": row["quantity_min"], "max": row["quantity_max"], "distinct": row["component_count"]},
            },
        })
    return {
        "template_name": "core/pivot_report.html",
        "view_type": "payroll_analysis",
        "pivot": build_pivot_context(PAYROLL_ANALYSIS_PIVOT, facts, selection, truncated=truncated),
        "record_count": queryset.count(),
        "record_label": "scoped payslip component rows",
        "period_label": selection["column"].title(),
        "date_from": date_from,
        "date_to": date_to,
        "employee_value": employee_value,
        "component_value": component_value,
    }


def _leave_report(feature_slug, user, params=None):
    """Build the dedicated, row-scoped Leave Balance, Count, and Movement reports."""
    params = params or {}
    if feature_slug in {"leave-balance", "my-leave-balance"}:
        buckets = _scoped(user, "leave-buckets", LeaveBucket).select_related("employee", "leave_type")
        if feature_slug == "my-leave-balance":
            buckets = buckets.filter(employee__user=user)
        employee_query = (params.get("employee") or "").strip()
        leave_type_id = (params.get("leave_type") or "").strip()
        if employee_query:
            buckets = buckets.filter(
                Q(employee__name__icontains=employee_query)
                | Q(employee__employee_id__icontains=employee_query)
            )
        if leave_type_id.isdigit():
            buckets = buckets.filter(leave_type_id=int(leave_type_id))
        today = timezone.localdate()
        buckets = buckets.filter(
            status__in=[LeaveBucket.Status.ACTIVE, LeaveBucket.Status.EXHAUSTED],
            start_valid_date__lte=today,
            expiry_date__gte=today,
        )
        remaining = F("original_days") - F("consumed_days") - F("forfeited_days")
        totals = buckets.aggregate(
            granted=Coalesce(Sum("original_days"), Value(Decimal("0"))),
            consumed=Coalesce(Sum("consumed_days"), Value(Decimal("0"))),
            remaining=Coalesce(Sum(remaining), Value(Decimal("0"))),
        )
        balance_rows = list(
            buckets.values(
                "employee__employee_id", "employee__name", "employee__department",
                "leave_type__name", "year",
            )
            .annotate(
                granted=Coalesce(Sum("original_days"), Value(Decimal("0"))),
                taken=Coalesce(Sum("consumed_days"), Value(Decimal("0"))),
                available=Coalesce(Sum(remaining), Value(Decimal("0"))),
            )
            .order_by("employee__name", "leave_type__name", "year")[:2000]
        )
        table_rows = [
            [
                row["employee__employee_id"], row["employee__name"], row["employee__department"] or "—",
                row["leave_type__name"], row["year"], row["granted"], row["taken"], row["available"],
            ]
            for row in balance_rows
        ]
        return {
            "view_type": "leave_report",
            "metrics": [
                _metric("Granted Days", totals["granted"], "All leave buckets in your permitted scope"),
                _metric("Consumed Days", totals["consumed"], "Days reserved from leave buckets", "amber"),
                _metric("Available Days", totals["remaining"], "After consumption and forfeiture", "green"),
            ],
            "breakdown_title": "Leave Balance",
            "table_headers": ["Employee ID", "Employee", "Department", "Leave Type", "Year", "Allocated", "Taken", "Remaining"],
            "table_rows": table_rows,
            "filter_employee": employee_query,
            "filter_leave_type": leave_type_id,
            "leave_types": list(
                _scoped(user, "leave-types", LeaveType).order_by("name").values_list("pk", "name")[:500]
            ),
        }

    if feature_slug == "leave-count":
        requests = _scoped(user, "leave-requests", LeaveRequest).filter(status=LeaveRequest.Status.APPROVED).defer("attachment_content")
        totals = requests.aggregate(requests=Count("id"), days=Coalesce(Sum("days"), Value(Decimal("0"))))
        breakdown = list(
            requests.values("employee__employee_id", "employee__name", "leave_type")
            .annotate(total=Coalesce(Sum("days"), Value(Decimal("0"))), count=Count("pk"))
            .order_by("employee__name", "leave_type")[:2000]
        )
        return {
            "view_type": "leave_report",
            "metrics": [
                _metric("Approved Requests", totals["requests"], "Approved leave requests in your permitted scope"),
                _metric("Approved Days", totals["days"], "Total approved leave days", "green"),
            ],
            "breakdown_title": "Leave Count",
            "table_headers": ["Employee ID", "Employee", "Leave Type", "Requests", "Days"],
            "table_rows": [
                [row["employee__employee_id"], row["employee__name"], row["leave_type"], row["count"], row["total"]]
                for row in breakdown
            ],
        }

    movements = _scoped(user, "leave-movements", LeaveMovement).select_related("employee", "leave_type")
    totals = movements.aggregate(rows=Count("id"), days=Coalesce(Sum("days"), Value(Decimal("0"))))
    breakdown = list(
        movements.values("movement_type")
        .annotate(total=Count("id"))
        .order_by("movement_type")
    )
    movement_labels = dict(LeaveMovement.MovementType.choices)
    movement_rows = list(
        movements.annotate(balance_after=Window(
            expression=Sum("days"),
            partition_by=[F("employee_id"), F("leave_type_id")],
            order_by=["movement_date", "pk"],
            frame=RowRange(start=None, end=0),
        ))
        .order_by("-movement_date", "-pk")[:2000]
    )
    return {
        "view_type": "leave_report",
        "metrics": [
            _metric("Leave Movements", totals["rows"], "Ledger entries in your permitted scope"),
            _metric("Net Movement Days", totals["days"], "Sum of signed leave ledger days", "green"),
        ],
        "breakdown_title": "Leave Movement",
        "table_headers": ["Date", "Employee", "Department", "Leave Type", "Movement", "Direction", "Days", "Balance After", "Reference", "Notes"],
        "table_rows": [
            [
                row.movement_date, row.employee.name, row.employee.department or "—", row.leave_type.name,
                movement_labels.get(row.movement_type, row.movement_type),
                "Credit" if row.days >= 0 else "Debit", abs(row.days), row.balance_after,
                row.reference, row.notes,
            ]
            for row in movement_rows
        ],
    }


def _leave_analysis(user, params=None):
    """Aggregate Leave Analysis by employee, type, and request month."""
    params = params or {}
    requests = _scoped(user, "leave-requests", LeaveRequest).defer("attachment_content")
    employee_query = (params.get("employee") or "").strip()
    if employee_query:
        requests = requests.filter(
            Q(employee__name__icontains=employee_query)
            | Q(employee__employee_id__icontains=employee_query)
        )
    leave_type_id = (params.get("leave_type") or "").strip()
    if leave_type_id.isdigit():
        requests = requests.filter(leave_type_record_id=int(leave_type_id))
    date_from = parse_date(params.get("date_from", "")) if params.get("date_from") else None
    date_to = parse_date(params.get("date_to", "")) if params.get("date_to") else None
    if date_from:
        requests = requests.filter(start_date__gte=date_from)
    if date_to:
        requests = requests.filter(start_date__lte=date_to)
    rows = list(
        requests.annotate(month=TruncMonth("start_date"))
        .values("employee__employee_id", "employee__name", "leave_type", "month")
        .annotate(request_count=Count("pk"), days=Coalesce(Sum("days"), Value(Decimal("0"))))
        .order_by("employee__name", "leave_type", "month")[:2000]
    )
    return {
        "view_type": "leave_report",
        "breakdown_title": "Leave Analysis",
        "metrics": [
            _metric("Leave Requests", sum(row["request_count"] for row in rows), "Grouped by employee, leave type, and month"),
            _metric("Leave Days", sum((row["days"] for row in rows), Decimal("0")), "Requested day total", "green"),
        ],
        "table_headers": ["Employee ID", "Employee", "Leave Type", "Month", "Requests", "Days"],
        "table_rows": [
            [row["employee__employee_id"], row["employee__name"], row["leave_type"], row["month"], row["request_count"], row["days"]]
            for row in rows
        ],
        "filter_employee": employee_query,
        "filter_leave_type": leave_type_id,
        "filter_date_from": date_from,
        "filter_date_to": date_to,
        "leave_types": list(
            _scoped(user, "leave-types", LeaveType).order_by("name").values_list("pk", "name")[:500]
        ),
    }
