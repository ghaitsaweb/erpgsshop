from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Company, Employee
from modules.hr.models import JobPosition

from .models import (
    Competency,
    CompetencyCategory,
    CompetencyLevel,
    CompetencyTemplate,
    CompetencyTemplateLine,
    PerformanceCycle,
    PerformanceCycleParticipant,
    PerformanceReview,
    PerformanceReviewCompetency,
    PerformanceReviewKPI,
    PerformanceReviewSnapshot,
    TalentCompetencyJobTemplateAssignment,
    TalentKPI,
    TalentKPIJobTemplateAssignment,
    TalentKPITemplate,
    TalentKPITemplateLine,
)
from .transitions import transition_performance_review, transition_performance_review_snapshot


class JobPositionReviewIntegrationTests(TestCase):
    def test_published_snapshot_captures_kpi_score_and_lines(self):
        company = Company.objects.create(code="KPI-SNAPSHOT-COMPANY", name="KPI Snapshot Company")
        owner = get_user_model().objects.create_user(username="kpi-snapshot-owner", password="test")
        employee = Employee.objects.create(company=company, employee_id="EMP-001", name="Review Employee")
        reviewer = Employee.objects.create(company=company, employee_id="EMP-002", name="Reviewer")
        kpi = TalentKPI.objects.create(company=company, code="SNAPSHOT-KPI", name="Snapshot KPI")
        cycle = PerformanceCycle.objects.create(
            company=company,
            code="CYCLE-001",
            name="Annual Review",
            owner=owner,
            planned_start_date=date(2026, 1, 1),
            planned_end_date=date(2026, 12, 31),
        )
        PerformanceCycleParticipant.objects.create(cycle=cycle, employee=employee)
        review = PerformanceReview.objects.create(
            company=company,
            cycle=cycle,
            employee=employee,
            reviewer=reviewer,
            score=Decimal("3.75"),
        )
        PerformanceReviewKPI.objects.create(
            review=review,
            kpi=kpi,
            lower_bound=Decimal("0"),
            upper_bound=Decimal("100"),
            adjusted_target=Decimal("100"),
            weight=Decimal("100"),
            current_value=Decimal("75"),
        )
        review.status = PerformanceReview.Status.COMPLETED
        review.save(update_fields=["status", "updated_at"])
        snapshot = PerformanceReviewSnapshot.objects.create(review=review)

        transition_performance_review_snapshot(snapshot, "publish", owner)
        snapshot.refresh_from_db()

        self.assertEqual(snapshot.kpi_score, Decimal("3.75"))
        self.assertEqual(snapshot.payload["kpis"][0]["kpi"], "Snapshot KPI")
        self.assertEqual(snapshot.payload["kpis"][0]["progress"], "75.00")

    def test_kpi_progress_and_completion_score_use_actual_value_when_competency_is_absent(self):
        company = Company.objects.create(code="KPI-SCORE-COMPANY", name="KPI Score Company")
        owner = get_user_model().objects.create_user(username="kpi-score-owner", password="test")
        employee = Employee.objects.create(company=company, employee_id="EMP-001", name="Review Employee")
        reviewer = Employee.objects.create(company=company, employee_id="EMP-002", name="Reviewer")
        kpi = TalentKPI.objects.create(
            company=company,
            code="SCORE-KPI",
            name="Score KPI",
            lower_bound=Decimal("0"),
            upper_bound=Decimal("100"),
        )
        cycle = PerformanceCycle.objects.create(
            company=company,
            code="CYCLE-001",
            name="Annual Review",
            owner=owner,
            status=PerformanceCycle.Status.ACTIVE,
            planned_start_date=date(2026, 1, 1),
            planned_end_date=date(2026, 12, 31),
        )
        PerformanceCycleParticipant.objects.create(cycle=cycle, employee=employee)
        review = PerformanceReview.objects.create(
            company=company,
            cycle=cycle,
            employee=employee,
            reviewer=reviewer,
            status=PerformanceReview.Status.IN_REVIEW,
        )
        rating = PerformanceReviewKPI.objects.create(
            review=review,
            kpi=kpi,
            lower_bound=Decimal("0"),
            upper_bound=Decimal("100"),
            adjusted_target=Decimal("100"),
            weight=Decimal("100"),
            current_value=Decimal("75"),
        )

        self.assertEqual(rating.calculate_progress(), Decimal("75.00"))
        self.assertEqual(rating.calculate_weighted_score(), Decimal("75.00"))
        transition_performance_review(review, "complete", reviewer)
        review.refresh_from_db()
        self.assertEqual(review.score, Decimal("3.75"))
        self.assertEqual(review.status, PerformanceReview.Status.COMPLETED)

    def test_job_position_kpi_template_seeds_review_lines_without_duplicates(self):
        company = Company.objects.create(code="KPI-REVIEW-COMPANY", name="KPI Review Company")
        owner = get_user_model().objects.create_user(username="kpi-review-owner", password="test")
        position = JobPosition.objects.create(company=company, code="POS-001", name="Service Associate")
        kpi = TalentKPI.objects.create(
            company=company,
            code="SERVICE-SLA",
            name="Service SLA",
            unit="percent",
            lower_bound=Decimal("0"),
            upper_bound=Decimal("100"),
        )
        template = TalentKPITemplate.objects.create(
            company=company,
            code="KPI-POS-001",
            name="Service KPI Template",
        )
        line = TalentKPITemplateLine.objects.create(
            template=template,
            kpi=kpi,
            sequence=10,
            weight=Decimal("100"),
            kpi_target=Decimal("100"),
        )
        TalentKPIJobTemplateAssignment.objects.create(
            company=company,
            job_position=position,
            template=template,
        )
        employee = Employee.objects.create(
            company=company, employee_id="EMP-001", name="Review Employee", job_position=position
        )
        reviewer = Employee.objects.create(company=company, employee_id="EMP-002", name="Reviewer")
        cycle = PerformanceCycle.objects.create(
            company=company,
            code="CYCLE-001",
            name="Annual Review",
            owner=owner,
            planned_start_date=date(2026, 1, 1),
            planned_end_date=date(2026, 12, 31),
        )
        PerformanceCycleParticipant.objects.create(cycle=cycle, employee=employee)
        review = PerformanceReview.objects.create(
            company=company, cycle=cycle, employee=employee, reviewer=reviewer
        )

        self.assertEqual(review.apply_kpi_template(), 1)
        self.assertEqual(review.apply_kpi_template(), 0)
        rating = PerformanceReviewKPI.objects.get(review=review)
        self.assertEqual(rating.kpi_id, kpi.pk)
        self.assertEqual(rating.template_line_id, line.pk)
        self.assertEqual(rating.baseline_target, Decimal("100"))
        self.assertEqual(rating.weight, Decimal("100"))

    def test_job_position_competency_template_seeds_review_when_cycle_has_none(self):
        company = Company.objects.create(code="REVIEW-COMPANY", name="Review Company")
        owner = get_user_model().objects.create_user(username="review-owner", password="test")
        position = JobPosition.objects.create(company=company, code="POS-001", name="Service Associate")
        category = CompetencyCategory.objects.create(company=company, code="CORE", name="Core")
        competency = Competency.objects.create(
            company=company,
            category=category,
            code="COLLAB",
            name="Collaboration",
        )
        level = CompetencyLevel.objects.create(
            competency=competency,
            sequence=1,
            name="Strong",
            minimum_score=Decimal("4"),
            description="Consistently collaborates.",
        )
        template = CompetencyTemplate.objects.create(
            company=company,
            code="COMP-POS-001",
            name="Service Competencies",
        )
        CompetencyTemplateLine.objects.create(
            template=template,
            competency=competency,
            target_level=level,
            weight=Decimal("100"),
        )
        template.state = CompetencyTemplate.State.ACTIVE
        template.save(update_fields=["state", "updated_at"])
        TalentCompetencyJobTemplateAssignment.objects.create(
            company=company,
            job_position=position,
            template=template,
        )
        employee = Employee.objects.create(
            company=company,
            employee_id="EMP-001",
            name="Review Employee",
            job_position=position,
        )
        reviewer = Employee.objects.create(company=company, employee_id="EMP-002", name="Reviewer")
        cycle = PerformanceCycle.objects.create(
            company=company,
            code="CYCLE-001",
            name="Annual Review",
            owner=owner,
            planned_start_date=date(2026, 1, 1),
            planned_end_date=date(2026, 12, 31),
        )
        PerformanceCycleParticipant.objects.create(cycle=cycle, employee=employee)
        review = PerformanceReview.objects.create(
            company=company,
            cycle=cycle,
            employee=employee,
            reviewer=reviewer,
        )

        self.assertEqual(review.apply_competency_template(), 1)
        rating = PerformanceReviewCompetency.objects.get(review=review)
        self.assertEqual(rating.competency_id, competency.pk)
        self.assertEqual(rating.level_id, level.pk)
        self.assertEqual(rating.weight, Decimal("100"))

    def test_cycle_competency_template_remains_explicit_precedence(self):
        company = Company.objects.create(code="REVIEW-COMPANY", name="Review Company")
        owner = get_user_model().objects.create_user(username="review-owner", password="test")
        position = JobPosition.objects.create(company=company, code="POS-001", name="Service Associate")
        category = CompetencyCategory.objects.create(company=company, code="CORE", name="Core")
        position_competency = Competency.objects.create(
            company=company, category=category, code="POSITION", name="Position Competency"
        )
        cycle_competency = Competency.objects.create(
            company=company, category=category, code="CYCLE", name="Cycle Competency"
        )
        position_level = CompetencyLevel.objects.create(
            competency=position_competency, sequence=1, name="Strong", description="Position level."
        )
        cycle_level = CompetencyLevel.objects.create(
            competency=cycle_competency, sequence=1, name="Strong", description="Cycle level."
        )

        def active_template(code, competency, level):
            template = CompetencyTemplate.objects.create(company=company, code=code, name=code)
            CompetencyTemplateLine.objects.create(
                template=template, competency=competency, target_level=level, weight=Decimal("100")
            )
            template.state = CompetencyTemplate.State.ACTIVE
            template.save(update_fields=["state", "updated_at"])
            return template

        position_template = active_template("COMP-POS", position_competency, position_level)
        cycle_template = active_template("COMP-CYCLE", cycle_competency, cycle_level)
        TalentCompetencyJobTemplateAssignment.objects.create(
            company=company, job_position=position, template=position_template
        )
        employee = Employee.objects.create(
            company=company, employee_id="EMP-001", name="Review Employee", job_position=position
        )
        reviewer = Employee.objects.create(company=company, employee_id="EMP-002", name="Reviewer")
        cycle = PerformanceCycle.objects.create(
            company=company,
            code="CYCLE-001",
            name="Annual Review",
            owner=owner,
            competency_template=cycle_template,
            planned_start_date=date(2026, 1, 1),
            planned_end_date=date(2026, 12, 31),
        )
        PerformanceCycleParticipant.objects.create(cycle=cycle, employee=employee)
        review = PerformanceReview.objects.create(
            company=company, cycle=cycle, employee=employee, reviewer=reviewer
        )

        self.assertEqual(review.apply_competency_template(), 1)
        self.assertTrue(PerformanceReviewCompetency.objects.filter(review=review, competency=cycle_competency).exists())
        self.assertFalse(PerformanceReviewCompetency.objects.filter(review=review, competency=position_competency).exists())
