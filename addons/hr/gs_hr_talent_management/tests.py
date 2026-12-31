from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from core.models import Company, Employee
from core.pivots import rows_xlsx_response

from .entity_config import ENTITY_CONFIG
from .dashboard import (
    build_talent_growth_dashboard,
    build_talent_manager_workspace_dashboard,
    build_talent_performance_dashboard,
)
from .imports import IMPORT_CONFIG, apply_talent_import, talent_import_template_rows, validate_talent_import
from .models import (
    CalibrationApproval,
    CalibrationFramework,
    CalibrationBoxClass,
    CalibrationAdjustment,
    CalibrationRangeClass,
    CalibrationResult,
    Competency,
    CompetencyCategory,
    CompetencyLevel,
    CompetencyTemplate,
    CompetencyTemplateLine,
    FeedbackQuestion,
    FeedbackTemplate,
    FeedbackTemplateReviewerRule,
    FeedbackTemplateSection,
    FeedbackTemplateLine,
    IndividualDevelopmentPlan,
    IndividualDevelopmentPlanAction,
    TalentCareerTransition,
    TalentPool,
    TalentPoolMember,
    SuccessionPlan,
    SuccessionCandidate,
    PerformanceCycle,
    PerformanceCycleParticipant,
    PerformanceGoal,
    PerformanceGoalCheckIn,
    PerformanceRatingBand,
    PerformanceRatingScale,
    PerformanceReview,
    PerformanceFeedbackRequest,
    PerformanceFeedbackAnswer,
    PerformanceReviewCompetency,
    PerformanceReviewSnapshot,
    TalentKPIScoringClass,
    TalentKPI,
    validate_performance_attachment,
)
from .transitions import (
    transition_calibration_approval,
    transition_calibration_framework,
    transition_calibration_result,
    transition_calibration_adjustment,
    transition_competency_template,
    transition_feedback_template,
    transition_performance_cycle,
    transition_performance_feedback_request,
    transition_performance_goal,
    transition_performance_goal_check_in,
    transition_performance_review,
    transition_performance_review_snapshot,
    transition_individual_development_plan,
    transition_talent_career_transition,
    transition_talent_pool,
    transition_succession_plan,
)


class TalentManagementFoundationTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(username="talent-owner", password="secret")
        reviewer_user = user_model.objects.create_user(username="talent-reviewer", password="secret")
        self.company = Company.objects.create(code="TALENT", name="Talent Company")
        self.kpi = TalentKPI.objects.create(
            company=self.company,
            code="CSAT",
            name="Customer Satisfaction",
            unit="percent",
            lower_bound=Decimal("0"),
            upper_bound=Decimal("100"),
        )
        self.competency_category = CompetencyCategory.objects.create(
            company=self.company,
            code="CORE",
            name="Core Competencies",
        )
        self.competency = Competency.objects.create(
            company=self.company,
            category=self.competency_category,
            code="OWNERSHIP",
            name="Ownership",
        )
        self.competency_level = CompetencyLevel.objects.create(
            competency=self.competency,
            sequence=1,
            name="Strong",
            minimum_score=Decimal("4"),
            description="Consistently demonstrates ownership.",
        )
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="EMP-001",
            name="Talent Employee",
            user=self.owner,
        )
        self.reviewer = Employee.objects.create(
            company=self.company,
            employee_id="EMP-002",
            name="Talent Reviewer",
            user=reviewer_user,
        )
        self.cycle = PerformanceCycle.objects.create(
            company=self.company,
            code="FY26",
            name="FY 2026 Performance Cycle",
            owner=self.owner,
            planned_start_date=timezone.localdate() - timedelta(days=90),
            planned_end_date=timezone.localdate() - timedelta(days=1),
        )

    def test_hmx_cycle_lifecycle_requires_participant_and_goal(self):
        with self.assertRaisesMessage(ValidationError, "at least one employee"):
            transition_performance_cycle(self.cycle, "submit", self.owner)

        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        transition_performance_cycle(self.cycle, "submit", self.owner)
        transition_performance_cycle(self.cycle, "publish-partially", self.owner)

        with self.assertRaisesMessage(ValidationError, "at least one goal"):
            transition_performance_cycle(self.cycle, "activate", self.owner)

        goal = PerformanceGoal.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            kpi=self.kpi,
            objective="Improve customer response time",
            target=Decimal("90"),
            metric="percent",
            weight=Decimal("100"),
        )
        transition_performance_cycle(self.cycle, "activate", self.owner)
        transition_performance_goal(goal, "activate", self.owner)
        self.assertEqual(PerformanceCycle.objects.get(pk=self.cycle.pk).status, PerformanceCycle.Status.ACTIVE)
        self.assertEqual(PerformanceGoal.objects.get(pk=goal.pk).status, PerformanceGoal.Status.ACTIVE)

    def test_kpi_is_company_scoped_and_bounds_are_validated(self):
        invalid = TalentKPI(
            company=self.company,
            code="BAD",
            name="Invalid",
            lower_bound=Decimal("100"),
            upper_bound=Decimal("10"),
        )
        with self.assertRaisesMessage(ValidationError, "upper bound"):
            invalid.full_clean()

        other_company = Company.objects.create(code="KPI-OTHER", name="Other KPI Company")
        other_kpi = TalentKPI.objects.create(company=other_company, code="OTHER", name="Other KPI")
        goal = PerformanceGoal(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            kpi=other_kpi,
            objective="Cross-company KPI",
        )
        with self.assertRaisesMessage(ValidationError, "KPI must belong"):
            goal.full_clean()

        self.cycle.status = PerformanceCycle.Status.ACTIVE
        self.cycle.save(update_fields=["status", "updated_at"])
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            score=Decimal("4.25"),
        )
        transition_performance_review(review, "start", self.reviewer)
        transition_performance_review(review, "complete", self.reviewer)
        self.assertEqual(PerformanceReview.objects.get(pk=review.pk).status, PerformanceReview.Status.COMPLETED)

    def test_goal_hierarchy_requires_same_cycle_and_company(self):
        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        parent = PerformanceGoal.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            objective="Company customer outcome",
            target=Decimal("100"),
        )
        child = PerformanceGoal(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            parent_goal=parent,
            objective="Team customer outcome",
            target=Decimal("100"),
            weight=Decimal("100"),
        )
        child.full_clean()
        child.save()
        child.status = PerformanceGoal.Status.ACTIVE
        child.progress = Decimal("60")
        child.save(update_fields=["status", "progress", "updated_at"])
        parent.refresh_progress_from_children()
        parent.refresh_from_db()
        self.assertEqual(parent.progress, Decimal("60.00"))
        other_company = Company.objects.create(code="GOAL-OTHER", name="Other Goal Company")
        invalid = PerformanceGoal(
            company=other_company,
            cycle=self.cycle,
            employee=participant.employee,
            parent_goal=parent,
            objective="Cross-company child",
        )
        with self.assertRaisesMessage(ValidationError, "same company"):
            invalid.full_clean()

    def test_team_goal_cascaded_target_uses_equal_split(self):
        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        goal = PerformanceGoal(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            objective="Team customer outcome",
            goal_level=PerformanceGoal.GoalLevel.TEAM,
            contribution_mode=PerformanceGoal.ContributionMode.CASCADED_GOAL,
            target=Decimal("100"),
        )
        goal.full_clean()
        self.assertEqual(goal.calculate_contribution_target(4), Decimal("25.00"))

        invalid = PerformanceGoal(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            objective="Individual cascaded outcome",
            contribution_mode=PerformanceGoal.ContributionMode.CASCADED_GOAL,
        )
        with self.assertRaisesMessage(ValidationError, "Only team goals"):
            invalid.full_clean()

    def test_kpi_automatic_computation_is_cycle_scoped(self):
        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        goal = PerformanceGoal.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            kpi=self.kpi,
            objective="Countable customer outcome",
            target=Decimal("100"),
            progress=Decimal("60"),
            status=PerformanceGoal.Status.ACTIVE,
        )
        self.kpi.computation_mode = TalentKPI.ComputationMode.COUNT
        self.kpi.save(update_fields=["computation_mode", "updated_at"])
        self.assertEqual(self.kpi.calculate_value(self.cycle), Decimal("1"))

        self.kpi.computation_mode = TalentKPI.ComputationMode.SUM
        self.kpi.computation_field = TalentKPI.ComputationField.PROGRESS
        self.kpi.save(update_fields=["computation_mode", "computation_field", "updated_at"])
        self.assertEqual(self.kpi.calculate_value(self.cycle, self.employee), Decimal("60.00"))
        self.assertEqual(goal.kpi_id, self.kpi.pk)

    def test_cycle_rating_scale_resolves_review_band(self):
        scale = PerformanceRatingScale.objects.create(
            company=self.company,
            code="FY26-SCALE",
            name="FY26 Rating Scale",
            maximum_score=Decimal("5"),
        )
        band = PerformanceRatingBand.objects.create(
            scale=scale,
            sequence=1,
            name="Exceeds",
            min_score=Decimal("4"),
            max_score=Decimal("5"),
        )
        self.cycle.rating_scale = scale
        self.cycle.full_clean()
        self.cycle.save(update_fields=["rating_scale", "updated_at"])
        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            reviewer=self.reviewer,
            score=Decimal("4.25"),
        )
        self.assertEqual(review.resolve_rating_band(), band)

    def test_likert_kpi_accepts_scoring_classes_and_min_max_rejects_them(self):
        likert = TalentKPI.objects.create(
            company=self.company,
            code="QUALITY",
            name="Quality Rating",
            scoring_method=TalentKPI.ScoringMethod.LIKERT,
        )
        scoring_class = TalentKPIScoringClass.objects.create(
            kpi=likert,
            sequence=1,
            name="Exceeds",
            description="Performance is consistently above target.",
        )
        self.assertEqual(scoring_class.kpi_id, likert.pk)
        invalid = TalentKPIScoringClass(
            kpi=self.kpi,
            sequence=1,
            name="Not Applicable",
            description="This KPI uses min-max scoring.",
        )
        with self.assertRaisesMessage(ValidationError, "Likert KPI"):
            invalid.full_clean()

    def test_goal_check_in_calculates_progress_health_and_locks_on_submit(self):
        self.cycle.status = PerformanceCycle.Status.ACTIVE
        self.cycle.save(update_fields=["status"])
        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        goal = PerformanceGoal.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            objective="Improve customer response time",
            target=Decimal("100"),
            status=PerformanceGoal.Status.ACTIVE,
        )
        check_in = PerformanceGoalCheckIn.objects.create(
            goal=goal,
            check_in_date=self.cycle.planned_end_date,
            updated_value=Decimal("60"),
            confidence_level=Decimal("80"),
            progress_notes="The target is progressing as planned.",
        )
        transition_performance_goal_check_in(check_in, "submit", self.owner)
        check_in.refresh_from_db()
        self.assertEqual(check_in.progress_percentage, Decimal("60.00"))
        self.assertEqual(check_in.health, PerformanceGoalCheckIn.Health.ON_TRACK)
        self.assertEqual(check_in.state, PerformanceGoalCheckIn.State.SUBMITTED)
        goal.refresh_from_db()
        self.assertEqual(goal.progress, Decimal("60.00"))
        with self.assertRaisesMessage(ValidationError, "immutable"):
            check_in.save()

    def test_performance_evidence_attachment_is_bounded(self):
        evidence = SimpleUploadedFile("evidence.pdf", b"x" * (10 * 1024 * 1024 + 1))
        with self.assertRaisesMessage(ValidationError, "10 MB"):
            validate_performance_attachment(evidence)

    def test_rating_scale_resolves_band_and_rejects_overlap(self):
        scale = PerformanceRatingScale.objects.create(
            company=self.company,
            code="STANDARD-5",
            name="Standard Five Point Scale",
            maximum_score=Decimal("5"),
        )
        low = PerformanceRatingBand.objects.create(
            scale=scale, sequence=10, name="Needs Improvement", min_score=Decimal("0"), max_score=Decimal("2.49")
        )
        high = PerformanceRatingBand.objects.create(
            scale=scale, sequence=20, name="Exceeds Expectations", min_score=Decimal("2.50"), max_score=Decimal("5")
        )
        self.assertEqual(scale.resolve_band(Decimal("1.5")), low)
        self.assertEqual(scale.resolve_band(Decimal("4.5")), high)
        overlapping = PerformanceRatingBand(
            scale=scale, sequence=30, name="Overlap", min_score=Decimal("2"), max_score=Decimal("3")
        )
        with self.assertRaisesMessage(ValidationError, "cannot overlap"):
            overlapping.full_clean()

    def test_weighted_competency_template_activates_at_one_hundred_percent(self):
        template = CompetencyTemplate.objects.create(
            company=self.company,
            code="CORE-2026",
            name="Core Competency Matrix",
        )
        CompetencyTemplateLine.objects.create(
            template=template,
            competency=self.competency,
            target_level=self.competency_level,
            sequence=10,
            weight=Decimal("100"),
        )
        self.assertEqual(template.weighted_total, Decimal("100"))
        transition_competency_template(template, "activate", self.owner)
        template.refresh_from_db()
        self.assertEqual(template.state, CompetencyTemplate.State.ACTIVE)
        cycle = PerformanceCycle(
            company=self.company,
            code="FY26-TEMPLATE",
            name="Template Cycle",
            owner=self.owner,
            competency_template=template,
            planned_start_date=timezone.localdate(),
            planned_end_date=timezone.localdate() + timedelta(days=30),
        )
        cycle.full_clean()

    def test_review_applies_active_competency_template_without_duplicates(self):
        template = CompetencyTemplate.objects.create(
            company=self.company,
            code="REVIEW-2026",
            name="Review Competencies",
        )
        CompetencyTemplateLine.objects.create(
            template=template,
            competency=self.competency,
            target_level=self.competency_level,
            sequence=10,
            weight=Decimal("100"),
        )
        transition_competency_template(template, "activate", self.owner)
        self.cycle.competency_template = template
        self.cycle.save(update_fields=["competency_template", "updated_at"])
        PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
        )
        transition_performance_review(review, "apply-template", self.reviewer)
        transition_performance_review(review, "apply-template", self.reviewer)
        ratings = list(review.competency_ratings.all())
        self.assertEqual(len(ratings), 1)
        self.assertEqual(ratings[0].level_id, self.competency_level.pk)
        self.assertEqual(ratings[0].weight, Decimal("100.00"))

    def test_review_completion_computes_score_from_weighted_competency_ratings(self):
        self.cycle.status = PerformanceCycle.Status.ACTIVE
        self.cycle.save(update_fields=["status"])
        PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.IN_REVIEW,
        )
        PerformanceReviewCompetency.objects.create(
            review=review,
            competency=self.competency,
            level=self.competency_level,
            weight=Decimal("100"),
        )
        transition_performance_review(review, "complete", self.reviewer)
        review.refresh_from_db()
        self.assertEqual(review.score, Decimal("4.00"))
        self.assertEqual(review.status, PerformanceReview.Status.COMPLETED)

    def test_feedback_question_answer_is_company_scoped_and_locks_after_submit(self):
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
        )
        feedback = PerformanceFeedbackRequest.objects.create(
            review=review,
            reviewer=self.reviewer,
        )
        question = FeedbackQuestion.objects.create(
            company=self.company,
            code="COLLAB",
            name="Collaboration",
            prompt="How well does this employee collaborate?",
        )
        answer = PerformanceFeedbackAnswer.objects.create(
            request=feedback,
            question=question,
            score=Decimal("4"),
        )
        feedback.status = PerformanceFeedbackRequest.Status.SUBMITTED
        feedback.score = Decimal("4")
        feedback.save(update_fields=["status", "score", "updated_at"])
        with self.assertRaisesMessage(ValidationError, "immutable"):
            answer.save()

    def test_feedback_questionnaire_template_applies_without_duplicate_answers(self):
        question = FeedbackQuestion.objects.create(
            company=self.company,
            code="COLLAB-TEMPLATE",
            name="Collaboration Template Question",
            prompt="How well does this employee collaborate?",
        )
        template = FeedbackTemplate.objects.create(
            company=self.company,
            code="360-CORE",
            name="Core 360 Questionnaire",
        )
        FeedbackTemplateLine.objects.create(template=template, question=question, sequence=10)
        transition_feedback_template(template, "activate", self.owner)
        self.cycle.feedback_template = template
        self.cycle.save(update_fields=["feedback_template", "updated_at"])
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
        )
        feedback = PerformanceFeedbackRequest.objects.create(review=review, reviewer=self.reviewer)
        transition_performance_feedback_request(feedback, "apply-questionnaire", self.reviewer)
        transition_performance_feedback_request(feedback, "apply-questionnaire", self.reviewer)
        self.assertEqual(feedback.answers.count(), 1)
        self.assertEqual(feedback.answers.get().question_id, question.pk)
        feedback.status = PerformanceFeedbackRequest.Status.IN_PROGRESS
        feedback.save(update_fields=["status", "updated_at"])
        feedback.answers.update(score=Decimal("4"))
        transition_performance_feedback_request(feedback, "submit", self.reviewer)
        feedback.refresh_from_db()
        self.assertEqual(feedback.score, Decimal("4.00"))

    def test_feedback_template_sections_require_explicit_weights_to_total_100(self):
        question = FeedbackQuestion.objects.create(
            company=self.company,
            code="SECTION-Q",
            name="Section Question",
            prompt="How effective is the employee?",
        )
        template = FeedbackTemplate.objects.create(
            company=self.company,
            code="SECTION-TEMPLATE",
            name="Sectioned Feedback",
        )
        first = FeedbackTemplateSection.objects.create(
            template=template,
            sequence=10,
            code="RESULTS",
            name="Results",
            weight=Decimal("60"),
        )
        second = FeedbackTemplateSection.objects.create(
            template=template,
            sequence=20,
            code="BEHAVIORS",
            name="Behaviors",
            weight=Decimal("30"),
        )
        FeedbackTemplateLine.objects.create(template=template, section=first, question=question)
        with self.assertRaisesMessage(ValidationError, "total 100"):
            transition_feedback_template(template, "activate", self.owner)
        second.weight = Decimal("40")
        second.save(update_fields=["weight", "updated_at"])
        transition_feedback_template(template, "activate", self.owner)
        template.refresh_from_db()
        self.assertEqual(template.state, FeedbackTemplate.State.ACTIVE)

    def test_feedback_reviewer_rules_enforce_group_limits_on_review_completion(self):
        question = FeedbackQuestion.objects.create(
            company=self.company,
            code="RULE-Q",
            name="Reviewer Rule Question",
            prompt="How effective is the employee?",
        )
        template = FeedbackTemplate.objects.create(
            company=self.company,
            code="RULE-TEMPLATE",
            name="Reviewer Rules",
        )
        FeedbackTemplateLine.objects.create(template=template, question=question)
        FeedbackTemplateReviewerRule.objects.create(
            template=template,
            reviewer_group=FeedbackTemplateReviewerRule.ReviewerGroup.MANAGER,
            weight=Decimal("100"),
            minimum_reviewers=1,
            maximum_reviewers=1,
            required=True,
        )
        transition_feedback_template(template, "activate", self.owner)
        self.cycle.feedback_template = template
        self.cycle.status = PerformanceCycle.Status.ACTIVE
        self.cycle.save(update_fields=["feedback_template", "status", "updated_at"])
        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.IN_REVIEW,
            score=Decimal("4"),
        )
        with self.assertRaisesMessage(ValidationError, "requires at least 1"):
            transition_performance_review(review, "complete", self.reviewer)
        feedback = PerformanceFeedbackRequest.objects.create(
            review=review,
            reviewer=self.reviewer,
            reviewer_group=PerformanceFeedbackRequest.ReviewerGroup.MANAGER,
            status=PerformanceFeedbackRequest.Status.SUBMITTED,
            score=Decimal("4"),
        )
        transition_performance_review(review, "complete", self.reviewer)
        self.assertEqual(PerformanceReview.objects.get(pk=review.pk).status, PerformanceReview.Status.COMPLETED)
        self.assertEqual(feedback.status, PerformanceFeedbackRequest.Status.SUBMITTED)

    def test_review_completion_snapshots_submitted_360_feedback_summary(self):
        self.cycle.status = PerformanceCycle.Status.ACTIVE
        self.cycle.save(update_fields=["status"])
        PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        second_reviewer = Employee.objects.create(
            company=self.company,
            employee_id="EMP-003",
            name="Second Reviewer",
        )
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.IN_REVIEW,
            score=Decimal("4"),
        )
        PerformanceFeedbackRequest.objects.create(
            review=review,
            reviewer=self.reviewer,
            status=PerformanceFeedbackRequest.Status.SUBMITTED,
            score=Decimal("4"),
            response="Strong collaboration.",
        )
        PerformanceFeedbackRequest.objects.create(
            review=review,
            reviewer=second_reviewer,
            status=PerformanceFeedbackRequest.Status.SUBMITTED,
            score=Decimal("5"),
            response="Excellent collaboration.",
        )
        transition_performance_review(review, "complete", self.reviewer)
        review.refresh_from_db()
        self.assertEqual(review.feedback_score, Decimal("4.50"))
        self.assertEqual(review.feedback_response_count, 2)

    def test_completed_review_publishes_immutable_snapshot(self):
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.COMPLETED,
            score=Decimal("4.25"),
            strengths="Strong ownership.",
            development_plan="Continue mentoring peers.",
        )
        snapshot = PerformanceReviewSnapshot.objects.create(review=review)
        transition_performance_review_snapshot(snapshot, "publish", self.owner)
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.state, PerformanceReviewSnapshot.State.PUBLISHED)
        self.assertEqual(snapshot.score, Decimal("4.25"))
        self.assertEqual(snapshot.payload["competencies"], [])
        with self.assertRaisesMessage(ValidationError, "immutable"):
            snapshot.save()

    def test_review_competency_rating_requires_matching_level_and_locks_completed_review(self):
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
        )
        rating = PerformanceReviewCompetency.objects.create(
            review=review,
            competency=self.competency,
            level=self.competency_level,
        )
        self.assertEqual(rating.competency_id, self.competency.pk)
        review.status = PerformanceReview.Status.COMPLETED
        review.save(update_fields=["status"])
        with self.assertRaisesMessage(ValidationError, "immutable"):
            rating.save()

    def test_360_feedback_request_accept_submit_and_immutability(self):
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
        )
        feedback = PerformanceFeedbackRequest.objects.create(
            review=review,
            reviewer=self.reviewer,
            reviewer_group=PerformanceFeedbackRequest.ReviewerGroup.PEER,
        )
        transition_performance_feedback_request(feedback, "accept", self.reviewer)
        feedback.score = Decimal("4.50")
        feedback.response = "Strong collaboration and ownership."
        feedback.save(update_fields=["score", "response", "updated_at"])
        transition_performance_feedback_request(feedback, "submit", self.reviewer)
        submitted = PerformanceFeedbackRequest.objects.get(pk=feedback.pk)
        self.assertEqual(submitted.status, PerformanceFeedbackRequest.Status.SUBMITTED)
        with self.assertRaisesMessage(ValidationError, "immutable"):
            submitted.full_clean()

    def test_nine_box_calibration_finalizes_and_classifies_result(self):
        framework = CalibrationFramework.objects.create(
            company=self.company,
            code="9BOX-01",
            name="Performance × Competency",
            dimension=CalibrationFramework.Dimension.NINE_BOX,
        )
        transition_calibration_framework(framework, "activate", self.owner)
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.COMPLETED,
            score=Decimal("4"),
        )
        result = CalibrationResult.objects.create(
            framework=framework,
            review=review,
            x_score=Decimal("4.20"),
            y_score=Decimal("4.10"),
        )
        transition_calibration_result(result, "finalize", self.owner)
        result.refresh_from_db()
        self.assertEqual(result.state, CalibrationResult.State.FINALIZED)
        self.assertEqual(result.box_index, 9)
        self.assertEqual(result.box_label, "Box 9")

        self.cycle.status = PerformanceCycle.Status.ACTIVE
        self.cycle.save(update_fields=["status", "updated_at"])
        transition_performance_cycle(self.cycle, "close", self.owner)
        self.assertEqual(PerformanceCycle.objects.get(pk=self.cycle.pk).status, PerformanceCycle.Status.CLOSED)

    def test_calibration_approval_gate_must_be_approved_before_finalize(self):
        framework = CalibrationFramework.objects.create(
            company=self.company,
            code="9BOX-APPROVAL",
            name="Approval Calibration",
            dimension=CalibrationFramework.Dimension.NINE_BOX,
            approval_required=True,
        )
        transition_calibration_framework(framework, "activate", self.owner)
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.COMPLETED,
            score=Decimal("4"),
        )
        result = CalibrationResult.objects.create(
            framework=framework,
            review=review,
            x_score=Decimal("4.20"),
            y_score=Decimal("4.10"),
        )
        with self.assertRaisesMessage(ValidationError, "Approve the calibration result"):
            transition_calibration_result(result, "finalize", self.owner)
        approval = CalibrationApproval.objects.create(result=result)
        transition_calibration_approval(approval, "submit", self.owner)
        transition_calibration_approval(approval, "approve", self.reviewer.user)
        transition_calibration_result(result, "finalize", self.owner)
        result.refresh_from_db()
        self.assertEqual(result.state, CalibrationResult.State.FINALIZED)
        self.assertEqual(CalibrationApproval.objects.get(pk=approval.pk).state, CalibrationApproval.State.APPROVED)

    def test_calibration_derives_axis_scores_from_completed_review(self):
        framework = CalibrationFramework.objects.create(
            company=self.company,
            code="9BOX-DERIVE",
            name="Derived Performance and Competency",
            dimension=CalibrationFramework.Dimension.NINE_BOX,
            x_axis_source=CalibrationFramework.AxisSource.PERFORMANCE,
            y_axis_source=CalibrationFramework.AxisSource.COMPETENCY,
            state=CalibrationFramework.State.ACTIVE,
        )
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            score=Decimal("4.25"),
        )
        PerformanceReviewCompetency.objects.create(
            review=review,
            competency=self.competency,
            level=self.competency_level,
            weight=Decimal("100"),
        )
        review.status = PerformanceReview.Status.COMPLETED
        review.save(update_fields=["status", "updated_at"])
        result = CalibrationResult.objects.create(
            framework=framework,
            review=review,
            x_score=Decimal("0"),
            y_score=Decimal("0"),
        )
        transition_calibration_result(result, "derive-scores", self.owner)
        result.refresh_from_db()
        self.assertEqual(result.x_score, Decimal("4.25"))
        self.assertEqual(result.y_score, Decimal("4.00"))
        self.assertEqual(result.box_label, "Box 9")

    def test_calibration_range_classes_override_equal_box_buckets(self):
        framework = CalibrationFramework.objects.create(
            company=self.company,
            code="9BOX-RANGES",
            name="Custom Calibration Ranges",
            dimension=CalibrationFramework.Dimension.NINE_BOX,
            state=CalibrationFramework.State.ACTIVE,
        )
        for axis in (CalibrationRangeClass.Axis.X, CalibrationRangeClass.Axis.Y):
            CalibrationRangeClass.objects.create(
                framework=framework, axis=axis, sequence=10, name="Low", min_score=Decimal("0"), max_score=Decimal("1.79")
            )
            CalibrationRangeClass.objects.create(
                framework=framework, axis=axis, sequence=20, name="Medium", min_score=Decimal("1.80"), max_score=Decimal("3.49")
            )
            CalibrationRangeClass.objects.create(
                framework=framework, axis=axis, sequence=30, name="High", min_score=Decimal("3.50"), max_score=Decimal("5")
            )
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.COMPLETED,
            score=Decimal("1.80"),
        )
        result = CalibrationResult.objects.create(
            framework=framework,
            review=review,
            x_score=Decimal("1.80"),
            y_score=Decimal("4.20"),
        )
        result.calculate_box()
        self.assertEqual(result.box_index, 8)

    def test_calibration_box_class_supplies_label_and_color(self):
        framework = CalibrationFramework.objects.create(
            company=self.company,
            code="9BOX-LABELS",
            name="Labeled Calibration",
            dimension=CalibrationFramework.Dimension.NINE_BOX,
            state=CalibrationFramework.State.ACTIVE,
        )
        box_class = CalibrationBoxClass.objects.create(
            framework=framework,
            x_index=2,
            y_index=2,
            name="High Potential",
            description="Strong performance and competency.",
            color="#00AA55",
        )
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.COMPLETED,
            score=Decimal("4.5"),
        )
        result = CalibrationResult.objects.create(
            framework=framework,
            review=review,
            x_score=Decimal("4.5"),
            y_score=Decimal("4.5"),
        )
        result.calculate_box()
        self.assertEqual(result.box_label, box_class.name)
        self.assertEqual(result.box_color, box_class.color)

    def test_calibration_adjustment_applies_with_audit_snapshot(self):
        framework = CalibrationFramework.objects.create(
            company=self.company,
            code="9BOX-ADJUST",
            name="Adjustable Calibration",
            dimension=CalibrationFramework.Dimension.NINE_BOX,
            state=CalibrationFramework.State.ACTIVE,
        )
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.COMPLETED,
            score=Decimal("2"),
        )
        result = CalibrationResult.objects.create(
            framework=framework,
            review=review,
            x_score=Decimal("2"),
            y_score=Decimal("2"),
        )
        previous_label = result.box_label
        adjustment = CalibrationAdjustment.objects.create(
            result=result,
            requested_x_score=Decimal("4"),
            requested_y_score=Decimal("4"),
            reason="Calibration panel agreed the initial score understated the evidence.",
        )
        transition_calibration_adjustment(adjustment, "apply", self.owner)
        result.refresh_from_db()
        adjustment.refresh_from_db()
        self.assertEqual(result.x_score, Decimal("4.00"))
        self.assertEqual(result.y_score, Decimal("4.00"))
        self.assertEqual(adjustment.state, CalibrationAdjustment.State.APPLIED)
        self.assertEqual(adjustment.previous_box_label, previous_label)
        transition_calibration_result(result, "finalize", self.owner)
        with self.assertRaisesMessage(ValidationError, "immutable"):
            result.save()

    def test_company_and_participant_contracts_fail_closed(self):
        other_company = Company.objects.create(code="OTHER", name="Other Company")
        other_employee = Employee.objects.create(company=other_company, employee_id="EMP-002", name="Other Employee")
        participant = PerformanceCycleParticipant(cycle=self.cycle, employee=other_employee)
        with self.assertRaisesMessage(ValidationError, "cycle company"):
            participant.full_clean()

    def test_talent_performance_dashboard_is_cycle_scoped(self):
        participant = PerformanceCycleParticipant.objects.create(cycle=self.cycle, employee=self.employee)
        goal = PerformanceGoal.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=participant.employee,
            objective="Improve delivery reliability",
            target=Decimal("100"),
            progress=Decimal("60"),
            status=PerformanceGoal.Status.ACTIVE,
        )
        PerformanceGoalCheckIn.objects.create(
            goal=goal,
            check_in_date=self.cycle.planned_end_date,
            target_value=Decimal("100"),
            updated_value=Decimal("60"),
            confidence_level=Decimal("60"),
            state=PerformanceGoalCheckIn.State.SUBMITTED,
        )
        PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.COMPLETED,
            score=Decimal("4"),
        )

        dashboard = build_talent_performance_dashboard(self.owner, {"cycle": str(self.cycle.pk)})

        self.assertEqual([metric["value"] for metric in dashboard["metrics"][:2]], [1, 1])
        self.assertEqual(dashboard["metrics"][2]["value"], "60.00%")
        self.assertEqual(dashboard["metrics"][3]["value"], 1)
        self.assertEqual(dashboard["health_rows"], [{"label": "At Risk", "total": 1}])

    def test_individual_development_plan_lifecycle_and_action_scope(self):
        plan = IndividualDevelopmentPlan.objects.create(
            company=self.company,
            code="IDP-001",
            name="Leadership readiness plan",
            employee=self.employee,
            manager=self.reviewer,
            source_cycle=self.cycle,
            development_reason=IndividualDevelopmentPlan.DevelopmentReason.COMPETENCY_GAP,
            target_completion_date=timezone.localdate() + timedelta(days=60),
        )
        action = IndividualDevelopmentPlanAction.objects.create(
            plan=plan,
            name="Peer mentoring series",
            owner=self.reviewer,
            due_date=timezone.localdate() + timedelta(days=30),
        )
        transition_individual_development_plan(plan, "submit", self.owner)
        transition_individual_development_plan(plan, "approve", self.owner)
        transition_individual_development_plan(plan, "activate", self.owner)
        plan.refresh_from_db()
        self.assertEqual(plan.status, IndividualDevelopmentPlan.Status.ACTIVE)
        self.assertEqual(action.plan_id, plan.pk)

        invalid = IndividualDevelopmentPlan(
            company=self.company,
            name="x",
            employee=self.employee,
            target_completion_date=timezone.localdate(),
            start_date=timezone.localdate() + timedelta(days=1),
        )
        with self.assertRaisesMessage(ValidationError, "at least 3 characters"):
            invalid.full_clean()

    def test_talent_career_transition_links_review_and_has_decision_lifecycle(self):
        review = PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            score=Decimal("4"),
        )
        transition = TalentCareerTransition.objects.create(
            company=self.company,
            code="MOVE-001",
            name="Leadership transition worksheet",
            employee=self.employee,
            source_cycle=self.cycle,
            source_review=review,
            current_role="Senior Analyst",
            target_role="Team Lead",
            source_performance_score=Decimal("82"),
            readiness_score=Decimal("75"),
            suggested_action=TalentCareerTransition.Action.PROMOTION,
        )
        transition_talent_career_transition(transition, "submit", self.owner)
        transition_talent_career_transition(transition, "approve", self.owner)
        transition_talent_career_transition(transition, "activate", self.owner)
        transition.refresh_from_db()
        self.assertEqual(transition.status, TalentCareerTransition.Status.ACTIVE)
        self.assertEqual(transition.source_review_id, review.pk)

    def test_talent_pool_requires_member_before_activation(self):
        pool = TalentPool.objects.create(
            company=self.company,
            code="POOL-001",
            name="Future leaders",
            owner=self.owner,
            source_cycle=self.cycle,
            pool_type=TalentPool.PoolType.FUTURE_LEADER,
            minimum_readiness_score=Decimal("70"),
        )
        transition_talent_pool(pool, "submit", self.owner)
        transition_talent_pool(pool, "approve", self.owner)
        with self.assertRaisesMessage(ValidationError, "at least one employee"):
            transition_talent_pool(pool, "activate", self.owner)

        member = TalentPoolMember.objects.create(
            pool=pool,
            employee=self.employee,
            status=TalentPoolMember.Status.NOMINATED,
            segment=TalentPoolMember.Segment.STAR,
            nine_box_cell=TalentPoolMember.NineBox.HIGH_HIGH,
            performance_score=Decimal("90"),
            potential_score=Decimal("88"),
            readiness_score=Decimal("75"),
        )
        transition_talent_pool(pool, "activate", self.owner)
        pool.refresh_from_db()
        self.assertEqual(pool.status, TalentPool.Status.ACTIVE)
        self.assertEqual(member.pool_id, pool.pk)

    def test_succession_plan_requires_candidate_before_activation(self):
        plan = SuccessionPlan.objects.create(
            company=self.company,
            code="SUC-001",
            name="Operations lead succession",
            owner=self.owner,
            source_cycle=self.cycle,
            criticality=SuccessionPlan.Criticality.KEY_ROLE,
            strategy=SuccessionPlan.Strategy.INTERNAL_SUCCESSOR,
            vacancy_risk=SuccessionPlan.Risk.HIGH,
        )
        transition_succession_plan(plan, "submit", self.owner)
        transition_succession_plan(plan, "approve", self.owner)
        with self.assertRaisesMessage(ValidationError, "at least one successor candidate"):
            transition_succession_plan(plan, "activate", self.owner)

        candidate = SuccessionCandidate.objects.create(
            plan=plan,
            employee=self.employee,
            candidate_role=SuccessionCandidate.CandidateRole.PRIMARY,
            nomination_status=SuccessionCandidate.NominationStatus.NOMINATED,
            readiness_level=SuccessionCandidate.Readiness.ONE_TO_TWO_YEARS,
            performance_score=Decimal("86"),
            potential_score=Decimal("90"),
            readiness_score=Decimal("72"),
        )
        transition_succession_plan(plan, "activate", self.owner)
        plan.refresh_from_db()
        self.assertEqual(plan.status, SuccessionPlan.Status.ACTIVE)
        self.assertEqual(candidate.plan_id, plan.pk)

    def test_growth_dashboard_aggregates_idp_pool_and_succession_surfaces(self):
        plan = IndividualDevelopmentPlan.objects.create(
            company=self.company,
            name="Growth plan",
            employee=self.employee,
            status=IndividualDevelopmentPlan.Status.ACTIVE,
            progress_percentage=Decimal("40"),
        )
        IndividualDevelopmentPlanAction.objects.create(plan=plan, name="Leadership coaching")
        pool = TalentPool.objects.create(
            company=self.company,
            name="High potential pool",
            status=TalentPool.Status.ACTIVE,
        )
        TalentPoolMember.objects.create(pool=pool, employee=self.employee)
        succession = SuccessionPlan.objects.create(
            company=self.company,
            name="Critical role coverage",
            status=SuccessionPlan.Status.ACTIVE,
            vacancy_risk=SuccessionPlan.Risk.HIGH,
        )
        SuccessionCandidate.objects.create(
            plan=succession,
            employee=self.employee,
            readiness_level=SuccessionCandidate.Readiness.READY_NOW,
        )

        dashboard = build_talent_growth_dashboard(self.owner)

        self.assertEqual([metric["value"] for metric in dashboard["metrics"][:5]], [1, 1, 1, 1, 1])
        self.assertEqual(dashboard["metrics"][5]["value"], "40.00%")

    def test_manager_workspace_dashboard_is_cycle_and_manager_scoped(self):
        manager = Employee.objects.create(
            company=self.company,
            employee_id="EMP-MANAGER",
            name="Team Manager",
        )
        self.employee.supervisor = manager
        self.employee.save(update_fields=["supervisor", "updated_at"])
        PerformanceCycleParticipant.objects.create(
            cycle=self.cycle,
            employee=self.employee,
            manager=manager,
        )
        goal = PerformanceGoal.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            objective="Deliver team outcome",
            target=Decimal("100"),
            progress=Decimal("70"),
            status=PerformanceGoal.Status.ACTIVE,
        )
        PerformanceGoalCheckIn.objects.create(
            goal=goal,
            check_in_date=self.cycle.planned_end_date,
            updated_value=Decimal("70"),
            target_value=Decimal("100"),
            state=PerformanceGoalCheckIn.State.SUBMITTED,
        )
        PerformanceReview.objects.create(
            company=self.company,
            cycle=self.cycle,
            employee=self.employee,
            reviewer=self.reviewer,
            status=PerformanceReview.Status.IN_REVIEW,
        )

        dashboard = build_talent_manager_workspace_dashboard(
            self.owner,
            {"cycle": str(self.cycle.pk), "manager": str(manager.pk)},
        )

        self.assertEqual([metric["value"] for metric in dashboard["metrics"]], [1, 1, "70.00%", 1])
        self.assertEqual(dashboard["team_rows"][0]["employee_id"], self.employee.employee_id)
        self.assertEqual(dashboard["health_rows"], [{"label": "On Track", "total": 1}])

    def test_talent_kpi_import_batches_create_and_update(self):
        TalentKPI.objects.create(
            company=self.company,
            code="IMPORT-EXISTING",
            name="Old KPI name",
        )
        payload = {
            "kind": "kpi",
            "company_id": self.company.pk,
            "rows": [
                {
                    "code": "IMPORT-EXISTING",
                    "name": "Updated KPI name",
                    "description": "Updated from workbook",
                    "level": TalentKPI.Level.TEAM,
                    "unit": "%",
                    "lower_bound": "0.00",
                    "upper_bound": "100.00",
                    "performance_direction": TalentKPI.Direction.HIGHER,
                    "scoring_method": TalentKPI.ScoringMethod.MIN_MAX,
                    "computation_mode": TalentKPI.ComputationMode.MANUAL,
                    "computation_field": TalentKPI.ComputationField.PROGRESS,
                    "active": True,
                },
                {
                    "code": "IMPORT-NEW",
                    "name": "New KPI",
                    "description": "Created from workbook",
                    "level": TalentKPI.Level.INDIVIDUAL,
                    "unit": "%",
                    "lower_bound": None,
                    "upper_bound": None,
                    "performance_direction": TalentKPI.Direction.HIGHER,
                    "scoring_method": TalentKPI.ScoringMethod.MIN_MAX,
                    "computation_mode": TalentKPI.ComputationMode.MANUAL,
                    "computation_field": TalentKPI.ComputationField.PROGRESS,
                    "active": True,
                },
            ],
        }

        result = apply_talent_import(self.company, payload)

        self.assertEqual(result, {"created": 1, "updated": 1, "total": 2})
        self.assertEqual(TalentKPI.objects.get(company=self.company, code="IMPORT-EXISTING").name, "Updated KPI name")
        self.assertTrue(TalentKPI.objects.filter(company=self.company, code="IMPORT-NEW").exists())

    def test_downloaded_kpi_template_accepts_a_filled_row(self):
        response = rows_xlsx_response(
            "talent-kpi-import-template",
            [
                list(IMPORT_CONFIG["kpi"]["headers"]),
                [
                    "ROUNDTRIP-KPI",
                    "Roundtrip KPI",
                    "Filled after downloading the template",
                    TalentKPI.Level.INDIVIDUAL,
                    "%",
                    "0",
                    "100",
                    TalentKPI.Direction.HIGHER,
                    TalentKPI.ScoringMethod.MIN_MAX,
                    TalentKPI.ComputationMode.MANUAL,
                    TalentKPI.ComputationField.PROGRESS,
                    "true",
                ],
            ],
            sheet_name="Talent Import",
        )

        payload = validate_talent_import(self.company, "kpi", response.content)

        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["create_count"], 1)
        self.assertEqual(payload["rows"][0]["code"], "ROUNDTRIP-KPI")

    def test_filled_example_template_contains_a_valid_demo_kpi(self):
        rows = talent_import_template_rows(self.company, "kpi", include_example=True)

        self.assertEqual(rows[1][0], "KPI-IMPORT-DEMO")
        payload = validate_talent_import(
            self.company,
            "kpi",
            rows_xlsx_response("talent-kpi-example", rows, sheet_name="Talent Import").content,
        )
        self.assertEqual(payload["rows"][0]["code"], "KPI-IMPORT-DEMO")

    def test_entity_config_exposes_addon_owned_records_and_actions(self):
        self.assertEqual(
            set(ENTITY_CONFIG),
            {
                "performance-cycles",
                "performance-cycle-participants",
                "performance-cycle-phases",
                "performance-cycle-phase-reviewers",
                "performance-kpis",
                "performance-kpi-scoring-classes",
                "performance-kpi-templates",
                "performance-kpi-template-lines",
                "performance-kpi-job-template-assignments",
                "competency-categories",
                "competencies",
                "competency-levels",
                "competency-templates",
                "competency-template-lines",
                "performance-competency-job-template-assignments",
                "performance-rating-scales",
                "performance-rating-bands",
                "performance-goals",
                "performance-goal-check-ins",
                "performance-reviews",
                "performance-review-phases",
                "performance-review-competencies",
                "performance-review-kpis",
                "performance-review-snapshots",
                "individual-development-plans",
                "individual-development-plan-actions",
                "talent-career-transitions",
                "talent-pools",
                "talent-pool-members",
                "succession-plans",
                "succession-candidates",
                "performance-feedback-requests",
                "feedback-questions",
                "performance-feedback-answers",
                "feedback-templates",
                "feedback-template-sections",
                "feedback-template-reviewer-rules",
                "feedback-template-lines",
                "calibration-frameworks",
                "calibration-range-classes",
                "calibration-box-classes",
                "calibration-adjustments",
                "calibration-approvals",
                "calibration-results",
            },
        )
        self.assertEqual(ENTITY_CONFIG["performance-cycles"]["workflow"]["submit"]["to"], "manager_review")
        self.assertEqual(ENTITY_CONFIG["performance-reviews"]["workflow"]["complete"]["to"], "completed")
        self.assertEqual(ENTITY_CONFIG["performance-reviews"]["workflow"]["apply-template"]["to"], "draft")
        self.assertEqual(ENTITY_CONFIG["calibration-results"]["workflow"]["derive-scores"]["to"], "draft")
