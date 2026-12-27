from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Company

from .models import (
    Candidate,
    Department,
    JobPosition,
    RecruitmentApplication,
    RecruitmentInterview,
    RecruitmentInterviewEvaluation,
    RecruitmentInterviewEvaluationLine,
    RecruitmentInterviewPanel,
    RecruitmentInterviewPanelMember,
    RecruitmentScorecardCriterion,
    RecruitmentScorecardTemplate,
)
from .recruitment import (
    transition_interview_evaluation,
    transition_interview_panel,
    transition_scorecard_template,
)


class RecruitmentInterviewScorecardTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="panel-chair", password="test-password-123")
        self.company = Company.objects.create(code="PANEL", name="Panel Company")
        department = Department.objects.create(company=self.company, code="ENG", name="Engineering")
        position = JobPosition.objects.create(company=self.company, department=department, code="ENG-1", name="Engineer")
        candidate = Candidate.objects.create(
            company=self.company,
            job_title=position.name,
            name="Panel Candidate",
            email="panel-candidate@example.test",
        )
        self.application = RecruitmentApplication.objects.create(
            company=self.company,
            candidate=candidate,
            job_position=position,
            status=RecruitmentApplication.Status.INTERVIEW,
        )
        self.interview = RecruitmentInterview.objects.create(
            company=self.company,
            application=self.application,
            interviewer=self.user,
            scheduled_start=timezone.now() + timedelta(hours=1),
            scheduled_end=timezone.now() + timedelta(hours=2),
        )
        self.template = RecruitmentScorecardTemplate.objects.create(
            company=self.company,
            code="ENG-TECH",
            name="Engineering Interview",
        )
        RecruitmentScorecardCriterion.objects.create(
            company=self.company,
            template=self.template,
            label="Technical depth",
            weight=60,
            rubric="Explains and applies the technical fundamentals.",
        )
        RecruitmentScorecardCriterion.objects.create(
            company=self.company,
            template=self.template,
            label="Communication",
            weight=40,
            rubric="Explains trade-offs clearly.",
        )
        transition_scorecard_template(self.template, "publish", self.user)
        self.template.refresh_from_db()

    def _panel_with_evaluation(self):
        panel = RecruitmentInterviewPanel.objects.create(
            company=self.company,
            application=self.application,
            interview=self.interview,
            template=self.template,
            name="Engineering round 1",
            panel_chair=self.user,
        )
        member = RecruitmentInterviewPanelMember.objects.create(
            company=self.company,
            panel=panel,
            interviewer=self.user,
        )
        evaluation = RecruitmentInterviewEvaluation.objects.create(
            company=self.company,
            panel=panel,
            member=member,
            recommendation=RecruitmentInterviewEvaluation.Recommendation.HIRE,
        )
        return panel, member, evaluation

    def test_panel_snapshots_published_criteria_and_requires_complete_submission(self):
        panel, _member, evaluation = self._panel_with_evaluation()
        self.assertEqual(panel.criteria.count(), 2)
        with self.assertRaises(ValidationError):
            transition_interview_evaluation(evaluation, "submit", self.user)

        for criterion in panel.criteria.all():
            RecruitmentInterviewEvaluationLine.objects.create(
                company=self.company,
                evaluation=evaluation,
                criterion=criterion,
                score=4,
            )
        transition_interview_evaluation(evaluation, "submit", self.user)
        panel.refresh_from_db()
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, RecruitmentInterviewEvaluation.Status.SUBMITTED)
        self.assertEqual(panel.status, RecruitmentInterviewPanel.Status.READY_FOR_REVIEW)
        self.assertEqual(str(evaluation.weighted_score()), "4.00")

    def test_finalized_panel_and_submitted_evaluation_are_immutable(self):
        panel, _member, evaluation = self._panel_with_evaluation()
        for criterion in panel.criteria.all():
            RecruitmentInterviewEvaluationLine.objects.create(
                company=self.company,
                evaluation=evaluation,
                criterion=criterion,
                score=5,
            )
        transition_interview_evaluation(evaluation, "submit", self.user)
        transition_interview_panel(panel, "finalize", self.user)
        panel.refresh_from_db()
        self.assertEqual(panel.status, RecruitmentInterviewPanel.Status.FINALIZED)
        evaluation.overall_note = "Changed after submit"
        with self.assertRaises(ValidationError):
            evaluation.save(update_fields=["overall_note", "updated_at"])
