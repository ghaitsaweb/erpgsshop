"""Transactional Performance Evaluation workspace owned by GS HR Talent."""

import hashlib
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse

from modules.hr.access import FULL_HR_GROUPS, HR_SUPERVISOR, _group_names, can_hr_entity_action, scope_hr_queryset
from modules.organization.context import scope_queryset as scope_organization_queryset

from .models import (
    PerformanceReview,
    PerformanceReviewCompetency,
    PerformanceReviewKPI,
    PerformanceReviewSnapshot,
)
from .transitions import transition_performance_review, transition_performance_review_snapshot


FEATURE_SLUG = "talent-performance-evaluation"
MAX_REVIEWS = 100
MAX_LINES = 200


def _scoped_reviews(user):
    return scope_organization_queryset(
        scope_hr_queryset(user, "performance-reviews", PerformanceReview.objects.all())
    )


def _review_access_mode(user, review):
    if user.is_superuser or _group_names(user) & FULL_HR_GROUPS:
        return "governance"
    if review.reviewer_id and review.reviewer.user_id == user.pk:
        return "manager"
    if review.employee_id and review.employee.user_id == user.pk:
        return "self"
    if review.employee_id and review.employee.supervisor_id and review.employee.supervisor.user_id == user.pk:
        return "manager"
    if HR_SUPERVISOR in _group_names(user):
        return "manager"
    return "readonly"


def review_workspace_version_token(review, kpi_lines=(), competency_lines=()):
    parts = [str(review.pk), review.updated_at.isoformat() if review.updated_at else "", review.status]
    for line in [*kpi_lines, *competency_lines]:
        parts.extend([str(line.pk), line.updated_at.isoformat() if line.updated_at else ""])
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _selected_review(reviews, params):
    requested = str((params or {}).get("review", "")).strip()
    if requested.isdecimal():
        selected = next((review for review in reviews if review.pk == int(requested)), None)
        if selected is not None:
            return selected, ""
        return None, "Choose a review in your access scope."
    return (reviews[0], "") if reviews else (None, "")


def _line_status(progress):
    if progress is None or progress < Decimal("70"):
        return "At Risk"
    if progress >= Decimal("100"):
        return "Exceeding"
    return "On Track"


def build_talent_performance_evaluation_workspace(user, params=None):
    params = params or {}
    reviews_query = _scoped_reviews(user).select_related("company", "cycle", "employee", "reviewer")
    search = str(params.get("q", "")).strip()
    status = str(params.get("status", "all")).strip().lower()
    if search:
        reviews_query = reviews_query.filter(
            employee__name__icontains=search
        ) | reviews_query.filter(employee__employee_id__icontains=search)
    if status in {choice for choice, _label in PerformanceReview.Status.choices}:
        reviews_query = reviews_query.filter(status=status)
    else:
        status = "all"
    reviews = list(reviews_query.order_by("-updated_at", "-pk")[:MAX_REVIEWS])
    selected, filter_error = _selected_review(reviews, params)
    rows = [
        {
            "id": review.pk,
            "employee": review.employee.name,
            "employee_id": review.employee.employee_id,
            "cycle": review.cycle.code,
            "reviewer": review.reviewer.name,
            "status": review.get_status_display(),
            "status_key": review.status,
            "score": review.score,
            "updated_at": review.updated_at,
        }
        for review in reviews
    ]
    selected_payload = None
    if selected is not None:
        access_mode = _review_access_mode(user, selected)
        kpi_lines = list(
            PerformanceReviewKPI.objects.filter(review=selected)
            .select_related("kpi", "target_level")
            .order_by("weight", "pk")[:MAX_LINES]
        )
        competency_lines = list(
            PerformanceReviewCompetency.objects.filter(review=selected)
            .select_related("competency", "level")
            .order_by("weight", "pk")[:MAX_LINES]
        )
        selected_payload = {
            "id": selected.pk,
            "employee": selected.employee.name,
            "employee_id": selected.employee.employee_id,
            "cycle": selected.cycle.code,
            "cycle_name": selected.cycle.name,
            "reviewer": selected.reviewer.name,
            "status": selected.status,
            "status_label": selected.get_status_display(),
            "score": selected.score,
            "strengths": selected.strengths,
            "development_plan": selected.development_plan,
            "feedback_score": selected.feedback_score,
            "feedback_response_count": selected.feedback_response_count,
            "access_mode": access_mode,
            "kpi_score": selected.calculate_kpi_score(),
            "competency_score": selected.calculate_competency_score(),
            "version_token": review_workspace_version_token(selected, kpi_lines, competency_lines),
            "can_edit": access_mode in {"self", "manager", "governance"}
            and selected.status in {PerformanceReview.Status.DRAFT, PerformanceReview.Status.IN_REVIEW},
            "can_manage": access_mode in {"manager", "governance"},
            "can_start": access_mode in {"manager", "governance"} and selected.status == PerformanceReview.Status.DRAFT,
            "can_complete": access_mode in {"manager", "governance"} and selected.status == PerformanceReview.Status.IN_REVIEW,
            "can_publish": access_mode == "governance" and selected.status == PerformanceReview.Status.COMPLETED,
            "kpis": [
                {
                    "id": line.pk,
                    "name": line.kpi.name,
                    "code": line.kpi.code,
                    "baseline_target": line.baseline_target,
                    "adjusted_target": line.adjusted_target,
                    "current_value": line.current_value,
                    "self_score": line.self_score,
                    "manager_score": line.manager_score,
                    "weight": line.weight,
                    "progress": line.calculate_progress(),
                    "status": _line_status(line.calculate_progress()),
                    "note": line.note,
                }
                for line in kpi_lines
            ],
            "competencies": [
                {
                    "id": line.pk,
                    "name": line.competency.name,
                    "code": line.competency.code,
                    "level": line.level.name if line.level_id else "",
                    "rating": line.rating,
                    "weight": line.weight,
                    "note": line.note,
                }
                for line in competency_lines
            ],
        }
    return {
        "template_name": "hr/talent_performance_evaluation_workspace.html",
        "view_type": "talent_performance_evaluation_workspace",
        "reviews": rows,
        "selected_review": selected_payload,
        "search": search,
        "status": status,
        "status_options": [("all", "All"), *PerformanceReview.Status.choices],
        "filter_error": filter_error,
        "total_reviews": len(rows),
    }


def _decimal(raw, field, *, minimum=None, maximum=None, allow_blank=True):
    value = str(raw or "").strip()
    if not value and allow_blank:
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{field} must be numeric.") from exc
    if minimum is not None and parsed < minimum:
        raise ValidationError(f"{field} must be at least {minimum}.")
    if maximum is not None and parsed > maximum:
        raise ValidationError(f"{field} must be at most {maximum}.")
    return parsed


def _apply_review_workspace(request):
    if not can_hr_entity_action(request.user, "performance-reviews", "change"):
        raise PermissionError("You are not allowed to change performance reviews.")
    review_id = str(request.POST.get("review_id", "")).strip()
    if not review_id.isdecimal() or int(review_id) <= 0:
        raise ValidationError("Performance Review is required.")
    review = _scoped_reviews(request.user).select_for_update().filter(pk=int(review_id)).first()
    if review is None:
        raise PermissionError("Performance Review was not found or is no longer accessible.")
    kpi_lines = list(
        PerformanceReviewKPI.objects.select_for_update().filter(review=review).order_by("pk").iterator(
            chunk_size=MAX_LINES
        )
    )
    competency_lines = list(
        PerformanceReviewCompetency.objects.select_for_update().filter(review=review).order_by("pk").iterator(
            chunk_size=MAX_LINES
        )
    )
    expected_token = review_workspace_version_token(review, kpi_lines, competency_lines)
    if str(request.POST.get("version_token", "")).strip() != expected_token:
        raise ValidationError("This review changed after you opened it. Reload and try again.")
    access_mode = _review_access_mode(request.user, review)
    if access_mode == "readonly":
        raise PermissionError("You are not allowed to edit this performance review.")
    action = str(request.POST.get("workspace_action", "save")).strip().lower()
    if action == "apply-template":
        if access_mode not in {"manager", "governance"}:
            raise PermissionError("Only the manager or HR governance role can apply performance templates.")
        transition_performance_review(review, "apply-template", request.user)
        return review
    if action == "start":
        if access_mode not in {"manager", "governance"}:
            raise PermissionError("Only the manager or HR governance role can start a performance review.")
        transition_performance_review(review, "start", request.user)
        return review
    if action == "publish":
        if access_mode != "governance":
            raise PermissionError("Only HR governance can publish a performance review snapshot.")
        snapshot, _created = PerformanceReviewSnapshot.objects.select_for_update().get_or_create(review=review)
        transition_performance_review_snapshot(snapshot, "publish", request.user)
        return review
    if review.status == PerformanceReview.Status.COMPLETED:
        raise ValidationError("Completed performance reviews are immutable.")
    for line in kpi_lines:
        line.current_value = _decimal(request.POST.get(f"kpi_{line.pk}_current_value"), "KPI current value")
        line.self_score = _decimal(request.POST.get(f"kpi_{line.pk}_self_score"), "KPI self score", minimum=Decimal("0"), maximum=Decimal("100"))
        if access_mode in {"manager", "governance"}:
            line.manager_score = _decimal(request.POST.get(f"kpi_{line.pk}_manager_score"), "KPI manager score", minimum=Decimal("0"), maximum=Decimal("100"))
        line.note = str(request.POST.get(f"kpi_{line.pk}_note", "")).strip()[:5000]
        line.status = line.calculate_status()
        line.updated_at = review.updated_at
    for line in competency_lines:
        line.rating = _decimal(request.POST.get(f"competency_{line.pk}_rating"), "Competency rating", minimum=Decimal("0"), maximum=Decimal("5"))
        line.note = str(request.POST.get(f"competency_{line.pk}_note", "")).strip()[:5000]
        line.updated_at = review.updated_at
    if access_mode in {"manager", "governance"}:
        review.strengths = str(request.POST.get("strengths", "")).strip()[:5000]
        review.development_plan = str(request.POST.get("development_plan", "")).strip()[:5000]
        score = _decimal(request.POST.get("score"), "Review score", minimum=Decimal("0"), maximum=Decimal("5"))
        if score is not None:
            review.score = score
    review.updated_at = review.updated_at
    if action == "complete":
        if access_mode not in {"manager", "governance"}:
            raise PermissionError("Only the manager or HR governance role can complete a performance review.")
        if kpi_lines:
            PerformanceReviewKPI.objects.bulk_update(
                kpi_lines,
                ["current_value", "self_score", "manager_score", "note", "status", "updated_at"],
                batch_size=200,
            )
        if competency_lines:
            PerformanceReviewCompetency.objects.bulk_update(
                competency_lines, ["rating", "note", "updated_at"], batch_size=200
            )
        review.save(update_fields=["score", "strengths", "development_plan", "updated_at"])
        transition_performance_review(review, "complete", request.user)
        return review
    if kpi_lines:
        PerformanceReviewKPI.objects.bulk_update(
            kpi_lines,
            ["current_value", "self_score", "manager_score", "note", "status", "updated_at"],
            batch_size=200,
        )
    if competency_lines:
        PerformanceReviewCompetency.objects.bulk_update(
            competency_lines, ["rating", "note", "updated_at"], batch_size=200
        )
    review.save(update_fields=["score", "strengths", "development_plan", "updated_at"])
    return review


@transaction.atomic
def save_talent_performance_evaluation_workspace(request):
    try:
        _apply_review_workspace(request)
    except PermissionError as exc:
        messages.error(request, str(exc))
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, "Performance review workspace saved.")
    query = {
        "review": request.POST.get("review_id", ""),
        "status": request.POST.get("status", "all"),
    }
    if request.POST.get("q"):
        query["q"] = request.POST["q"]
    return redirect(f"{reverse('hr_feature', kwargs={'feature': FEATURE_SLUG})}?{urlencode(query)}")
