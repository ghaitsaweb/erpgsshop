from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.utils import timezone

from .models import (
    CalibrationApproval,
    CalibrationFramework,
    CalibrationAdjustment,
    CalibrationResult,
    CompetencyTemplate,
    FeedbackTemplate,
    IndividualDevelopmentPlan,
    TalentCareerTransition,
    TalentPool,
    SuccessionPlan,
    PerformanceCycle,
    PerformanceCyclePhase,
    PerformanceFeedbackRequest,
    PerformanceGoal,
    PerformanceGoalCheckIn,
    PerformanceReviewPhase,
    PerformanceReviewSnapshot,
    PerformanceReview,
)


def ensure_default_performance_cycle_phases(cycle):
    """Create the HMX-shaped phase skeleton when a legacy cycle has none."""
    if cycle.phases.filter(active=True).exists():
        return list(cycle.phases.filter(active=True).order_by("sequence", "pk"))
    phase_specs = (
        (10, "PLANNING", "Planning", PerformanceCyclePhase.PhaseType.PLANNING, PerformanceCyclePhase.ReviewerGroup.HR),
        (20, "SELF_REVIEW", "Self Review", PerformanceCyclePhase.PhaseType.SELF_REVIEW, PerformanceCyclePhase.ReviewerGroup.EMPLOYEE),
        (30, "MANAGER_REVIEW", "Manager Review", PerformanceCyclePhase.PhaseType.MANAGER_REVIEW, PerformanceCyclePhase.ReviewerGroup.MANAGER),
        (40, "CALIBRATION", "Calibration", PerformanceCyclePhase.PhaseType.CALIBRATION, PerformanceCyclePhase.ReviewerGroup.HR),
        (50, "PUBLICATION", "Publication", PerformanceCyclePhase.PhaseType.PUBLICATION, PerformanceCyclePhase.ReviewerGroup.HR),
    )
    phases = [
        PerformanceCyclePhase(
            cycle=cycle,
            sequence=sequence,
            code=code,
            name=name,
            phase_type=phase_type,
            reviewer_group=reviewer_group,
            planned_start_date=cycle.planned_start_date,
            planned_end_date=cycle.planned_end_date,
            minimum_reviewers=1,
            maximum_reviewers=1,
            required=True,
            active=True,
        )
        for sequence, code, name, phase_type, reviewer_group in phase_specs
    ]
    PerformanceCyclePhase.objects.bulk_create(phases)
    return list(cycle.phases.filter(active=True).order_by("sequence", "pk"))


def ensure_performance_review_phases(review):
    """Materialize phase progress and resolve employee/manager reviewers."""
    phases = ensure_default_performance_cycle_phases(review.cycle)
    existing = {row.phase_id: row for row in review.phases.all()}
    rows = []
    for phase in phases:
        if phase.pk in existing:
            continue
        reviewer = None
        if phase.reviewer_group == PerformanceCyclePhase.ReviewerGroup.EMPLOYEE:
            reviewer = review.employee
        elif phase.reviewer_group == PerformanceCyclePhase.ReviewerGroup.MANAGER:
            reviewer = review.reviewer
        else:
            explicit = phase.reviewer_rules.filter(active=True).select_related("reviewer").order_by("sequence", "pk").first()
            reviewer = explicit.reviewer if explicit else None
        rows.append(PerformanceReviewPhase(review=review, phase=phase, reviewer=reviewer))
    if rows:
        PerformanceReviewPhase.objects.bulk_create(rows, ignore_conflicts=True)
    return list(review.phases.select_related("phase", "reviewer").order_by("phase__sequence", "pk"))


def transition_performance_cycle(cycle, action, actor, _request=None):
    transitions = {
        PerformanceCycle.Status.DRAFT: {"submit": PerformanceCycle.Status.MANAGER_REVIEW},
        PerformanceCycle.Status.MANAGER_REVIEW: {
            "publish-partially": PerformanceCycle.Status.PUBLISHED_PARTIALLY,
        },
        PerformanceCycle.Status.PUBLISHED_PARTIALLY: {"activate": PerformanceCycle.Status.ACTIVE},
        PerformanceCycle.Status.ACTIVE: {"close": PerformanceCycle.Status.CLOSED},
    }
    target = transitions.get(cycle.status, {}).get(action)
    if target is None:
        raise ValidationError("That performance cycle transition is not available from its current status.")
    if action == "submit" and not cycle.participants.exists():
        raise ValidationError("Add at least one employee before submitting the performance cycle.")
    if action == "submit":
        ensure_default_performance_cycle_phases(cycle)
    if action == "activate" and not cycle.goals.exists():
        raise ValidationError("Add at least one goal before activating the performance cycle.")
    if action == "close" and timezone.localdate() < cycle.planned_end_date:
        raise ValidationError("A performance cycle can only be closed on or after its planned end date.")
    cycle.status = target
    if target == PerformanceCycle.Status.CLOSED:
        cycle.closed_at = timezone.now()
        cycle.save(update_fields=["status", "closed_at", "updated_at"])
    else:
        cycle.save(update_fields=["status", "updated_at"])
    return cycle


def transition_performance_goal(goal, action, actor, _request=None):
    transitions = {
        PerformanceGoal.Status.DRAFT: {"activate": PerformanceGoal.Status.ACTIVE},
        PerformanceGoal.Status.ACTIVE: {"complete": PerformanceGoal.Status.COMPLETED},
    }
    target = transitions.get(goal.status, {}).get(action)
    if target is None:
        raise ValidationError("That performance goal transition is not available from its current status.")
    if goal.cycle.status not in {
        PerformanceCycle.Status.MANAGER_REVIEW,
        PerformanceCycle.Status.PUBLISHED_PARTIALLY,
        PerformanceCycle.Status.ACTIVE,
    }:
        raise ValidationError("Goals can only be activated or completed during an open performance cycle.")
    goal.status = target
    goal.save(update_fields=["status", "updated_at"])
    return goal


def transition_competency_template(template, action, actor, _request=None):
    if template.state != CompetencyTemplate.State.DRAFT or action != "activate":
        raise ValidationError("Only a draft competency template can be activated.")
    if not template.lines.filter(active=True).exists():
        raise ValidationError("Add at least one active competency before activating the template.")
    total = template.lines.filter(active=True).aggregate(total=Sum("weight"))["total"] or 0
    if total != 100:
        raise ValidationError("Active competency weights must total 100 before activation.")
    template.state = CompetencyTemplate.State.ACTIVE
    template.save(update_fields=["state", "updated_at"])
    return template


def transition_feedback_template(template, action, actor, _request=None):
    if template.state != FeedbackTemplate.State.DRAFT or action != "activate":
        raise ValidationError("Only a draft feedback template can be activated.")
    if not template.lines.filter(active=True).exists():
        raise ValidationError("Add at least one active question before activating the feedback template.")
    template.validate_section_weights()
    template.validate_reviewer_rule_weights()
    template.state = FeedbackTemplate.State.ACTIVE
    template.save(update_fields=["state", "updated_at"])
    return template


def transition_performance_goal_check_in(check_in, action, actor, _request=None):
    if check_in.state != PerformanceGoalCheckIn.State.DRAFT or action != "submit":
        raise ValidationError("Only a draft goal check-in can be submitted.")
    if check_in.goal.cycle.status != PerformanceCycle.Status.ACTIVE:
        raise ValidationError("A goal check-in can only be submitted while its cycle is active.")
    if check_in.goal.status != PerformanceGoal.Status.ACTIVE:
        raise ValidationError("A goal check-in requires an active performance goal.")
    check_in.state = PerformanceGoalCheckIn.State.SUBMITTED
    check_in.save()
    goal = check_in.goal
    goal.progress = check_in.progress_percentage
    goal.save(update_fields=["progress", "updated_at"])
    if goal.parent_goal_id:
        goal.parent_goal.refresh_progress_from_children()
    return check_in


def transition_performance_review(review, action, actor, _request=None):
    if action == "apply-template":
        if review.status != PerformanceReview.Status.DRAFT:
            raise ValidationError("Performance templates can only be applied to a draft review.")
        review.apply_kpi_template()
        review.apply_competency_template()
        return review
    transitions = {
        PerformanceReview.Status.DRAFT: {"start": PerformanceReview.Status.IN_REVIEW},
        PerformanceReview.Status.IN_REVIEW: {"complete": PerformanceReview.Status.COMPLETED},
    }
    target = transitions.get(review.status, {}).get(action)
    if target is None:
        raise ValidationError("That performance review transition is not available from its current status.")
    if review.cycle.status != PerformanceCycle.Status.ACTIVE:
        raise ValidationError("A performance review can only be completed while its cycle is active.")
    review_phases = ensure_performance_review_phases(review)
    if action == "start" and review_phases:
        first = review_phases[0]
        if first.status == PerformanceReviewPhase.Status.PENDING:
            first.status = PerformanceReviewPhase.Status.IN_PROGRESS
            first.started_at = timezone.now()
            first.save(update_fields=["status", "started_at", "updated_at"])
    score_was_computed = False
    if action == "complete" and review.score <= 0:
        computed_score = review.calculate_competency_score()
        if computed_score is None:
            computed_score = review.calculate_kpi_score()
        if computed_score is not None:
            review.score = computed_score
            score_was_computed = True
        if review.score <= 0:
            raise ValidationError("Enter a review score or competency rating greater than zero before completing the review.")
    if action == "complete":
        review.validate_feedback_reviewer_scheme()
        completed_at = timezone.now()
        for phase in review_phases:
            if phase.status not in {PerformanceReviewPhase.Status.SKIPPED, PerformanceReviewPhase.Status.APPROVED}:
                phase.status = PerformanceReviewPhase.Status.SUBMITTED
                phase.completed_at = completed_at
                phase.save(update_fields=["status", "completed_at", "updated_at"])
    feedback_score, feedback_response_count = review.calculate_feedback_summary()
    review.feedback_score = feedback_score
    review.feedback_response_count = feedback_response_count
    review.status = target
    if target == PerformanceReview.Status.COMPLETED:
        review.completed_at = timezone.now()
        update_fields = ["status", "completed_at", "updated_at", "feedback_score", "feedback_response_count"]
        if score_was_computed:
            update_fields.append("score")
        review.save(update_fields=update_fields)
    else:
        review.save(update_fields=["status", "updated_at"])
    return review


def transition_performance_review_snapshot(snapshot, action, actor, _request=None):
    if snapshot.state != PerformanceReviewSnapshot.State.DRAFT or action != "publish":
        raise ValidationError("Only a draft review snapshot can be published.")
    snapshot.prepare_from_review()
    snapshot.state = PerformanceReviewSnapshot.State.PUBLISHED
    snapshot.published_at = timezone.now()
    snapshot.published_by = actor
    snapshot.save(update_fields=["score", "feedback_score", "feedback_response_count", "competency_score", "kpi_score", "strengths", "development_plan", "payload", "state", "published_at", "published_by", "updated_at"])
    return snapshot


def transition_individual_development_plan(plan, action, actor, _request=None):
    transitions = {
        IndividualDevelopmentPlan.Status.DRAFT: {
            "submit": IndividualDevelopmentPlan.Status.IN_REVIEW,
            "cancel": IndividualDevelopmentPlan.Status.CANCELLED,
        },
        IndividualDevelopmentPlan.Status.IN_REVIEW: {
            "approve": IndividualDevelopmentPlan.Status.APPROVED,
            "cancel": IndividualDevelopmentPlan.Status.CANCELLED,
        },
        IndividualDevelopmentPlan.Status.APPROVED: {
            "activate": IndividualDevelopmentPlan.Status.ACTIVE,
            "cancel": IndividualDevelopmentPlan.Status.CANCELLED,
        },
        IndividualDevelopmentPlan.Status.ACTIVE: {
            "close": IndividualDevelopmentPlan.Status.CLOSED,
            "cancel": IndividualDevelopmentPlan.Status.CANCELLED,
        },
    }
    target = transitions.get(plan.status, {}).get(action)
    if target is None:
        raise ValidationError("That development plan transition is not available from its current status.")
    plan.status = target
    plan.save(update_fields=["status", "updated_at"])
    return plan


def transition_talent_career_transition(transition, action, actor, _request=None):
    transitions = {
        TalentCareerTransition.Status.DRAFT: {
            "submit": TalentCareerTransition.Status.IN_REVIEW,
            "cancel": TalentCareerTransition.Status.CANCELLED,
        },
        TalentCareerTransition.Status.IN_REVIEW: {
            "approve": TalentCareerTransition.Status.APPROVED,
            "cancel": TalentCareerTransition.Status.CANCELLED,
        },
        TalentCareerTransition.Status.APPROVED: {
            "activate": TalentCareerTransition.Status.ACTIVE,
            "cancel": TalentCareerTransition.Status.CANCELLED,
        },
        TalentCareerTransition.Status.ACTIVE: {
            "close": TalentCareerTransition.Status.CLOSED,
            "cancel": TalentCareerTransition.Status.CANCELLED,
        },
    }
    target = transitions.get(transition.status, {}).get(action)
    if target is None:
        raise ValidationError("That talent transition is not available from its current status.")
    transition.status = target
    transition.save(update_fields=["status", "updated_at"])
    return transition


def transition_talent_pool(pool, action, actor, _request=None):
    transitions = {
        TalentPool.Status.DRAFT: {
            "submit": TalentPool.Status.IN_REVIEW,
            "cancel": TalentPool.Status.CANCELLED,
        },
        TalentPool.Status.IN_REVIEW: {
            "approve": TalentPool.Status.APPROVED,
            "cancel": TalentPool.Status.CANCELLED,
        },
        TalentPool.Status.APPROVED: {
            "activate": TalentPool.Status.ACTIVE,
            "cancel": TalentPool.Status.CANCELLED,
        },
        TalentPool.Status.ACTIVE: {
            "close": TalentPool.Status.CLOSED,
            "cancel": TalentPool.Status.CANCELLED,
        },
    }
    target = transitions.get(pool.status, {}).get(action)
    if target is None:
        raise ValidationError("That talent pool transition is not available from its current status.")
    if action == "activate" and not pool.members.exists():
        raise ValidationError("Add at least one employee before activating the talent pool.")
    pool.status = target
    pool.save(update_fields=["status", "updated_at"])
    return pool


def transition_succession_plan(plan, action, actor, _request=None):
    transitions = {
        SuccessionPlan.Status.DRAFT: {
            "submit": SuccessionPlan.Status.IN_REVIEW,
            "cancel": SuccessionPlan.Status.CANCELLED,
        },
        SuccessionPlan.Status.IN_REVIEW: {
            "approve": SuccessionPlan.Status.APPROVED,
            "cancel": SuccessionPlan.Status.CANCELLED,
        },
        SuccessionPlan.Status.APPROVED: {
            "activate": SuccessionPlan.Status.ACTIVE,
            "cancel": SuccessionPlan.Status.CANCELLED,
        },
        SuccessionPlan.Status.ACTIVE: {
            "close": SuccessionPlan.Status.CLOSED,
            "cancel": SuccessionPlan.Status.CANCELLED,
        },
    }
    target = transitions.get(plan.status, {}).get(action)
    if target is None:
        raise ValidationError("That succession plan transition is not available from its current status.")
    if action == "activate" and not plan.candidates.exists():
        raise ValidationError("Add at least one successor candidate before activating the succession plan.")
    plan.status = target
    plan.save(update_fields=["status", "updated_at"])
    return plan


def transition_performance_feedback_request(feedback, action, actor, _request=None):
    if action == "apply-questionnaire":
        if feedback.status not in {
            PerformanceFeedbackRequest.Status.REQUESTED,
            PerformanceFeedbackRequest.Status.IN_PROGRESS,
        }:
            raise ValidationError("A questionnaire can only be applied to an open feedback request.")
        feedback.apply_questionnaire_template()
        return feedback
    transitions = {
        PerformanceFeedbackRequest.Status.REQUESTED: {
            "accept": PerformanceFeedbackRequest.Status.IN_PROGRESS,
            "decline": PerformanceFeedbackRequest.Status.DECLINED,
        },
        PerformanceFeedbackRequest.Status.IN_PROGRESS: {
            "submit": PerformanceFeedbackRequest.Status.SUBMITTED,
            "decline": PerformanceFeedbackRequest.Status.DECLINED,
        },
    }
    target = transitions.get(feedback.status, {}).get(action)
    if target is None:
        raise ValidationError("That feedback request transition is not available from its current status.")
    if action == "submit":
        feedback.prepare_submission()
    feedback.status = target
    if target == PerformanceFeedbackRequest.Status.SUBMITTED:
        feedback.submitted_at = timezone.now()
        update_fields = ["status", "submitted_at", "updated_at"]
        if feedback.score is not None:
            update_fields.append("score")
        feedback.save(update_fields=update_fields)
    else:
        feedback.save(update_fields=["status", "updated_at"])
    return feedback


def transition_calibration_framework(framework, action, actor, _request=None):
    if framework.state != CalibrationFramework.State.DRAFT or action != "activate":
        raise ValidationError("Only a draft calibration framework can be activated.")
    framework.state = CalibrationFramework.State.ACTIVE
    framework.save(update_fields=["state", "updated_at"])
    return framework


def transition_calibration_result(result, action, actor, _request=None):
    if action == "derive-scores":
        if result.state != CalibrationResult.State.DRAFT:
            raise ValidationError("Only a draft calibration result can derive scores.")
        if result.framework.state != CalibrationFramework.State.ACTIVE:
            raise ValidationError("The calibration framework must be active before deriving scores.")
        result.derive_axis_scores()
        result.save(update_fields=["x_score", "y_score", "box_index", "box_label", "updated_at"])
        return result
    if result.state != CalibrationResult.State.DRAFT or action != "finalize":
        raise ValidationError("Only a draft calibration result can be finalized.")
    if result.framework.state != CalibrationFramework.State.ACTIVE:
        raise ValidationError("The calibration framework must be active before finalizing a result.")
    if result.review.status != PerformanceReview.Status.COMPLETED:
        raise ValidationError("Complete the performance review before finalizing calibration.")
    if result.framework.approval_required:
        approval = getattr(result, "approval", None)
        if approval is None or approval.state != CalibrationApproval.State.APPROVED:
            raise ValidationError("Approve the calibration result before finalizing it.")
    result.calculate_box()
    result.state = CalibrationResult.State.FINALIZED
    result.finalized_at = timezone.now()
    result.save(update_fields=["box_index", "box_label", "state", "finalized_at", "updated_at"])
    return result


def transition_calibration_approval(approval, action, actor, _request=None):
    if approval.result.state != CalibrationResult.State.DRAFT:
        raise ValidationError("Only a draft calibration result can be approved.")
    if not approval.result.framework.approval_required:
        raise ValidationError("The calibration framework does not require approval.")
    if action == "submit":
        if approval.state not in {CalibrationApproval.State.DRAFT, CalibrationApproval.State.REJECTED}:
            raise ValidationError("Only a draft or rejected calibration approval can be submitted.")
        if approval.result.framework.state != CalibrationFramework.State.ACTIVE:
            raise ValidationError("The calibration framework must be active before approval submission.")
        if approval.result.review.status != PerformanceReview.Status.COMPLETED:
            raise ValidationError("Complete the performance review before submitting calibration approval.")
        approval.state = CalibrationApproval.State.SUBMITTED
        approval.requested_by = actor
        approval.submitted_at = timezone.now()
        approval.save(update_fields=["state", "requested_by", "submitted_at", "updated_at"])
        return approval
    if approval.state != CalibrationApproval.State.SUBMITTED or action not in {"approve", "reject"}:
        raise ValidationError("Only a submitted calibration approval can be approved or rejected.")
    approval.state = CalibrationApproval.State.APPROVED if action == "approve" else CalibrationApproval.State.REJECTED
    approval.decided_by = actor
    approval.decided_at = timezone.now()
    approval.save(update_fields=["state", "decided_by", "decided_at", "updated_at"])
    return approval


def transition_calibration_adjustment(adjustment, action, actor, _request=None):
    if adjustment.state != CalibrationAdjustment.State.DRAFT or action != "apply":
        raise ValidationError("Only a draft calibration adjustment can be applied.")
    result = adjustment.result
    if result.state != CalibrationResult.State.DRAFT:
        raise ValidationError("Only a draft calibration result can be adjusted.")
    adjustment.previous_x_score = result.x_score
    adjustment.previous_y_score = result.y_score
    adjustment.previous_box_label = result.box_label
    result.x_score = adjustment.requested_x_score
    result.y_score = adjustment.requested_y_score
    result.calculate_box()
    result.save(update_fields=["x_score", "y_score", "box_index", "box_label", "box_color", "updated_at"])
    adjustment.state = CalibrationAdjustment.State.APPLIED
    adjustment.adjusted_by = actor
    adjustment.adjusted_at = timezone.now()
    adjustment.save(update_fields=["previous_x_score", "previous_y_score", "previous_box_label", "state", "adjusted_by", "adjusted_at", "updated_at"])
    return adjustment
