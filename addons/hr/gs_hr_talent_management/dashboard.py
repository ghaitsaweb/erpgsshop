"""Read-only performance planning analytics owned by the talent add-on."""

from django.db.models import Avg, Case, CharField, Count, F, OuterRef, Q, Subquery, Value, When

from core.models import Employee
from modules.hr.models import JobPosition
from modules.hr.access import FULL_HR_GROUPS, scope_hr_queryset
from modules.organization.context import scope_queryset as scope_organization_queryset

from .models import (
    CompetencyTemplate,
    IndividualDevelopmentPlan,
    IndividualDevelopmentPlanAction,
    PerformanceCycle,
    PerformanceCycleParticipant,
    PerformanceGoal,
    PerformanceGoalCheckIn,
    PerformanceReview,
    SuccessionPlan,
    TalentPool,
    TalentPoolMember,
    SuccessionCandidate,
    TalentCompetencyJobTemplateAssignment,
    TalentKPIJobTemplateAssignment,
    TalentKPITemplate,
)
from .job_position_workspace import workspace_version_token


FEATURE_SLUG = "talent-performance-dashboard"
GROWTH_FEATURE_SLUG = "talent-growth-dashboard"
MANAGER_FEATURE_SLUG = "talent-manager-workspace"
JOB_POSITION_WORKSPACE_FEATURE_SLUG = "talent-job-position-workspace"


def _scoped(user, entity, model):
    return scope_organization_queryset(scope_hr_queryset(user, entity, model.objects.all()))


def _metric(label, value, detail, tone="blue"):
    return {"label": label, "value": value or 0, "detail": detail, "tone": tone}


def _selected_cycle(cycles, params):
    options = list(cycles.order_by("-planned_start_date", "-pk")[:100])
    requested = str((params or {}).get("cycle", "")).strip()
    filter_error = ""
    cycle = None
    if requested:
        if requested.isdecimal():
            cycle = next((row for row in options if row.pk == int(requested)), None)
        if cycle is None:
            filter_error = "Choose a performance cycle in your access scope."
    if cycle is None and options:
        cycle = options[0]
    return cycle, options, filter_error


def build_talent_performance_dashboard(user, params=None):
    """Build bounded cycle KPIs and goal health using scoped aggregate queries."""
    cycles = _scoped(user, "performance-cycles", PerformanceCycle)
    cycle, cycle_options, filter_error = _selected_cycle(cycles, params)
    if cycle is None:
        return {
            "template_name": "hr/talent_performance_dashboard.html",
            "view_type": "talent_performance_dashboard",
            "cycle": None,
            "cycle_options": cycle_options,
            "filter_error": filter_error,
            "metrics": [
                _metric("Participants", 0, "Employees included in the selected cycle", "violet"),
                _metric("Active Goals", 0, "Goals currently being tracked in the selected cycle", "blue"),
                _metric("Average Progress", "0.00%", "Average progress across active and completed goals", "amber"),
                _metric("Completed Reviews", 0, "Reviews completed for the selected cycle", "green"),
            ],
            "health_rows": [],
            "goal_status_rows": [],
            "review_status_rows": [],
        }

    participants = _scoped(user, "performance-cycle-participants", PerformanceCycleParticipant).filter(cycle=cycle)
    goals = _scoped(user, "performance-goals", PerformanceGoal).filter(cycle=cycle)
    reviews = _scoped(user, "performance-reviews", PerformanceReview).filter(cycle=cycle)
    active_goals = goals.filter(status=PerformanceGoal.Status.ACTIVE)
    tracked_goals = goals.filter(status__in=[PerformanceGoal.Status.ACTIVE, PerformanceGoal.Status.COMPLETED])
    progress = tracked_goals.aggregate(value=Avg("progress"))["value"]
    progress_value = f"{float(progress or 0):.2f}%"

    latest_submitted_checkin = PerformanceGoalCheckIn.objects.filter(
        goal_id=OuterRef("pk"),
        state=PerformanceGoalCheckIn.State.SUBMITTED,
    ).order_by("-check_in_date", "-pk")
    health_goals = tracked_goals.annotate(
        latest_health=Subquery(latest_submitted_checkin.values("health")[:1]),
    ).annotate(
        health=Case(
            When(status=PerformanceGoal.Status.COMPLETED, then=Value(PerformanceGoalCheckIn.Health.COMPLETED)),
            When(latest_health__isnull=False, then=F("latest_health")),
            When(progress__lt=25, then=Value(PerformanceGoalCheckIn.Health.OFF_TRACK)),
            When(progress__lt=50, then=Value(PerformanceGoalCheckIn.Health.AT_RISK)),
            default=Value(PerformanceGoalCheckIn.Health.ON_TRACK),
            output_field=CharField(),
        ),
    )
    health_rows = list(health_goals.values("health").annotate(total=Count("pk")).order_by("health"))
    health_labels = dict(PerformanceGoalCheckIn.Health.choices)
    goal_status_labels = dict(PerformanceGoal.Status.choices)
    review_status_labels = dict(PerformanceReview.Status.choices)

    return {
        "template_name": "hr/talent_performance_dashboard.html",
        "view_type": "talent_performance_dashboard",
        "cycle": cycle,
        "cycle_options": cycle_options,
        "filter_error": filter_error,
        "metrics": [
            _metric("Participants", participants.count(), "Employees included in the selected cycle", "violet"),
            _metric("Active Goals", active_goals.count(), "Goals currently being tracked in the selected cycle", "blue"),
            _metric("Average Progress", progress_value, "Average progress across active and completed goals", "amber"),
            _metric(
                "Completed Reviews",
                reviews.filter(status=PerformanceReview.Status.COMPLETED).count(),
                "Reviews completed for the selected cycle",
                "green",
            ),
        ],
        "health_rows": [
            {"label": health_labels.get(row["health"], row["health"]), "total": row["total"]}
            for row in health_rows
        ],
        "goal_status_rows": [
            {"label": goal_status_labels.get(row["status"], row["status"]), "total": row["total"]}
            for row in goals.values("status").annotate(total=Count("pk")).order_by("status")
        ],
        "review_status_rows": [
            {"label": review_status_labels.get(row["status"], row["status"]), "total": row["total"]}
            for row in reviews.values("status").annotate(total=Count("pk")).order_by("status")
        ],
    }


def build_talent_growth_dashboard(user, params=None):
    """Build bounded Growth & Mobility KPIs across IDP, pool, and succession data."""
    plans = _scoped(user, "individual-development-plans", IndividualDevelopmentPlan)
    actions = _scoped(user, "individual-development-plan-actions", IndividualDevelopmentPlanAction)
    pools = _scoped(user, "talent-pools", TalentPool)
    pool_members = _scoped(user, "talent-pool-members", TalentPoolMember)
    succession_plans = _scoped(user, "succession-plans", SuccessionPlan)
    candidates = _scoped(user, "succession-candidates", SuccessionCandidate)
    active_plans = plans.filter(status=IndividualDevelopmentPlan.Status.ACTIVE)
    active_pools = pools.filter(status=TalentPool.Status.ACTIVE)
    active_succession = succession_plans.filter(status=SuccessionPlan.Status.ACTIVE)
    average_progress = active_plans.aggregate(value=Avg("progress_percentage"))["value"]
    return {
        "template_name": "hr/talent_growth_dashboard.html",
        "view_type": "talent_growth_dashboard",
        "metrics": [
            _metric("Active IDPs", active_plans.count(), "Employee development plans currently in progress", "blue"),
            _metric("IDP Actions", actions.filter(status__in=["planned", "in_progress"]).count(), "Planned or in-progress development actions", "violet"),
            _metric("Active Talent Pools", active_pools.count(), "Talent pools currently governed", "green"),
            _metric("Active Succession Plans", active_succession.count(), "Critical-role plans currently active", "amber"),
            _metric("Ready Successors", candidates.filter(readiness_level=SuccessionCandidate.Readiness.READY_NOW).count(), "Candidates marked ready now", "blue"),
            _metric("Average IDP Progress", f"{float(average_progress or 0):.2f}%", "Average progress across active IDPs", "violet"),
        ],
        "idp_status_rows": [
            {"label": dict(IndividualDevelopmentPlan.Status.choices).get(row["status"], row["status"]), "total": row["total"]}
            for row in plans.values("status").annotate(total=Count("pk")).order_by("status")
        ],
        "pool_type_rows": [
            {"label": dict(TalentPool.PoolType.choices).get(row["pool_type"], row["pool_type"]), "total": row["total"]}
            for row in pools.values("pool_type").annotate(total=Count("pk")).order_by("pool_type")
        ],
        "succession_risk_rows": [
            {"label": dict(SuccessionPlan.Risk.choices).get(row["vacancy_risk"], row["vacancy_risk"]), "total": row["total"]}
            for row in succession_plans.values("vacancy_risk").annotate(total=Count("pk")).order_by("vacancy_risk")
        ],
        "pool_member_count": pool_members.count(),
    }


def build_talent_manager_workspace_dashboard(user, params=None):
    """Build a manager-scoped planning workspace from bounded aggregates.

    HMX's Manager Workspace provisions editable component snapshots and
    publication actions. GS keeps this first parity slice read-only and derives
    the same manager-facing planning picture from the cycle participant,
    goal, and review records already owned by this add-on.
    """
    cycles = _scoped(user, "performance-cycles", PerformanceCycle)
    cycle, cycle_options, filter_error = _selected_cycle(cycles, params)
    empty_metrics = [
        _metric("Team Employees", 0, "Employees in the selected manager workspace", "violet"),
        _metric("Active Goals", 0, "Goals currently being tracked by the team", "blue"),
        _metric("Average Progress", "0.00%", "Average progress across active and completed goals", "amber"),
        _metric("Reviews Pending", 0, "Reviews still in progress for the team", "green"),
    ]
    if cycle is None:
        return {
            "template_name": "hr/talent_manager_workspace_dashboard.html",
            "view_type": "talent_manager_workspace_dashboard",
            "cycle": None,
            "cycle_options": cycle_options,
            "manager_options": [],
            "selected_manager_id": None,
            "selected_manager_label": "All managers",
            "filter_error": filter_error,
            "metrics": empty_metrics,
            "health_rows": [],
            "review_status_rows": [],
            "team_rows": [],
            "team_member_total": 0,
        }

    participants = _scoped(user, "performance-cycle-participants", PerformanceCycleParticipant).filter(cycle=cycle)
    manager_options = list(
        participants.filter(manager__isnull=False)
        .values("manager_id", "manager__employee_id", "manager__name")
        .distinct()
        .order_by("manager__name", "manager_id")[:100]
    )
    requested_manager = str((params or {}).get("manager", "")).strip()
    selected_manager_id = None
    selected_manager_label = "All managers"
    invalid_manager_filter = False
    is_full_hr = user.is_superuser or user.groups.filter(name__in=FULL_HR_GROUPS).exists()
    if requested_manager:
        if requested_manager.isdecimal() and any(row["manager_id"] == int(requested_manager) for row in manager_options):
            selected_manager_id = int(requested_manager)
        else:
            filter_error = filter_error or "Choose a manager in your access scope."
            invalid_manager_filter = True
    elif not is_full_hr:
        current_employee = Employee.objects.filter(user=user, company_id=cycle.company_id).only("pk", "name").first()
        if current_employee is not None:
            selected_manager_id = current_employee.pk
        else:
            filter_error = filter_error or "Your user is not linked to an employee manager profile."

    if selected_manager_id is not None:
        participants = participants.filter(manager_id=selected_manager_id)
        selected_manager_label = next(
            (row["manager__name"] for row in manager_options if row["manager_id"] == selected_manager_id),
            "Selected manager",
        )
    elif invalid_manager_filter or not is_full_hr:
        participants = participants.none()

    employee_ids = participants.values("employee_id")
    goals = _scoped(user, "performance-goals", PerformanceGoal).filter(
        cycle=cycle,
        employee_id__in=employee_ids,
    )
    reviews = _scoped(user, "performance-reviews", PerformanceReview).filter(
        cycle=cycle,
        employee_id__in=employee_ids,
    )
    tracked_goals = goals.filter(status__in=[PerformanceGoal.Status.ACTIVE, PerformanceGoal.Status.COMPLETED])
    progress = tracked_goals.aggregate(value=Avg("progress"))["value"]
    latest_submitted_checkin = PerformanceGoalCheckIn.objects.filter(
        goal_id=OuterRef("pk"),
        state=PerformanceGoalCheckIn.State.SUBMITTED,
    ).order_by("-check_in_date", "-pk")
    health_goals = tracked_goals.annotate(
        latest_health=Subquery(latest_submitted_checkin.values("health")[:1]),
    ).annotate(
        health=Case(
            When(status=PerformanceGoal.Status.COMPLETED, then=Value(PerformanceGoalCheckIn.Health.COMPLETED)),
            When(latest_health__isnull=False, then=F("latest_health")),
            When(progress__lt=25, then=Value(PerformanceGoalCheckIn.Health.OFF_TRACK)),
            When(progress__lt=50, then=Value(PerformanceGoalCheckIn.Health.AT_RISK)),
            default=Value(PerformanceGoalCheckIn.Health.ON_TRACK),
            output_field=CharField(),
        ),
    )
    health_labels = dict(PerformanceGoalCheckIn.Health.choices)
    review_labels = dict(PerformanceReview.Status.choices)
    member_values = list(
        participants.values("employee_id", "employee__employee_id", "employee__name")
        .order_by("employee__name", "employee_id")[:100]
    )
    goal_rows = {
        row["employee_id"]: row
        for row in goals.values("employee_id")
        .annotate(
            goal_count=Count("pk"),
            active_goal_count=Count("pk", filter=Q(status=PerformanceGoal.Status.ACTIVE)),
            average_progress=Avg("progress", filter=Q(status__in=[PerformanceGoal.Status.ACTIVE, PerformanceGoal.Status.COMPLETED])),
        )
    }
    review_rows = {
        row["employee_id"]: row
        for row in reviews.values("employee_id")
        .annotate(
            review_count=Count("pk"),
            completed_review_count=Count("pk", filter=Q(status=PerformanceReview.Status.COMPLETED)),
        )
    }
    team_rows = []
    for member in member_values:
        goal_row = goal_rows.get(member["employee_id"], {})
        review_row = review_rows.get(member["employee_id"], {})
        team_rows.append(
            {
                "employee_id": member["employee__employee_id"],
                "name": member["employee__name"],
                "goal_count": goal_row.get("goal_count", 0),
                "active_goal_count": goal_row.get("active_goal_count", 0),
                "average_progress": f"{float(goal_row.get('average_progress') or 0):.2f}%",
                "review_count": review_row.get("review_count", 0),
                "completed_review_count": review_row.get("completed_review_count", 0),
            }
        )
    return {
        "template_name": "hr/talent_manager_workspace_dashboard.html",
        "view_type": "talent_manager_workspace_dashboard",
        "cycle": cycle,
        "cycle_options": cycle_options,
        "manager_options": manager_options,
        "selected_manager_id": selected_manager_id,
        "selected_manager_label": selected_manager_label,
        "filter_error": filter_error,
        "metrics": [
            _metric("Team Employees", participants.count(), "Employees in the selected manager workspace", "violet"),
            _metric("Active Goals", goals.filter(status=PerformanceGoal.Status.ACTIVE).count(), "Goals currently being tracked by the team", "blue"),
            _metric("Average Progress", f"{float(progress or 0):.2f}%", "Average progress across active and completed goals", "amber"),
            _metric("Reviews Pending", reviews.filter(status=PerformanceReview.Status.IN_REVIEW).count(), "Reviews still in progress for the team", "green"),
        ],
        "health_rows": [
            {"label": health_labels.get(row["health"], row["health"]), "total": row["total"]}
            for row in health_goals.values("health").annotate(total=Count("pk")).order_by("health")
        ],
        "review_status_rows": [
            {"label": review_labels.get(row["status"], row["status"]), "total": row["total"]}
            for row in reviews.values("status").annotate(total=Count("pk")).order_by("status")
        ],
        "team_rows": team_rows,
        "team_member_total": participants.count(),
    }


def build_talent_job_position_workspace_dashboard(user, params=None):
    """Build a bounded Job Position performance configuration view.

    HMX exposes this as a writable client workspace on ``HrJobTalent``. GS keeps
    assignment writes in the add-on-owned assignment entities and exposes the
    same planning visibility here without extending the base HR JobPosition
    model with talent-specific fields. Writes are handled by the registered
    feature action in ``job_position_workspace.py``.
    """
    params = params or {}
    jobs = _scoped(user, "job-positions", JobPosition)
    search = str(params.get("q", "")).strip()
    if search:
        jobs = jobs.filter(Q(code__icontains=search) | Q(name__icontains=search))
    requested_id = str(params.get("job_position", "")).strip()
    requested_readiness = str(params.get("readiness", "all")).strip()
    if requested_readiness not in {"all", "ready", "not_ready"}:
        requested_readiness = "all"

    candidate_limit = 500 if requested_readiness != "all" else 100
    candidate_jobs = list(jobs.select_related("company", "department").order_by("name", "pk")[:candidate_limit])
    if requested_id.isdecimal() and not any(job.pk == int(requested_id) for job in candidate_jobs):
        selected_candidate = jobs.select_related("company", "department").filter(pk=int(requested_id)).first()
        if selected_candidate is not None:
            candidate_jobs.append(selected_candidate)

    job_ids = [job.pk for job in candidate_jobs]
    kpi_assignments = {
        assignment.job_position_id: assignment
        for assignment in TalentKPIJobTemplateAssignment.objects.select_related("template").filter(
            job_position_id__in=job_ids
        )
    }
    competency_assignments = {
        assignment.job_position_id: assignment
        for assignment in TalentCompetencyJobTemplateAssignment.objects.select_related("template").filter(
            job_position_id__in=job_ids
        )
    }
    employee_counts = dict(
        Employee.objects.filter(job_position_id__in=job_ids)
        .values("job_position_id")
        .annotate(total=Count("pk"))
        .values_list("job_position_id", "total")
    )

    def summarize(job):
        assignments = {
            "kpi": kpi_assignments.get(job.pk),
            "competency": competency_assignments.get(job.pk),
        }
        areas = []
        issues = []
        coverage = 0
        for key, label in (("kpi", "KPI"), ("competency", "Competency")):
            assignment = assignments[key]
            template = assignment.template if assignment and assignment.active else None
            template_active = bool(
                template
                and template.active
                and (key != "competency" or template.state == CompetencyTemplate.State.ACTIVE)
            )
            if assignment and assignment.active and not template_active:
                issues.append(f"{label} Template assignment is inactive or no longer usable.")
            if template_active:
                coverage += 1
            areas.append({
                "key": key,
                "label": label,
                "template_code": template.code if template_active else "",
                "template_name": template.name if template_active else "",
                "assigned": bool(assignment and assignment.active),
                "usable": template_active,
            })
        return {
            "id": job.pk,
            "code": job.code,
            "name": job.name,
            "company": job.company.name if job.company_id else "",
            "department": job.department.name if job.department_id else "",
            "employee_count": employee_counts.get(job.pk, 0),
            "coverage_count": coverage,
            "coverage": f"{coverage}/2",
            "readiness": "not_ready" if issues else "ready",
            "issues": issues,
            "areas": areas,
            "kpi_template_id": assignments["kpi"].template_id if assignments["kpi"] and assignments["kpi"].active else "",
            "competency_template_id": assignments["competency"].template_id if assignments["competency"] and assignments["competency"].active else "",
            "version_token": workspace_version_token(job, assignments["kpi"], assignments["competency"]),
        }

    summaries = [summarize(job) for job in candidate_jobs]
    if requested_readiness != "all":
        summaries = [row for row in summaries if row["readiness"] == requested_readiness]
    summaries = summaries[:100]
    selected = next((row for row in summaries if str(row["id"]) == requested_id), None)
    if selected is None and requested_id.isdecimal():
        selected = next((summarize(job) for job in candidate_jobs if job.pk == int(requested_id)), None)
    if selected is None and summaries:
        selected = summaries[0]
    job_by_id = {job.pk: job for job in candidate_jobs}
    selected_model = job_by_id.get(selected["id"]) if selected else None
    template_options = {"kpi": [], "competency": []}
    if selected_model is not None:
        template_options["kpi"] = list(
            TalentKPITemplate.objects.filter(company_id=selected_model.company_id, active=True)
            .order_by("code", "pk")[:200]
            .values("id", "code", "name")
        )
        template_options["competency"] = list(
            CompetencyTemplate.objects.filter(
                company_id=selected_model.company_id,
                active=True,
                state=CompetencyTemplate.State.ACTIVE,
            )
            .order_by("code", "pk")[:200]
            .values("id", "code", "name")
        )
    return {
        "template_name": "hr/talent_job_position_workspace.html",
        "view_type": "talent_job_position_workspace",
        "jobs": summaries,
        "selected_job": selected,
        "search": search,
        "readiness": requested_readiness,
        "total_candidates": len(summaries),
        "template_options": template_options,
    }
