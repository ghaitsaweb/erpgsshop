from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company

from .models import RecruitmentScorecardCriterion, RecruitmentScorecardTemplate
from .recruitment import transition_scorecard_template


class RecruitmentScorecardTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="scorecard-manager", password="test-password-123")
        self.company = Company.objects.create(code="SCORE", name="Scorecard Company")
        self.template = RecruitmentScorecardTemplate.objects.create(
            company=self.company,
            code="TECH-INTERVIEW",
            name="Technical Interview",
        )

    def test_publish_requires_rubric_and_weighted_criteria(self):
        RecruitmentScorecardCriterion.objects.create(
            company=self.company,
            template=self.template,
            label="Technical depth",
            weight=60,
            rubric="",
        )
        with self.assertRaises(ValidationError):
            transition_scorecard_template(self.template, "publish", self.user)

        first = self.template.criteria.get()
        first.rubric = "Can explain and apply the core concepts."
        first.save(update_fields=["rubric", "updated_at"])

        RecruitmentScorecardCriterion.objects.create(
            company=self.company,
            template=self.template,
            label="Communication",
            weight=40,
            rubric="Explains trade-offs clearly.",
        )
        transition_scorecard_template(self.template, "publish", self.user)
        self.template.refresh_from_db()
        self.assertEqual(self.template.status, RecruitmentScorecardTemplate.Status.ACTIVE)

    def test_published_scorecard_and_criteria_are_frozen(self):
        RecruitmentScorecardCriterion.objects.create(
            company=self.company,
            template=self.template,
            label="Communication",
            weight=100,
            rubric="Explains trade-offs clearly.",
        )
        transition_scorecard_template(self.template, "publish", self.user)
        self.template.refresh_from_db()

        self.template.name = "Changed after publish"
        with self.assertRaises(ValidationError):
            self.template.save(update_fields=["name", "updated_at"])

        criterion = self.template.criteria.get()
        criterion.label = "Changed after publish"
        with self.assertRaises(ValidationError):
            criterion.save(update_fields=["label", "updated_at"])

    def test_active_scorecard_can_be_archived_but_not_republished(self):
        RecruitmentScorecardCriterion.objects.create(
            company=self.company,
            template=self.template,
            label="Communication",
            weight=100,
            rubric="Explains trade-offs clearly.",
        )
        transition_scorecard_template(self.template, "publish", self.user)
        transition_scorecard_template(self.template, "archive", self.user)
        self.template.refresh_from_db()
        self.assertEqual(self.template.status, RecruitmentScorecardTemplate.Status.ARCHIVED)
        with self.assertRaises(ValidationError):
            transition_scorecard_template(self.template, "publish", self.user)
