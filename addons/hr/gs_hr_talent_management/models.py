from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Avg, Count, Sum
from django.utils import timezone

from core.models import Company, Employee, TimeStampedModel


PERFORMANCE_ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024


def validate_performance_attachment(value):
    if value and getattr(value, "size", 0) > PERFORMANCE_ATTACHMENT_MAX_BYTES:
        raise ValidationError("Performance evidence attachments must be 10 MB or smaller.")


class TalentKPI(TimeStampedModel):
    """Company-scoped KPI definition used by measurable performance goals."""

    class Level(models.TextChoices):
        COMPANY = "company", "Company"
        TEAM = "team", "Team"
        INDIVIDUAL = "individual", "Individual"

    class Direction(models.TextChoices):
        HIGHER = "higher", "The Higher the Better"
        LOWER = "lower", "The Lower the Better"

    class ScoringMethod(models.TextChoices):
        MIN_MAX = "min_max", "Min-Max"
        LIKERT = "likert", "Likert/Class Scaling"

    class ComputationMode(models.TextChoices):
        MANUAL = "manual", "Recorded Manually"
        COUNT = "count", "Automatic: Number of Goals"
        SUM = "sum", "Automatic: Sum of Goal Values"

    class ComputationField(models.TextChoices):
        TARGET = "target", "Goal Target"
        PROGRESS = "progress", "Goal Progress"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_kpis")
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    level = models.CharField(max_length=16, choices=Level.choices, default=Level.TEAM)
    unit = models.CharField(max_length=50, default="%")
    lower_bound = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    upper_bound = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    performance_direction = models.CharField(
        max_length=8,
        choices=Direction.choices,
        default=Direction.HIGHER,
    )
    scoring_method = models.CharField(max_length=16, choices=ScoringMethod.choices, default=ScoringMethod.MIN_MAX)
    computation_mode = models.CharField(max_length=16, choices=ComputationMode.choices, default=ComputationMode.MANUAL)
    computation_field = models.CharField(
        max_length=16,
        choices=ComputationField.choices,
        default=ComputationField.PROGRESS,
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_talent_kpi_code"),
        ]

    def clean(self):
        super().clean()
        if self.lower_bound is not None and self.upper_bound is not None and self.lower_bound >= self.upper_bound:
            raise ValidationError({"upper_bound": "The KPI upper bound must be greater than its lower bound."})
        if self.computation_mode != self.ComputationMode.SUM and self.computation_field != self.ComputationField.PROGRESS:
            raise ValidationError({"computation_field": "Only sum KPIs can select a goal value field."})

    def calculate_value(self, cycle, employee=None):
        if cycle is None:
            raise ValidationError("A performance cycle is required for automatic KPI computation.")
        goals = self.performance_goals.filter(
            cycle=cycle,
            status__in=[PerformanceGoal.Status.ACTIVE, PerformanceGoal.Status.COMPLETED],
        )
        if employee is not None:
            goals = goals.filter(employee=employee)
        if self.computation_mode == self.ComputationMode.COUNT:
            return Decimal(goals.count())
        if self.computation_mode != self.ComputationMode.SUM:
            return None
        result = goals.aggregate(total=Sum(self.computation_field))["total"]
        return result or Decimal("0")

    def __str__(self):
        return f"[{self.code}] {self.name}"


class TalentKPIScoringClass(TimeStampedModel):
    """Named classes used when a KPI uses Likert/class scoring."""

    kpi = models.ForeignKey(TalentKPI, on_delete=models.CASCADE, related_name="scoring_classes")
    sequence = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=255)
    description = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["kpi_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["kpi", "sequence"], name="unique_talent_kpi_scoring_class_sequence"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.kpi_id and self.kpi.scoring_method != TalentKPI.ScoringMethod.LIKERT:
            errors["kpi"] = "Scoring classes can only be added to a Likert KPI."
        if not self.name.strip():
            errors["name"] = "The scoring class name is required."
        if not self.description.strip():
            errors["description"] = "The scoring class description is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.kpi.code} · {self.name}"


class TalentKPITemplate(TimeStampedModel):
    """Company-scoped KPI matrix mirroring the HMX KPI Template owner."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_kpi_templates")
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    level = models.CharField(max_length=16, choices=TalentKPI.Level.choices, default=TalentKPI.Level.TEAM)
    scoring_method = models.CharField(
        max_length=16,
        choices=TalentKPI.ScoringMethod.choices,
        default=TalentKPI.ScoringMethod.MIN_MAX,
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_talent_kpi_template_code"),
        ]

    @property
    def weighted_total(self):
        return self.lines.filter(active=True).aggregate(total=Sum("weight"))["total"] or 0

    def clean(self):
        super().clean()
        if self.active and self.scoring_method not in dict(TalentKPI.ScoringMethod.choices):
            raise ValidationError({"scoring_method": "Select a valid KPI template scoring method."})

    def __str__(self):
        return f"[{self.code}] {self.name}"


class TalentKPITemplateLine(TimeStampedModel):
    """One KPI definition and target inside a reusable KPI template."""

    template = models.ForeignKey(TalentKPITemplate, on_delete=models.CASCADE, related_name="lines")
    kpi = models.ForeignKey(TalentKPI, on_delete=models.PROTECT, related_name="template_lines")
    target_level = models.ForeignKey(
        TalentKPIScoringClass,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="kpi_template_target_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    weight = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    kpi_target = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    description = models.TextField(blank=True)
    line_description = models.TextField(blank=True)
    mandatory_attachment = models.BooleanField(default=False)
    hint = models.CharField(max_length=255, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["template_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["template", "kpi"], name="unique_talent_kpi_template_line"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.template_id and self.kpi_id:
            if self.template.company_id != self.kpi.company_id:
                errors["kpi"] = "The KPI must belong to the template company."
            if self.template.level != self.kpi.level:
                errors["kpi"] = "The KPI level must match the template level."
            if self.template.scoring_method != self.kpi.scoring_method:
                errors["kpi"] = "The KPI scoring method must match the template."
        if self.target_level_id:
            if self.target_level.kpi_id != self.kpi_id:
                errors["target_level"] = "The target level must belong to the selected KPI."
            if self.kpi.scoring_method != TalentKPI.ScoringMethod.LIKERT:
                errors["target_level"] = "A target level is only valid for a Likert KPI."
        if self.kpi_id and self.kpi.scoring_method == TalentKPI.ScoringMethod.LIKERT and not self.target_level_id:
            errors["target_level"] = "A target level is required for a Likert KPI template line."
        if self.weight < 0:
            errors["weight"] = "Weight must not be negative."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.template.code} · {self.kpi.code}"


class TalentKPIJobTemplateAssignment(TimeStampedModel):
    """Add-on-owned KPI template selection for a GS HR job position."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_kpi_job_assignments")
    job_position = models.ForeignKey(
        "gsshop_hr.JobPosition",
        on_delete=models.PROTECT,
        related_name="talent_kpi_template_assignments",
    )
    template = models.ForeignKey(
        TalentKPITemplate,
        on_delete=models.PROTECT,
        related_name="job_position_assignments",
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["job_position__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "job_position"], name="unique_talent_kpi_job_assignment"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.job_position_id and self.company_id and self.job_position.company_id != self.company_id:
            errors["job_position"] = "The job position must belong to the assignment company."
        if self.template_id and self.company_id and self.template.company_id != self.company_id:
            errors["template"] = "The KPI template must belong to the assignment company."
        if self.template_id and not self.template.active:
            errors["template"] = "Only an active KPI template can be assigned to a job position."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.job_position.name} · {self.template.code}"


class TalentCompetencyJobTemplateAssignment(TimeStampedModel):
    """Add-on-owned competency template selection for a GS HR job position."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_competency_job_assignments")
    job_position = models.ForeignKey(
        "gsshop_hr.JobPosition",
        on_delete=models.PROTECT,
        related_name="talent_competency_template_assignments",
    )
    template = models.ForeignKey(
        "CompetencyTemplate",
        on_delete=models.PROTECT,
        related_name="job_position_assignments",
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["job_position__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "job_position"], name="unique_talent_competency_job_assignment"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.job_position_id and self.company_id and self.job_position.company_id != self.company_id:
            errors["job_position"] = "The job position must belong to the assignment company."
        if self.template_id and self.company_id and self.template.company_id != self.company_id:
            errors["template"] = "The competency template must belong to the assignment company."
        if self.template_id and (self.template.state != CompetencyTemplate.State.ACTIVE or not self.template.active):
            errors["template"] = "Only an active competency template can be assigned to a job position."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.job_position.name} · {self.template.code}"


class CompetencyCategory(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_competency_categories")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_talent_competency_category_code"),
        ]

    def __str__(self):
        return f"[{self.code}] {self.name}"


class Competency(TimeStampedModel):
    class ScoringMethod(models.TextChoices):
        MIN_MAX = "min_max", "Min-Max"
        LIKERT = "likert", "Likert/Class Scaling"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_competencies")
    category = models.ForeignKey(CompetencyCategory, on_delete=models.PROTECT, related_name="competencies")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    scoring_method = models.CharField(max_length=16, choices=ScoringMethod.choices, default=ScoringMethod.MIN_MAX)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_talent_competency_code"),
        ]

    def clean(self):
        super().clean()
        if self.category_id and self.company_id and self.category.company_id != self.company_id:
            raise ValidationError({"category": "The competency category must belong to the competency company."})

    def __str__(self):
        return f"[{self.code}] {self.name}"


class CompetencyLevel(TimeStampedModel):
    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name="levels")
    sequence = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=255)
    minimum_score = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True)
    description = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["competency_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["competency", "sequence"], name="unique_talent_competency_level_sequence"),
        ]

    def clean(self):
        super().clean()
        if self.minimum_score is not None and not 0 <= self.minimum_score <= 5:
            raise ValidationError({"minimum_score": "The competency level score must be between 0 and 5."})

    def __str__(self):
        return f"{self.competency.code} · {self.name}"


class PerformanceRatingScale(TimeStampedModel):
    """Reusable score range definition for talent evaluation surfaces."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="performance_rating_scales")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    maximum_score = models.DecimalField(max_digits=6, decimal_places=2, default=5)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_performance_rating_scale_code"),
        ]

    def clean(self):
        super().clean()
        if self.maximum_score <= 0:
            raise ValidationError({"maximum_score": "The rating scale maximum must be greater than zero."})

    def resolve_band(self, score):
        if score is None:
            return None
        return self.bands.filter(
            min_score__lte=score,
            max_score__gte=score,
        ).order_by("sequence", "pk").first()

    def __str__(self):
        return f"[{self.code}] {self.name}"


class PerformanceRatingBand(TimeStampedModel):
    scale = models.ForeignKey(PerformanceRatingScale, on_delete=models.CASCADE, related_name="bands")
    sequence = models.PositiveIntegerField(default=10)
    name = models.CharField(max_length=120)
    min_score = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    max_score = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    color = models.CharField(max_length=9, default="#43938F")

    class Meta:
        ordering = ["scale_id", "sequence", "min_score", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["scale", "sequence"], name="unique_performance_rating_band_sequence"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.min_score < 0:
            errors["min_score"] = "The rating band minimum cannot be negative."
        if self.max_score < self.min_score:
            errors["max_score"] = "The rating band maximum must not be lower than its minimum."
        if self.scale_id and self.max_score > self.scale.maximum_score:
            errors["max_score"] = "The rating band maximum cannot exceed the scale maximum."
        if self.scale_id and self.min_score <= self.max_score and not errors:
            overlapping = type(self).objects.filter(
                scale_id=self.scale_id,
                min_score__lte=self.max_score,
                max_score__gte=self.min_score,
            ).exclude(pk=self.pk)
            if overlapping.exists():
                errors["min_score"] = "Rating bands in one scale cannot overlap."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.scale.name} · {self.name}"


class CompetencyTemplate(TimeStampedModel):
    """Weighted competency matrix that can be attached to a performance cycle."""

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="competency_templates")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    scoring_method = models.CharField(
        max_length=16,
        choices=Competency.ScoringMethod.choices,
        default=Competency.ScoringMethod.MIN_MAX,
    )
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_competency_template_code"),
        ]

    @property
    def weighted_total(self):
        return self.lines.filter(active=True).aggregate(total=Sum("weight"))["total"] or 0

    def clean(self):
        super().clean()
        if self.state == self.State.ACTIVE and not self.active:
            raise ValidationError({"active": "An active competency template must remain enabled."})

    def __str__(self):
        return f"[{self.code}] {self.name}"


class CompetencyTemplateLine(TimeStampedModel):
    template = models.ForeignKey(CompetencyTemplate, on_delete=models.CASCADE, related_name="lines")
    competency = models.ForeignKey(Competency, on_delete=models.PROTECT, related_name="template_lines")
    target_level = models.ForeignKey(
        CompetencyLevel,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="template_lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["template_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["template", "competency"], name="unique_competency_template_line"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.template_id and self.competency_id:
            if self.template.company_id != self.competency.company_id:
                errors["competency"] = "The competency must belong to the template company."
            if self.template.scoring_method != self.competency.scoring_method:
                errors["competency"] = "The competency scoring method must match the template."
        if self.target_level_id and self.target_level.competency_id != self.competency_id:
            errors["target_level"] = "The target level must belong to the selected competency."
        if self.template_id and self.template.state == CompetencyTemplate.State.ACTIVE:
            errors["template"] = "An active competency template is immutable."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.template.code} · {self.competency.name}"


class PerformanceCycle(TimeStampedModel):
    """HMX-shaped performance planning header and lifecycle."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        MANAGER_REVIEW = "manager_review", "Manager Review"
        PUBLISHED_PARTIALLY = "published_partially", "Published Partially"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="performance_cycles")
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    competency_template = models.ForeignKey(
        CompetencyTemplate,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="performance_cycles",
    )
    feedback_template = models.ForeignKey(
        "FeedbackTemplate",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="performance_cycles",
    )
    rating_scale = models.ForeignKey(
        PerformanceRatingScale,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="performance_cycles",
    )
    planned_start_date = models.DateField()
    planned_end_date = models.DateField()
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_performance_cycles",
    )
    closed_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-planned_start_date", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_performance_cycle_code"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.planned_end_date < self.planned_start_date:
            errors["planned_end_date"] = "The performance cycle end date must not precede its start date."
        if self.competency_template_id:
            if self.competency_template.company_id != self.company_id:
                errors["competency_template"] = "The competency template must belong to the cycle company."
            if self.status != self.Status.DRAFT and self.competency_template.state != CompetencyTemplate.State.ACTIVE:
                errors["competency_template"] = "A non-draft cycle requires an active competency template."
        if self.feedback_template_id:
            if self.feedback_template.company_id != self.company_id:
                errors["feedback_template"] = "The feedback template must belong to the cycle company."
            if self.status != self.Status.DRAFT and self.feedback_template.state != FeedbackTemplate.State.ACTIVE:
                errors["feedback_template"] = "A non-draft cycle requires an active feedback template."
        if self.rating_scale_id:
            if self.rating_scale.company_id != self.company_id:
                errors["rating_scale"] = "The rating scale must belong to the cycle company."
            if not self.rating_scale.active:
                errors["rating_scale"] = "Only an active rating scale can be assigned to a cycle."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.code} - {self.name}"


class PerformanceCyclePhase(TimeStampedModel):
    """Ordered phase contract for a performance cycle."""

    class PhaseType(models.TextChoices):
        PLANNING = "planning", "Planning"
        SELF_REVIEW = "self_review", "Self Review"
        MANAGER_REVIEW = "manager_review", "Manager Review"
        CALIBRATION = "calibration", "Calibration"
        PUBLICATION = "publication", "Publication"

    class ReviewerGroup(models.TextChoices):
        EMPLOYEE = "employee", "Employee"
        MANAGER = "manager", "Manager"
        PEER = "peer", "Peer"
        HR = "hr", "HR"
        MIXED = "mixed", "Mixed"

    cycle = models.ForeignKey(PerformanceCycle, on_delete=models.CASCADE, related_name="phases")
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    sequence = models.PositiveIntegerField(default=10)
    phase_type = models.CharField(max_length=20, choices=PhaseType.choices, default=PhaseType.MANAGER_REVIEW)
    reviewer_group = models.CharField(max_length=16, choices=ReviewerGroup.choices, default=ReviewerGroup.MANAGER)
    planned_start_date = models.DateField(blank=True, null=True)
    planned_end_date = models.DateField(blank=True, null=True)
    minimum_reviewers = models.PositiveIntegerField(default=1)
    maximum_reviewers = models.PositiveIntegerField(default=1)
    required = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["cycle_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["cycle", "code"], name="unique_performance_cycle_phase_code"),
            models.UniqueConstraint(fields=["cycle", "sequence"], name="unique_performance_cycle_phase_sequence"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.planned_start_date and self.planned_end_date and self.planned_end_date < self.planned_start_date:
            errors["planned_end_date"] = "Phase end date must not precede its start date."
        if self.cycle_id:
            if self.planned_start_date and self.planned_start_date < self.cycle.planned_start_date:
                errors["planned_start_date"] = "Phase start must fall inside the performance cycle."
            if self.planned_end_date and self.planned_end_date > self.cycle.planned_end_date:
                errors["planned_end_date"] = "Phase end must fall inside the performance cycle."
        if self.minimum_reviewers > self.maximum_reviewers:
            errors["maximum_reviewers"] = "Maximum reviewers must be at least the minimum reviewers."
        if self.phase_type in {self.PhaseType.PLANNING, self.PhaseType.CALIBRATION, self.PhaseType.PUBLICATION}:
            if self.reviewer_group not in {self.ReviewerGroup.HR, self.ReviewerGroup.MIXED}:
                errors["reviewer_group"] = "This phase type must be owned by HR or a mixed reviewer group."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.cycle.code} · {self.name}"


class PerformanceCyclePhaseReviewer(TimeStampedModel):
    """Explicit reviewer rule or reviewer snapshot attached to one phase."""

    phase = models.ForeignKey(PerformanceCyclePhase, on_delete=models.CASCADE, related_name="reviewer_rules")
    sequence = models.PositiveIntegerField(default=10)
    reviewer_group = models.CharField(
        max_length=16,
        choices=PerformanceCyclePhase.ReviewerGroup.choices,
        default=PerformanceCyclePhase.ReviewerGroup.MANAGER,
    )
    reviewer = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="performance_cycle_phase_reviews",
    )
    required = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["phase_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["phase", "sequence"], name="unique_performance_cycle_phase_reviewer_sequence"),
        ]

    def clean(self):
        super().clean()
        if self.reviewer_id and self.phase_id and self.reviewer.company_id != self.phase.cycle.company_id:
            raise ValidationError({"reviewer": "The phase reviewer must belong to the cycle company."})
        if self.reviewer_group == PerformanceCyclePhase.ReviewerGroup.PEER and not self.reviewer_id:
            raise ValidationError({"reviewer": "A peer reviewer rule requires an explicit employee reviewer."})

    def __str__(self):
        return f"{self.phase} · {self.get_reviewer_group_display()}"


class PerformanceCycleParticipant(TimeStampedModel):
    """Frozen employee scope for one performance planning cycle."""

    cycle = models.ForeignKey(PerformanceCycle, on_delete=models.CASCADE, related_name="participants")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="performance_cycle_participations")
    manager = models.ForeignKey(
        Employee,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="managed_performance_participants",
    )
    sequence = models.PositiveIntegerField(default=10)

    class Meta:
        ordering = ["sequence", "employee__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["cycle", "employee"], name="unique_performance_cycle_employee"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.cycle_id and self.employee.company_id != self.cycle.company_id:
            errors["employee"] = "The participant must belong to the cycle company."
        if self.manager_id and self.employee_id and self.manager.company_id != self.employee.company_id:
            errors["manager"] = "The manager must belong to the participant company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.employee_id and not self.manager_id:
            self.manager_id = self.employee.supervisor_id
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.cycle.code} · {self.employee.name}"


class PerformanceGoal(TimeStampedModel):
    """Employee goal line attached to a cycle participant."""

    class GoalLevel(models.TextChoices):
        COMPANY = "company", "Company"
        TEAM = "team", "Team"
        INDIVIDUAL = "individual", "Individual"

    class GoalType(models.TextChoices):
        PERCENTAGE = "percentage", "Percentage"
        MILESTONE = "milestone", "Milestone"

    class ContributionMode(models.TextChoices):
        SAME_TARGET_PER_MEMBER = "same_target_per_member", "Same Target per Member"
        CASCADED_GOAL = "cascaded_goal", "Cascaded Goal"

    class AllocationMethod(models.TextChoices):
        EQUAL_SPLIT = "equal_split", "Equal Split"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="performance_goals")
    cycle = models.ForeignKey(PerformanceCycle, on_delete=models.CASCADE, related_name="goals")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="performance_goals")
    parent_goal = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="child_goals",
    )
    kpi = models.ForeignKey(
        TalentKPI,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="performance_goals",
    )
    objective = models.CharField(max_length=500)
    description = models.TextField(blank=True)
    goal_level = models.CharField(max_length=16, choices=GoalLevel.choices, default=GoalLevel.INDIVIDUAL)
    goal_type = models.CharField(max_length=20, choices=GoalType.choices, default=GoalType.PERCENTAGE)
    contribution_mode = models.CharField(
        max_length=32,
        choices=ContributionMode.choices,
        default=ContributionMode.SAME_TARGET_PER_MEMBER,
    )
    allocation_method = models.CharField(
        max_length=32,
        choices=AllocationMethod.choices,
        default=AllocationMethod.EQUAL_SPLIT,
    )
    allow_manager_override = models.BooleanField(default=False)
    target = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    progress = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    metric = models.CharField(max_length=50, default="%")
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    target_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    manager_note = models.TextField(blank=True)
    employee_note = models.TextField(blank=True)
    performance_attachment = models.FileField(
        upload_to="hr/talent/performance-evidence/",
        blank=True,
        null=True,
        validators=[validate_performance_attachment],
        help_text="Evidence supporting the goal result (max 10 MB).",
    )

    class Meta:
        ordering = ["cycle_id", "employee__name", "-weight", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["cycle", "employee", "objective"],
                name="unique_performance_goal_objective",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.cycle_id and self.company_id and self.cycle.company_id != self.company_id:
            errors["company"] = "The goal company must match the cycle company."
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["employee"] = "The goal employee must belong to the goal company."
        if self.kpi_id and self.company_id and self.kpi.company_id != self.company_id:
            errors["kpi"] = "The KPI must belong to the goal company."
        if self.kpi_id and not self.kpi.active:
            errors["kpi"] = "Only an active KPI can be assigned to a goal."
        if self.parent_goal_id:
            if self.parent_goal_id == self.pk:
                errors["parent_goal"] = "A goal cannot be its own parent."
            elif self.parent_goal.company_id != self.company_id or self.parent_goal.cycle_id != self.cycle_id:
                errors["parent_goal"] = "The parent goal must belong to the same company and performance cycle."
        if self.cycle_id and self.employee_id and not PerformanceCycleParticipant.objects.filter(
            cycle_id=self.cycle_id, employee_id=self.employee_id
        ).exists():
            errors["employee"] = "The employee must be a participant in the performance cycle."
        if self.target_date and self.cycle_id and not (
            self.cycle.planned_start_date <= self.target_date <= self.cycle.planned_end_date
        ):
            errors["target_date"] = "The goal target date must fall inside the performance cycle."
        if self.progress < 0:
            errors["progress"] = "Progress cannot be negative."
        if self.goal_level != self.GoalLevel.TEAM and self.contribution_mode != self.ContributionMode.SAME_TARGET_PER_MEMBER:
            errors["contribution_mode"] = "Only team goals can use cascaded contribution mode."
        if self.goal_level != self.GoalLevel.TEAM and self.allow_manager_override:
            errors["allow_manager_override"] = "Manager override is only available for team goals."
        if self.goal_level == self.GoalLevel.TEAM and self.allocation_method != self.AllocationMethod.EQUAL_SPLIT:
            errors["allocation_method"] = "Team goals currently support equal split allocation only."
        if errors:
            raise ValidationError(errors)

    def calculate_contribution_target(self, contributor_count):
        if self.goal_level != self.GoalLevel.TEAM or self.contribution_mode != self.ContributionMode.CASCADED_GOAL:
            return self.target
        if not isinstance(contributor_count, int) or contributor_count <= 0:
            raise ValidationError("Contributor count must be a positive integer.")
        return (self.target / Decimal(contributor_count)).quantize(Decimal("0.01"))

    def refresh_progress_from_children(self):
        total_weight = Decimal("0")
        weighted_progress = Decimal("0")
        for child in self.child_goals.filter(
            status__in=[self.Status.ACTIVE, self.Status.COMPLETED],
            weight__gt=0,
        ).only("weight", "progress").iterator(chunk_size=200):
            total_weight += child.weight
            weighted_progress += child.weight * child.progress
        if total_weight <= 0:
            return self
        self.progress = (weighted_progress / total_weight).quantize(Decimal("0.01"))
        self.save(update_fields=["progress", "updated_at"])
        return self

    def __str__(self):
        return f"{self.employee.name} · {self.objective}"


class PerformanceGoalCheckIn(TimeStampedModel):
    """Historical OKR progress update attached to one performance goal."""

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"

    class Health(models.TextChoices):
        ON_TRACK = "on_track", "On Track"
        AT_RISK = "at_risk", "At Risk"
        OFF_TRACK = "off_track", "Off Track"
        COMPLETED = "completed", "Completed"

    goal = models.ForeignKey(PerformanceGoal, on_delete=models.CASCADE, related_name="check_ins")
    check_in_date = models.DateField(default=timezone.localdate)
    start_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    updated_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    target_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    progress_percentage = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=0,
        editable=False,
    )
    confidence_level = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=80,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    health = models.CharField(max_length=16, choices=Health.choices, default=Health.ON_TRACK, editable=False)
    progress_notes = models.TextField(blank=True)
    blockers = models.TextField(blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="submitted_performance_goal_check_ins",
        editable=False,
    )

    class Meta:
        ordering = ["-check_in_date", "-created_at", "-pk"]

    @staticmethod
    def _clamp_percent(value):
        return max(0, min(100, round(float(value or 0), 2)))

    def calculate_progress(self):
        target = float(self.target_value or 0)
        updated = float(self.updated_value or 0)
        if target <= 0:
            return self._clamp_percent(updated)
        return self._clamp_percent((updated / target) * 100)

    def calculate_health(self):
        progress = self._clamp_percent(self.progress_percentage)
        confidence = self._clamp_percent(self.confidence_level)
        if progress >= 100:
            return self.Health.COMPLETED
        if confidence < 50 or progress < 25:
            return self.Health.OFF_TRACK
        if confidence < 75 or progress < 50:
            return self.Health.AT_RISK
        return self.Health.ON_TRACK

    def clean(self):
        super().clean()
        errors = {}
        if self.goal_id:
            if self.check_in_date and not (
                self.goal.cycle.planned_start_date <= self.check_in_date <= self.goal.cycle.planned_end_date
            ):
                errors["check_in_date"] = "The check-in date must fall inside the performance cycle."
            if self.state == self.State.SUBMITTED and self.goal.status not in {
                PerformanceGoal.Status.ACTIVE,
                PerformanceGoal.Status.COMPLETED,
            }:
                errors["goal"] = "A check-in can only be submitted for an active or completed goal."
        if self.start_value < 0:
            errors["start_value"] = "The start value cannot be negative."
        if self.updated_value < 0:
            errors["updated_value"] = "The updated value cannot be negative."
        if self.target_value < 0:
            errors["target_value"] = "The target value cannot be negative."
        if self.pk and type(self).objects.filter(pk=self.pk, state=self.State.SUBMITTED).exists():
            errors["state"] = "Submitted check-ins are immutable."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk, state=self.State.SUBMITTED).exists():
            raise ValidationError("Submitted check-ins are immutable.")
        if self.goal_id and self.target_value == 0 and self.goal.target:
            self.target_value = self.goal.target
        self.progress_percentage = self.calculate_progress()
        self.health = self.calculate_health()
        if self.state == self.State.SUBMITTED and not self.submitted_at:
            self.submitted_at = timezone.now()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.goal.employee.name} · {self.goal.objective} · {self.check_in_date}"


class PerformanceReview(TimeStampedModel):
    """Structured employee review linked to one performance cycle."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_REVIEW = "in_review", "In Review"
        COMPLETED = "completed", "Completed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="performance_reviews")
    cycle = models.ForeignKey(PerformanceCycle, on_delete=models.PROTECT, related_name="reviews")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="performance_reviews")
    reviewer = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        related_name="reviews_given",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    score = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    strengths = models.TextField(blank=True)
    development_plan = models.TextField(blank=True)
    feedback_score = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        blank=True,
        null=True,
        editable=False,
    )
    feedback_response_count = models.PositiveIntegerField(default=0, editable=False)
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at", "employee__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["cycle", "employee", "reviewer"],
                name="unique_performance_review_reviewer",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.cycle_id and self.company_id and self.cycle.company_id != self.company_id:
            errors["company"] = "The review company must match the cycle company."
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["employee"] = "The review employee must belong to the review company."
        if self.reviewer_id and self.company_id and self.reviewer.company_id != self.company_id:
            errors["reviewer"] = "The reviewer must belong to the review company."
        if self.cycle_id and self.employee_id and not PerformanceCycleParticipant.objects.filter(
            cycle_id=self.cycle_id, employee_id=self.employee_id
        ).exists():
            errors["employee"] = "The employee must be a participant in the performance cycle."
        if errors:
            raise ValidationError(errors)

    def _job_position_template_for_review(self, assignment_model, **template_filters):
        if not self.employee_id or not self.employee.job_position_id:
            return None
        assignment = (
            assignment_model.objects
            .select_related("template")
            .filter(
                company_id=self.company_id,
                job_position_id=self.employee.job_position_id,
                active=True,
                template__company_id=self.company_id,
                **template_filters,
            )
            .first()
        )
        return assignment.template if assignment else None

    def _competency_template_for_review(self):
        """Resolve the explicit cycle template before the Job Position fallback."""
        if self.cycle.competency_template_id:
            return self.cycle.competency_template
        return self._job_position_template_for_review(
            TalentCompetencyJobTemplateAssignment,
            template__active=True,
            template__state=CompetencyTemplate.State.ACTIVE,
        )

    def _kpi_template_for_review(self):
        """Resolve the active KPI template assigned to the employee's Job Position."""
        return self._job_position_template_for_review(
            TalentKPIJobTemplateAssignment,
            template__active=True,
        )

    def apply_kpi_template(self):
        template = self._kpi_template_for_review()
        if not template:
            return 0
        if self.status == self.Status.COMPLETED:
            raise ValidationError("Completed performance reviews are immutable.")
        existing_kpi_ids = set(self.kpi_ratings.values_list("kpi_id", flat=True))
        new_ratings = []
        for line in template.lines.filter(active=True, kpi__active=True).select_related(
            "kpi", "target_level"
        ).iterator(chunk_size=200):
            if line.kpi_id in existing_kpi_ids:
                continue
            new_ratings.append(
                PerformanceReviewKPI(
                    review=self,
                    kpi=line.kpi,
                    template_line=line,
                    target_level=line.target_level,
                    baseline_target=line.kpi_target,
                    adjusted_target=line.kpi_target,
                    lower_bound=line.kpi.lower_bound,
                    upper_bound=line.kpi.upper_bound,
                    performance_direction=line.kpi.performance_direction,
                    metric=line.kpi.unit,
                    weight=line.weight,
                )
            )
        if new_ratings:
            PerformanceReviewKPI.objects.bulk_create(new_ratings, ignore_conflicts=True)
        return len(new_ratings)

    def apply_competency_template(self):
        template = self._competency_template_for_review()
        if not template or template.state != CompetencyTemplate.State.ACTIVE:
            raise ValidationError(
                "The review cycle or employee Job Position must have an active competency template."
            )
        if self.status == self.Status.COMPLETED:
            raise ValidationError("Completed performance reviews are immutable.")
        existing_competency_ids = set(self.competency_ratings.values_list("competency_id", flat=True))
        new_ratings = []
        for line in template.lines.filter(active=True).select_related("competency", "target_level").iterator(chunk_size=200):
            if line.competency_id in existing_competency_ids:
                continue
            new_ratings.append(
                PerformanceReviewCompetency(
                    review=self,
                    competency=line.competency,
                    level=line.target_level,
                    weight=line.weight,
                )
            )
        if new_ratings:
            PerformanceReviewCompetency.objects.bulk_create(new_ratings, ignore_conflicts=True)
        return len(new_ratings)

    def calculate_competency_score(self):
        total_weight = Decimal("0")
        weighted_score = Decimal("0")
        for line in self.competency_ratings.filter(weight__gt=0).select_related("level").iterator(chunk_size=200):
            score = line.rating
            if score is None and line.level_id:
                score = line.level.minimum_score
            if score is None:
                continue
            total_weight += line.weight
            weighted_score += line.weight * score
        if total_weight <= 0:
            return None
        return (weighted_score / total_weight).quantize(Decimal("0.01"))

    def calculate_kpi_score(self):
        """Convert weighted HMX-style KPI progress (0-100) to the GS 0-5 scale."""
        total_weight = Decimal("0")
        weighted_score = Decimal("0")
        for line in self.kpi_ratings.filter(weight__gt=0).iterator(chunk_size=200):
            score = line.effective_score()
            if score is None:
                continue
            total_weight += line.weight
            weighted_score += line.weight * score
        if total_weight <= 0:
            return None
        return (weighted_score / total_weight / Decimal("20")).quantize(Decimal("0.01"))

    def calculate_feedback_summary(self):
        summary = self.feedback_requests.filter(
            status=PerformanceFeedbackRequest.Status.SUBMITTED,
            score__isnull=False,
        ).aggregate(average=Avg("score"), count=Count("id"))
        average = summary["average"]
        if average is not None:
            average = Decimal(str(average)).quantize(Decimal("0.01"))
        return average, summary["count"] or 0

    def validate_feedback_reviewer_scheme(self):
        template = self.cycle.feedback_template if self.cycle_id else None
        if not template or template.state != FeedbackTemplate.State.ACTIVE:
            return
        rules = list(
            template.reviewer_rules.filter(active=True).only(
                "reviewer_group", "minimum_reviewers", "maximum_reviewers", "required"
            )
        )
        if not rules:
            return
        counts = dict(
            self.feedback_requests.filter(
                status__in=[
                    PerformanceFeedbackRequest.Status.REQUESTED,
                    PerformanceFeedbackRequest.Status.IN_PROGRESS,
                    PerformanceFeedbackRequest.Status.SUBMITTED,
                ]
            )
            .values("reviewer_group")
            .annotate(total=Count("id"))
            .values_list("reviewer_group", "total")
        )
        for rule in rules:
            count = counts.get(rule.reviewer_group, 0)
            minimum = max(rule.minimum_reviewers, 1) if rule.required else rule.minimum_reviewers
            if count < minimum:
                raise ValidationError(
                    f"Reviewer group {rule.get_reviewer_group_display()} requires at least {minimum} reviewer(s)."
                )
            if count > rule.maximum_reviewers:
                raise ValidationError(
                    f"Reviewer group {rule.get_reviewer_group_display()} allows at most {rule.maximum_reviewers} reviewer(s)."
                )

    def resolve_rating_band(self):
        if not self.cycle_id or not self.cycle.rating_scale_id:
            return None
        return self.cycle.rating_scale.resolve_band(self.score)

    def __str__(self):
        return f"{self.cycle.code} · {self.employee.name} · {self.reviewer}"


class PerformanceReviewPhase(TimeStampedModel):
    """Immutable-in-context phase progress for one employee review."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        IN_PROGRESS = "in_progress", "In Progress"
        SUBMITTED = "submitted", "Submitted"
        APPROVED = "approved", "Approved"
        SKIPPED = "skipped", "Skipped"

    review = models.ForeignKey(PerformanceReview, on_delete=models.CASCADE, related_name="phases")
    phase = models.ForeignKey(PerformanceCyclePhase, on_delete=models.PROTECT, related_name="review_phases")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    reviewer = models.ForeignKey(
        Employee,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="performance_review_phases",
    )
    started_at = models.DateTimeField(blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    response = models.JSONField(default=dict, blank=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["review_id", "phase__sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["review", "phase"], name="unique_performance_review_phase"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.review_id and self.phase_id and self.review.cycle_id != self.phase.cycle_id:
            errors["phase"] = "The phase must belong to the review cycle."
        if self.reviewer_id and self.review_id and self.reviewer.company_id != self.review.company_id:
            errors["reviewer"] = "The phase reviewer must belong to the review company."
        if self.status in {self.Status.SUBMITTED, self.Status.APPROVED} and not self.completed_at:
            errors["completed_at"] = "Completed review phases require a completion timestamp."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.review} · {self.phase.name}"


class PerformanceReviewCompetency(TimeStampedModel):
    review = models.ForeignKey(PerformanceReview, on_delete=models.CASCADE, related_name="competency_ratings")
    competency = models.ForeignKey(Competency, on_delete=models.PROTECT, related_name="review_ratings")
    level = models.ForeignKey(
        CompetencyLevel,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="review_ratings",
    )
    rating = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    note = models.TextField(blank=True)
    performance_attachment = models.FileField(
        upload_to="hr/talent/performance-evidence/",
        blank=True,
        null=True,
        validators=[validate_performance_attachment],
        help_text="Evidence supporting the competency rating (max 10 MB).",
    )

    class Meta:
        ordering = ["competency__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["review", "competency"], name="unique_performance_review_competency"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.review_id and self.review.status == PerformanceReview.Status.COMPLETED:
            errors["review"] = "Completed performance reviews are immutable."
        if self.review_id and self.competency_id and self.review.company_id != self.competency.company_id:
            errors["competency"] = "The competency must belong to the review company."
        if self.level_id and self.level.competency_id != self.competency_id:
            errors["level"] = "The competency level must belong to the selected competency."
        if self.rating is None and self.level_id is None:
            errors["rating"] = "Enter a rating or select a competency level."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.review_id and self.review.status == PerformanceReview.Status.COMPLETED:
            raise ValidationError("Completed performance reviews are immutable.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.review.employee.name} · {self.competency.name}"


class PerformanceReviewKPI(TimeStampedModel):
    """KPI adjustment line seeded from an employee Job Position template."""

    class Status(models.TextChoices):
        AT_RISK = "at_risk", "At Risk"
        ON_TRACK = "on_track", "On Track"
        EXCEEDING = "exceeding", "Exceeding"

    review = models.ForeignKey(PerformanceReview, on_delete=models.CASCADE, related_name="kpi_ratings")
    kpi = models.ForeignKey(TalentKPI, on_delete=models.PROTECT, related_name="review_ratings")
    template_line = models.ForeignKey(
        TalentKPITemplateLine,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="review_ratings",
    )
    target_level = models.ForeignKey(
        TalentKPIScoringClass,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="review_ratings",
    )
    baseline_target = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    adjusted_target = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    lower_bound = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    upper_bound = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    performance_direction = models.CharField(max_length=8, choices=TalentKPI.Direction.choices, default=TalentKPI.Direction.HIGHER)
    metric = models.CharField(max_length=50, default="%")
    weight = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    current_value = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    self_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    manager_score = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.AT_RISK)
    note = models.TextField(blank=True)
    performance_attachment = models.FileField(
        upload_to="hr/talent/performance-evidence/",
        blank=True,
        null=True,
        validators=[validate_performance_attachment],
        help_text="Evidence supporting the KPI result (max 10 MB).",
    )

    class Meta:
        ordering = ["review_id", "weight", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["review", "kpi"], name="unique_performance_review_kpi"),
        ]

    def calculate_progress(self):
        """Return the HMX-shaped 0-100 achievement score for the current value."""
        if self.current_value is None:
            return None
        current = Decimal(self.current_value)
        lower = self.lower_bound
        upper = self.upper_bound
        if lower is not None and upper is not None and lower <= upper:
            if lower == upper:
                score = Decimal("100") if (
                    current <= lower if self.performance_direction == TalentKPI.Direction.LOWER else current >= upper
                ) else Decimal("0")
            else:
                ratio = (current - lower) / (upper - lower)
                if self.performance_direction == TalentKPI.Direction.LOWER:
                    ratio = Decimal("1") - ratio
                score = ratio * Decimal("100")
            return max(Decimal("0"), min(Decimal("100"), score)).quantize(Decimal("0.01"))
        if self.adjusted_target <= 0:
            return None
        score = current / self.adjusted_target * Decimal("100")
        return max(Decimal("0"), min(Decimal("100"), score)).quantize(Decimal("0.01"))

    def effective_score(self):
        """Prefer manager/self score, then derive progress from the actual value."""
        score = self.manager_score if self.manager_score is not None else self.self_score
        return score if score is not None else self.calculate_progress()

    def calculate_weighted_score(self):
        score = self.calculate_progress()
        if score is None:
            return None
        return (score * self.weight / Decimal("100")).quantize(Decimal("0.01"))

    def calculate_status(self):
        progress = self.calculate_progress()
        if progress is None or progress < Decimal("70"):
            return self.Status.AT_RISK
        if progress >= Decimal("100"):
            return self.Status.EXCEEDING
        return self.Status.ON_TRACK

    def clean(self):
        super().clean()
        errors = {}
        if self.review_id and self.review.status == PerformanceReview.Status.COMPLETED:
            errors["review"] = "Completed performance reviews are immutable."
        if self.review_id and self.kpi_id and self.review.company_id != self.kpi.company_id:
            errors["kpi"] = "The KPI must belong to the review company."
        if self.template_line_id and self.template_line.kpi_id != self.kpi_id:
            errors["template_line"] = "The template line must belong to the selected KPI."
        if self.target_level_id and self.target_level.kpi_id != self.kpi_id:
            errors["target_level"] = "The target level must belong to the selected KPI."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.review_id and self.review.status == PerformanceReview.Status.COMPLETED:
            raise ValidationError("Completed performance reviews are immutable.")
        if self.current_value is not None:
            self.status = self.calculate_status()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.review.employee.name} · {self.kpi.name}"


class PerformanceReviewSnapshot(TimeStampedModel):
    """Immutable publication snapshot of a completed performance review."""

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    review = models.OneToOneField(PerformanceReview, on_delete=models.CASCADE, related_name="publication_snapshot")
    score = models.DecimalField(max_digits=4, decimal_places=2, default=0)
    feedback_score = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True)
    feedback_response_count = models.PositiveIntegerField(default=0)
    competency_score = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True)
    kpi_score = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True)
    strengths = models.TextField(blank=True)
    development_plan = models.TextField(blank=True)
    payload = models.JSONField(default=dict, blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    published_at = models.DateTimeField(blank=True, null=True, editable=False)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="published_performance_review_snapshots",
        editable=False,
    )

    class Meta:
        ordering = ["-published_at", "-pk"]

    def prepare_from_review(self):
        if self.review.status != PerformanceReview.Status.COMPLETED:
            raise ValidationError("Only a completed performance review can be published.")
        competency_score = self.review.calculate_competency_score()
        kpi_score = self.review.calculate_kpi_score()
        kpi_payload = []
        for line in self.review.kpi_ratings.select_related("kpi", "target_level").iterator(chunk_size=200):
            progress = line.calculate_progress()
            kpi_payload.append(
                {
                    "kpi": line.kpi.name,
                    "target_level": line.target_level.name if line.target_level_id else None,
                    "baseline_target": str(line.baseline_target),
                    "adjusted_target": str(line.adjusted_target),
                    "current_value": str(line.current_value) if line.current_value is not None else None,
                    "progress": str(progress) if progress is not None else None,
                    "weight": str(line.weight),
                    "status": line.status,
                    "note": line.note,
                }
            )
        competency_payload = []
        for line in self.review.competency_ratings.select_related("competency", "level").iterator(chunk_size=200):
            competency_payload.append(
                {
                    "competency": line.competency.name,
                    "level": line.level.name if line.level_id else None,
                    "rating": str(line.rating) if line.rating is not None else None,
                    "weight": str(line.weight),
                    "note": line.note,
                }
            )
        self.score = self.review.score
        self.feedback_score = self.review.feedback_score
        self.feedback_response_count = self.review.feedback_response_count
        self.competency_score = competency_score
        self.kpi_score = kpi_score
        self.strengths = self.review.strengths
        self.development_plan = self.review.development_plan
        self.payload = {"kpis": kpi_payload, "competencies": competency_payload}
        return self

    def clean(self):
        super().clean()
        if self.state == self.State.PUBLISHED and self.review_id and self.review.status != PerformanceReview.Status.COMPLETED:
            raise ValidationError("Only a completed performance review can be published.")
        if self.pk and type(self).objects.filter(pk=self.pk, state=self.State.PUBLISHED).exists():
            raise ValidationError("Published review snapshots are immutable.")

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk, state=self.State.PUBLISHED).exists():
            raise ValidationError("Published review snapshots are immutable.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.review.employee.name} · {self.get_state_display()}"


class IndividualDevelopmentPlan(TimeStampedModel):
    """Employee-scoped development plan derived from a performance review."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_REVIEW = "in_review", "In Review"
        APPROVED = "approved", "Approved"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"
        CRITICAL = "critical", "Critical"

    class DevelopmentReason(models.TextChoices):
        PERFORMANCE_GAP = "performance_gap", "Performance Gap"
        COMPETENCY_GAP = "competency_gap", "Competency Gap"
        PROMOTION_READINESS = "promotion_readiness", "Promotion Readiness"
        SUCCESSION_READINESS = "succession_readiness", "Succession Readiness"
        RETENTION = "retention", "Retention / Engagement"
        CAREER_GROWTH = "career_growth", "Career Growth"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="individual_development_plans")
    code = models.CharField(max_length=50, blank=True, default="")
    name = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    priority = models.CharField(max_length=16, choices=Priority.choices, default=Priority.MEDIUM)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="individual_development_plans")
    manager = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="managed_development_plans"
    )
    coach = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="coached_development_plans"
    )
    source_cycle = models.ForeignKey(
        PerformanceCycle, on_delete=models.SET_NULL, blank=True, null=True, related_name="individual_development_plans"
    )
    source_review = models.ForeignKey(
        PerformanceReview, on_delete=models.SET_NULL, blank=True, null=True, related_name="individual_development_plans"
    )
    development_reason = models.CharField(
        max_length=32, choices=DevelopmentReason.choices, default=DevelopmentReason.PERFORMANCE_GAP
    )
    performance_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    competency_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    gap_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    performance_rating = models.CharField(max_length=80, blank=True, default="")
    start_date = models.DateField(blank=True, null=True)
    target_completion_date = models.DateField(blank=True, null=True)
    progress_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    development_objective = models.TextField(blank=True)
    gap_summary = models.TextField(blank=True)
    success_measure = models.TextField(blank=True)
    review_notes = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=~models.Q(code=""),
                name="unique_individual_development_plan_code",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if len(self.name.strip()) < 3:
            errors["name"] = "The development plan name must be at least 3 characters."
        for field_name in ("employee", "manager", "coach"):
            employee = getattr(self, field_name, None)
            if employee and self.company_id and employee.company_id != self.company_id:
                errors[field_name] = "The employee must belong to the plan company."
        if self.source_cycle_id and self.company_id and self.source_cycle.company_id != self.company_id:
            errors["source_cycle"] = "The source cycle must belong to the plan company."
        if self.source_review_id:
            if self.source_review.company_id != self.company_id:
                errors["source_review"] = "The source review must belong to the plan company."
            if self.source_review.employee_id != self.employee_id:
                errors["source_review"] = "The source review must belong to the plan employee."
            if self.source_cycle_id and self.source_review.cycle_id != self.source_cycle_id:
                errors["source_review"] = "The source review must belong to the source cycle."
        if self.start_date and self.target_completion_date and self.target_completion_date < self.start_date:
            errors["target_completion_date"] = "The target completion date must not precede the start date."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee.name} · {self.name}"


class IndividualDevelopmentPlanAction(TimeStampedModel):
    """One bounded development action or checkpoint inside an IDP."""

    class ActionType(models.TextChoices):
        TRAINING = "training", "Training"
        COACHING = "coaching", "Coaching"
        MENTORING = "mentoring", "Mentoring"
        PROJECT_ASSIGNMENT = "project_assignment", "Project Assignment"
        JOB_SHADOWING = "job_shadowing", "Job Shadowing"
        CERTIFICATION = "certification", "Certification"
        SELF_LEARNING = "self_learning", "Self Learning"

    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        BLOCKED = "blocked", "Blocked"
        CANCELLED = "cancelled", "Cancelled"

    plan = models.ForeignKey(IndividualDevelopmentPlan, on_delete=models.CASCADE, related_name="actions")
    sequence = models.PositiveIntegerField(default=10)
    action_type = models.CharField(max_length=24, choices=ActionType.choices, default=ActionType.TRAINING)
    name = models.CharField(max_length=255)
    competency_area = models.CharField(max_length=160, blank=True, default="")
    owner = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="owned_development_actions"
    )
    due_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PLANNED)
    progress_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    expected_outcome = models.TextField(blank=True)
    completion_note = models.TextField(blank=True)

    class Meta:
        ordering = ["plan_id", "sequence", "pk"]

    def clean(self):
        super().clean()
        errors = {}
        if len(self.name.strip()) < 3:
            errors["name"] = "The development action name must be at least 3 characters."
        if self.owner_id and self.owner.company_id != self.plan.company_id:
            errors["owner"] = "The action owner must belong to the plan company."
        if self.plan_id and self.plan.status in {
            IndividualDevelopmentPlan.Status.CLOSED,
            IndividualDevelopmentPlan.Status.CANCELLED,
        }:
            errors["plan"] = "Closed or cancelled development plans are immutable."
        if self.due_date and self.plan.target_completion_date and self.due_date > self.plan.target_completion_date:
            errors["due_date"] = "The action due date must not exceed the plan completion date."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.plan.name} · {self.name}"


class TalentCareerTransition(TimeStampedModel):
    """Talent decision worksheet kept separate from the core HR transaction."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_REVIEW = "in_review", "In Review"
        APPROVED = "approved", "Approved"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    class Action(models.TextChoices):
        PROMOTION = "promotion", "Promotion"
        MUTATION = "mutation", "Mutation"
        LATERAL_MOVE = "lateral_move", "Lateral Move"
        ROTATION = "rotation", "Rotation"
        DEMOTION = "demotion", "Demotion"
        RETENTION = "retention", "Retention Action"
        DEVELOPMENT_FIRST = "development_first", "Development First"
        NO_MOVE = "no_move", "No Move"

    class MovementFit(models.TextChoices):
        STRONG_FIT = "strong_fit", "Strong Fit"
        FIT_WITH_DEVELOPMENT = "fit_with_development", "Fit with Development"
        STRETCH_MOVE = "stretch_move", "Stretch Move"
        NOT_RECOMMENDED = "not_recommended", "Not Recommended"

    class Risk(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_career_transitions")
    code = models.CharField(max_length=50, blank=True, default="")
    name = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    priority = models.CharField(
        max_length=16,
        choices=IndividualDevelopmentPlan.Priority.choices,
        default=IndividualDevelopmentPlan.Priority.MEDIUM,
    )
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="talent_career_transitions")
    source_cycle = models.ForeignKey(
        PerformanceCycle, on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_career_transitions"
    )
    source_review = models.ForeignKey(
        PerformanceReview, on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_career_transitions"
    )
    current_role = models.CharField(max_length=160, blank=True, default="")
    target_role = models.CharField(max_length=160, blank=True, default="")
    current_department = models.ForeignKey(
        "gsshop_hr.Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="current_talent_transitions"
    )
    target_department = models.ForeignKey(
        "gsshop_hr.Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="target_talent_transitions"
    )
    target_job_position = models.ForeignKey(
        "gsshop_hr.JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_transitions"
    )
    linked_core_transition_request = models.ForeignKey(
        "gsshop_hr.CareerTransitionRequest",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="talent_transition_worksheets",
    )
    source_performance_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    source_competency_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    potential_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    readiness_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    last_rating = models.CharField(max_length=80, blank=True, default="")
    suggested_action = models.CharField(max_length=24, choices=Action.choices, default=Action.DEVELOPMENT_FIRST)
    decision_action = models.CharField(max_length=24, choices=Action.choices, default=Action.DEVELOPMENT_FIRST)
    movement_fit = models.CharField(
        max_length=24, choices=MovementFit.choices, default=MovementFit.FIT_WITH_DEVELOPMENT
    )
    transition_risk = models.CharField(max_length=16, choices=Risk.choices, default=Risk.MEDIUM)
    target_effective_date = models.DateField(blank=True, null=True)
    review_date = models.DateField(blank=True, null=True)
    evaluation_preview = models.TextField(blank=True)
    suggestion_rationale = models.TextField(blank=True)
    support_plan = models.TextField(blank=True)
    decision_note = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=~models.Q(code=""),
                name="unique_talent_career_transition_code",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if len(self.name.strip()) < 3:
            errors["name"] = "The career transition name must be at least 3 characters."
        if self.employee_id and self.company_id and self.employee.company_id != self.company_id:
            errors["employee"] = "The employee must belong to the transition company."
        for field_name in ("current_department", "target_department", "target_job_position"):
            relation = getattr(self, field_name, None)
            if relation and self.company_id and relation.company_id != self.company_id:
                errors[field_name] = "The target relation must belong to the transition company."
        if self.source_cycle_id and self.source_cycle.company_id != self.company_id:
            errors["source_cycle"] = "The source cycle must belong to the transition company."
        if self.source_review_id:
            if self.source_review.company_id != self.company_id:
                errors["source_review"] = "The source review must belong to the transition company."
            if self.source_review.employee_id != self.employee_id:
                errors["source_review"] = "The source review must belong to the transition employee."
            if self.source_cycle_id and self.source_review.cycle_id != self.source_cycle_id:
                errors["source_review"] = "The source review must belong to the source cycle."
        if self.linked_core_transition_request_id:
            request = self.linked_core_transition_request
            if request.employee_id != self.employee_id:
                errors["linked_core_transition_request"] = "The linked core request must belong to the transition employee."
            if request.employee.company_id != self.company_id:
                errors["linked_core_transition_request"] = "The linked core request must belong to the transition company."
        if self.target_effective_date and self.target_effective_date < self.employee.join_date:
            errors["target_effective_date"] = "The effective date cannot precede the employee join date."
        if self.review_date and self.target_effective_date and self.review_date > self.target_effective_date:
            errors["review_date"] = "The review date must not follow the effective date."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.employee.name} · {self.name}"


class TalentPool(TimeStampedModel):
    """Company-scoped talent cohort with explicit governance criteria."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_REVIEW = "in_review", "In Review"
        APPROVED = "approved", "Approved"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    class PoolType(models.TextChoices):
        HIGH_POTENTIAL = "high_potential", "High Potential"
        FUTURE_LEADER = "future_leader", "Future Leader"
        CRITICAL_ROLE = "critical_role", "Critical Role Bench"
        SPECIALIST = "specialist", "Specialist / Expert"
        EMERGING_TALENT = "emerging_talent", "Emerging Talent"
        RETENTION_RISK = "retention_risk", "Retention Risk"
        DIVERSITY_PIPELINE = "diversity_pipeline", "Diversity Pipeline"

    class GovernanceMethod(models.TextChoices):
        MANAGER_NOMINATION = "manager_nomination", "Manager Nomination"
        PERFORMANCE_RULE = "performance_rule", "Performance Rule"
        CALIBRATION_PANEL = "calibration_panel", "Calibration Panel"
        ASSESSMENT_CENTER = "assessment_center", "Assessment Center"
        MANUAL_CURATED = "manual_curated", "Manual Curated"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="talent_pools")
    code = models.CharField(max_length=50, blank=True, default="")
    name = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    priority = models.CharField(
        max_length=16,
        choices=IndividualDevelopmentPlan.Priority.choices,
        default=IndividualDevelopmentPlan.Priority.MEDIUM,
    )
    department = models.ForeignKey(
        "gsshop_hr.Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_pools"
    )
    job_position = models.ForeignKey(
        "gsshop_hr.JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_pools"
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="owned_talent_pools"
    )
    source_cycle = models.ForeignKey(
        PerformanceCycle, on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_pools"
    )
    pool_type = models.CharField(max_length=32, choices=PoolType.choices, default=PoolType.HIGH_POTENTIAL)
    governance_method = models.CharField(
        max_length=32, choices=GovernanceMethod.choices, default=GovernanceMethod.CALIBRATION_PANEL
    )
    minimum_performance_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    minimum_potential_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    minimum_readiness_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    pool_strength_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    review_frequency_months = models.PositiveSmallIntegerField(default=6)
    next_review_date = models.DateField(blank=True, null=True)
    entry_criteria = models.TextField(blank=True)
    exit_criteria = models.TextField(blank=True)
    calibration_note = models.TextField(blank=True)
    development_strategy = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=~models.Q(code=""),
                name="unique_talent_pool_code",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if len(self.name.strip()) < 3:
            errors["name"] = "The talent pool name must be at least 3 characters."
        if self.review_frequency_months < 1:
            errors["review_frequency_months"] = "Review frequency must be at least one month."
        for field_name in ("department", "job_position"):
            relation = getattr(self, field_name, None)
            if relation and self.company_id and relation.company_id != self.company_id:
                errors[field_name] = "The pool relation must belong to the pool company."
        if self.job_position_id and self.department_id and self.job_position.department_id:
            if self.job_position.department_id != self.department_id:
                errors["job_position"] = "The job position must belong to the selected department."
        if self.source_cycle_id and self.source_cycle.company_id != self.company_id:
            errors["source_cycle"] = "The source cycle must belong to the pool company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class TalentPoolMember(TimeStampedModel):
    """Employee membership line for one talent pool."""

    class Status(models.TextChoices):
        NOMINATED = "nominated", "Nominated"
        ACTIVE = "active", "Active"
        DEVELOPMENT = "development", "In Development"
        READY = "ready", "Ready"
        GRADUATED = "graduated", "Graduated"
        REMOVED = "removed", "Removed"

    class Segment(models.TextChoices):
        STAR = "star", "Star / HiPo"
        SOLID_PERFORMER = "solid_performer", "Solid Performer"
        EMERGING = "emerging", "Emerging"
        SPECIALIST = "specialist", "Specialist"
        WATCHLIST = "watchlist", "Watchlist"
        RETENTION_RISK = "retention_risk", "Retention Risk"

    class NineBox(models.TextChoices):
        LOW_LOW = "low_perf_low_potential", "Low Performance / Low Potential"
        LOW_MEDIUM = "low_perf_med_potential", "Low Performance / Medium Potential"
        LOW_HIGH = "low_perf_high_potential", "Low Performance / High Potential"
        MEDIUM_LOW = "med_perf_low_potential", "Medium Performance / Low Potential"
        MEDIUM_MEDIUM = "med_perf_med_potential", "Medium Performance / Medium Potential"
        MEDIUM_HIGH = "med_perf_high_potential", "Medium Performance / High Potential"
        HIGH_LOW = "high_perf_low_potential", "High Performance / Low Potential"
        HIGH_MEDIUM = "high_perf_med_potential", "High Performance / Medium Potential"
        HIGH_HIGH = "high_perf_high_potential", "High Performance / High Potential"

    class Risk(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    pool = models.ForeignKey(TalentPool, on_delete=models.CASCADE, related_name="members")
    sequence = models.PositiveIntegerField(default=10)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="talent_pool_memberships")
    source_review = models.ForeignKey(
        PerformanceReview, on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_pool_memberships"
    )
    current_job_position = models.ForeignKey(
        "gsshop_hr.JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_pool_memberships"
    )
    current_department = models.ForeignKey(
        "gsshop_hr.Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="talent_pool_memberships"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NOMINATED)
    segment = models.CharField(max_length=24, choices=Segment.choices, default=Segment.EMERGING)
    nine_box_cell = models.CharField(max_length=32, choices=NineBox.choices, default=NineBox.MEDIUM_MEDIUM)
    performance_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    potential_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    readiness_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    retention_risk = models.CharField(max_length=16, choices=Risk.choices, default=Risk.MEDIUM)
    joined_date = models.DateField(blank=True, null=True)
    next_review_date = models.DateField(blank=True, null=True)
    entry_reason = models.TextField(blank=True)
    development_note = models.TextField(blank=True)

    class Meta:
        ordering = ["pool_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["pool", "employee"], name="unique_talent_pool_member_employee"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.pool_id and self.employee.company_id != self.pool.company_id:
            errors["employee"] = "The member employee must belong to the pool company."
        for field_name in ("current_job_position", "current_department"):
            relation = getattr(self, field_name, None)
            if relation and self.pool_id and relation.company_id != self.pool.company_id:
                errors[field_name] = "The member relation must belong to the pool company."
        if self.source_review_id:
            if self.source_review.company_id != self.pool.company_id:
                errors["source_review"] = "The source review must belong to the pool company."
            if self.source_review.employee_id != self.employee_id:
                errors["source_review"] = "The source review must belong to the member employee."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.pool.name} · {self.employee.name}"


class SuccessionPlan(TimeStampedModel):
    """Critical-role succession plan with an explicit successor bench."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_REVIEW = "in_review", "In Review"
        APPROVED = "approved", "Approved"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    class Criticality(models.TextChoices):
        STANDARD = "standard", "Standard"
        KEY_ROLE = "key_role", "Key Role"
        CRITICAL_ROLE = "critical_role", "Critical Role"
        EXECUTIVE = "executive", "Executive / Strategic"

    class Strategy(models.TextChoices):
        INTERNAL_SUCCESSOR = "internal_successor", "Internal Successor"
        BUILD_PIPELINE = "build_pipeline", "Build Talent Pipeline"
        EXTERNAL_HIRING = "external_hiring", "External Hiring Backup"
        INTERIM_COVERAGE = "interim_coverage", "Interim Coverage"

    class Risk(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="succession_plans")
    code = models.CharField(max_length=50, blank=True, default="")
    name = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    priority = models.CharField(
        max_length=16,
        choices=IndividualDevelopmentPlan.Priority.choices,
        default=IndividualDevelopmentPlan.Priority.HIGH,
    )
    department = models.ForeignKey(
        "gsshop_hr.Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="succession_plans"
    )
    target_job_position = models.ForeignKey(
        "gsshop_hr.JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="succession_plans"
    )
    incumbent = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="incumbent_succession_plans"
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="owned_succession_plans"
    )
    source_cycle = models.ForeignKey(
        PerformanceCycle, on_delete=models.SET_NULL, blank=True, null=True, related_name="succession_plans"
    )
    criticality = models.CharField(max_length=24, choices=Criticality.choices, default=Criticality.CRITICAL_ROLE)
    strategy = models.CharField(max_length=32, choices=Strategy.choices, default=Strategy.INTERNAL_SUCCESSOR)
    vacancy_risk = models.CharField(max_length=16, choices=Risk.choices, default=Risk.MEDIUM)
    minimum_performance_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    minimum_potential_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    minimum_readiness_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    minimum_rating = models.CharField(max_length=80, blank=True, default="")
    bench_strength_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    target_ready_date = models.DateField(blank=True, null=True)
    review_date = models.DateField(blank=True, null=True)
    qualification_note = models.TextField(blank=True)
    performance_signal_note = models.TextField(blank=True)
    business_impact_note = models.TextField(blank=True)
    next_action = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                condition=~models.Q(code=""),
                name="unique_succession_plan_code",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if len(self.name.strip()) < 3:
            errors["name"] = "The succession plan name must be at least 3 characters."
        for field_name in ("department", "target_job_position", "incumbent"):
            relation = getattr(self, field_name, None)
            if relation and self.company_id and relation.company_id != self.company_id:
                errors[field_name] = "The succession relation must belong to the plan company."
        if self.target_job_position_id and self.department_id and self.target_job_position.department_id:
            if self.target_job_position.department_id != self.department_id:
                errors["target_job_position"] = "The job position must belong to the selected department."
        if self.source_cycle_id and self.source_cycle.company_id != self.company_id:
            errors["source_cycle"] = "The source cycle must belong to the plan company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class SuccessionCandidate(TimeStampedModel):
    """Successor candidate line for one critical-role succession plan."""

    class CandidateRole(models.TextChoices):
        PRIMARY = "primary", "Primary Successor"
        BACKUP = "backup", "Backup Successor"
        EMERGENCY = "emergency", "Emergency Cover"
        PIPELINE = "pipeline", "Pipeline Candidate"

    class NominationStatus(models.TextChoices):
        NOMINATED = "nominated", "Nominated"
        CALIBRATING = "calibrating", "Calibrating"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        ON_HOLD = "on_hold", "On Hold"

    class Readiness(models.TextChoices):
        READY_NOW = "ready_now", "Ready Now"
        ONE_TO_TWO_YEARS = "one_to_two_years", "1-2 Years"
        DEVELOPING = "developing", "Need Development"
        WATCHLIST = "watchlist", "Watchlist"

    plan = models.ForeignKey(SuccessionPlan, on_delete=models.CASCADE, related_name="candidates")
    sequence = models.PositiveIntegerField(default=10)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="succession_candidates")
    current_job_position = models.ForeignKey(
        "gsshop_hr.JobPosition", on_delete=models.SET_NULL, blank=True, null=True, related_name="succession_candidates"
    )
    current_department = models.ForeignKey(
        "gsshop_hr.Department", on_delete=models.SET_NULL, blank=True, null=True, related_name="succession_candidates"
    )
    source_review = models.ForeignKey(
        PerformanceReview, on_delete=models.SET_NULL, blank=True, null=True, related_name="succession_candidates"
    )
    candidate_role = models.CharField(max_length=16, choices=CandidateRole.choices, default=CandidateRole.PIPELINE)
    nomination_status = models.CharField(
        max_length=16, choices=NominationStatus.choices, default=NominationStatus.NOMINATED
    )
    readiness_level = models.CharField(max_length=24, choices=Readiness.choices, default=Readiness.DEVELOPING)
    performance_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    potential_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    readiness_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    retention_risk = models.CharField(max_length=16, choices=SuccessionPlan.Risk.choices, default=SuccessionPlan.Risk.MEDIUM)
    nominated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="succession_nominations"
    )
    nomination_reason = models.TextField(blank=True)
    development_gap = models.TextField(blank=True)
    next_action = models.TextField(blank=True)

    class Meta:
        ordering = ["plan_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["plan", "employee"], name="unique_succession_plan_candidate"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.plan_id and self.employee.company_id != self.plan.company_id:
            errors["employee"] = "The candidate must belong to the succession plan company."
        for field_name in ("current_job_position", "current_department"):
            relation = getattr(self, field_name, None)
            if relation and self.plan_id and relation.company_id != self.plan.company_id:
                errors[field_name] = "The candidate relation must belong to the succession plan company."
        if self.source_review_id:
            if self.source_review.company_id != self.plan.company_id:
                errors["source_review"] = "The source review must belong to the plan company."
            if self.source_review.employee_id != self.employee_id:
                errors["source_review"] = "The source review must belong to the candidate employee."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.plan.name} · {self.employee.name}"


class FeedbackQuestion(TimeStampedModel):
    """Reusable company-scoped question for detailed 360 feedback answers."""

    class QuestionType(models.TextChoices):
        LIKERT = "likert", "Likert Scale"
        DESCRIPTIVE = "descriptive", "Descriptive Feedback"

    class AnswerDirection(models.TextChoices):
        HIGHER = "higher", "Higher is Better"
        LOWER = "lower", "Lower is Better"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="feedback_questions")
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    prompt = models.TextField()
    question_type = models.CharField(max_length=16, choices=QuestionType.choices, default=QuestionType.LIKERT)
    scale_points = models.PositiveSmallIntegerField(
        default=5,
        blank=True,
        null=True,
        validators=[MinValueValidator(2), MaxValueValidator(10)],
    )
    answer_direction = models.CharField(
        max_length=8,
        choices=AnswerDirection.choices,
        default=AnswerDirection.HIGHER,
    )
    option_labels = models.JSONField(default=dict, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_feedback_question_code"),
        ]

    def clean(self):
        super().clean()
        if self.question_type == self.QuestionType.DESCRIPTIVE:
            self.scale_points = None
            self.option_labels = {}
        elif self.scale_points is None:
            self.scale_points = 5
        elif not isinstance(self.option_labels, dict):
            raise ValidationError({"option_labels": "Answer options must be an object keyed by score point."})

    def __str__(self):
        return f"[{self.code}] {self.name}"


class FeedbackTemplate(TimeStampedModel):
    """Reusable questionnaire composition for 360 feedback requests."""

    class Purpose(models.TextChoices):
        FEEDBACK_360 = "feedback_360", "360 Feedback"
        MANAGER_REVIEW = "manager_review", "Manager Review"
        COMPETENCY_ASSESSMENT = "competency_assessment", "Competency Assessment"
        EMPLOYEE_SELF_ASSESSMENT = "employee_self_assessment", "Employee Self Assessment"

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="feedback_templates")
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    purpose = models.CharField(max_length=24, choices=Purpose.choices, default=Purpose.FEEDBACK_360)
    description = models.TextField(blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_feedback_template_code"),
        ]

    def clean(self):
        super().clean()
        if self.state == self.State.ACTIVE and not self.active:
            raise ValidationError({"active": "An active feedback template must remain enabled."})

    def validate_section_weights(self):
        if not self.sections.filter(weight__gt=0).exists():
            return
        total = self.sections.aggregate(total=Sum("weight"))["total"] or Decimal("0")
        if total != Decimal("100"):
            raise ValidationError(f"Feedback section weights must total 100 (currently {total}).")

    def validate_reviewer_rule_weights(self):
        if not self.reviewer_rules.filter(weight__gt=0, active=True).exists():
            return
        total = self.reviewer_rules.filter(active=True).aggregate(total=Sum("weight"))["total"] or Decimal("0")
        if total != Decimal("100"):
            raise ValidationError(f"Feedback reviewer rule weights must total 100 (currently {total}).")

    def __str__(self):
        return f"[{self.code}] {self.name}"


class FeedbackTemplateSection(TimeStampedModel):
    """Weighted section grouping for a reusable feedback questionnaire."""

    template = models.ForeignKey(FeedbackTemplate, on_delete=models.CASCADE, related_name="sections")
    sequence = models.PositiveIntegerField(default=10)
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["template_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["template", "code"], name="unique_feedback_template_section_code"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.template_id and self.template.state == FeedbackTemplate.State.ACTIVE:
            errors["template"] = "An active feedback template is immutable."
        if not self.code.strip():
            errors["code"] = "The feedback section code is required."
        if not self.name.strip():
            errors["name"] = "The feedback section name is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.template.code} · {self.name}"


class FeedbackTemplateReviewerRule(TimeStampedModel):
    """Reviewer-group limits and weight for a reusable feedback template."""

    class ReviewerGroup(models.TextChoices):
        MANAGER = "manager", "Manager"
        SUBORDINATE = "subordinate", "Subordinate"
        PEER = "peer", "Peer"

    template = models.ForeignKey(FeedbackTemplate, on_delete=models.CASCADE, related_name="reviewer_rules")
    reviewer_group = models.CharField(max_length=16, choices=ReviewerGroup.choices)
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    minimum_reviewers = models.PositiveSmallIntegerField(default=0)
    maximum_reviewers = models.PositiveSmallIntegerField(default=1)
    required = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["template_id", "reviewer_group", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["template", "reviewer_group"], name="unique_feedback_template_reviewer_group"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.template_id and self.template.state == FeedbackTemplate.State.ACTIVE:
            errors["template"] = "An active feedback template is immutable."
        if self.minimum_reviewers > self.maximum_reviewers:
            errors["minimum_reviewers"] = "Minimum reviewers cannot exceed maximum reviewers."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.template.code} · {self.get_reviewer_group_display()}"


class FeedbackTemplateLine(TimeStampedModel):
    template = models.ForeignKey(FeedbackTemplate, on_delete=models.CASCADE, related_name="lines")
    question = models.ForeignKey(FeedbackQuestion, on_delete=models.PROTECT, related_name="template_lines")
    section = models.ForeignKey(
        FeedbackTemplateSection,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="lines",
    )
    sequence = models.PositiveIntegerField(default=10)
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    comment_allowed = models.BooleanField(default=True)
    required = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["template_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["template", "question"], name="unique_feedback_template_question"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.template_id and self.question_id and self.template.company_id != self.question.company_id:
            errors["question"] = "The feedback question must belong to the template company."
        if self.template_id and self.template.state == FeedbackTemplate.State.ACTIVE:
            errors["template"] = "An active feedback template is immutable."
        if self.section_id and self.section.template_id != self.template_id:
            errors["section"] = "The feedback section must belong to the selected template."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.template.code} · {self.question.name}"


class PerformanceFeedbackRequest(TimeStampedModel):
    """Company-scoped 360 reviewer request with an immutable submitted response."""

    class ReviewerGroup(models.TextChoices):
        MANAGER = "manager", "Manager"
        SUBORDINATE = "subordinate", "Subordinate"
        PEER = "peer", "Peer"

    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        IN_PROGRESS = "in_progress", "In Progress"
        SUBMITTED = "submitted", "Submitted"
        DECLINED = "declined", "Declined"

    review = models.ForeignKey(PerformanceReview, on_delete=models.CASCADE, related_name="feedback_requests")
    reviewer = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="performance_feedback_requests")
    reviewer_group = models.CharField(max_length=16, choices=ReviewerGroup.choices, default=ReviewerGroup.PEER)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUESTED)
    score = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
    )
    response = models.TextField(blank=True)
    requested_at = models.DateTimeField(default=timezone.now, editable=False)
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at", "reviewer__name"]
        constraints = [
            models.UniqueConstraint(fields=["review", "reviewer"], name="unique_performance_feedback_reviewer"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.review_id and self.reviewer_id and self.review.company_id != self.reviewer.company_id:
            errors["reviewer"] = "The reviewer must belong to the review company."
        if self.review_id and self.reviewer_id and self.review.employee_id == self.reviewer_id:
            errors["reviewer"] = "The employee under review cannot review themselves."
        if self.status == self.Status.SUBMITTED and self.score is None and not self.response.strip():
            errors["response"] = "A submitted feedback request needs a score or response."
        if self.pk and type(self).objects.filter(pk=self.pk, status=self.Status.SUBMITTED).exists():
            errors["status"] = "Submitted feedback responses are immutable."
        if errors:
            raise ValidationError(errors)

    def apply_questionnaire_template(self):
        template = self.review.cycle.feedback_template
        if not template or template.state != FeedbackTemplate.State.ACTIVE:
            raise ValidationError("The feedback cycle must have an active questionnaire template.")
        if self.status == self.Status.SUBMITTED:
            raise ValidationError("Submitted feedback responses are immutable.")
        existing_question_ids = set(self.answers.values_list("question_id", flat=True))
        new_answers = []
        for line in template.lines.filter(active=True).select_related("question").iterator(chunk_size=200):
            if line.question_id in existing_question_ids:
                continue
            new_answers.append(PerformanceFeedbackAnswer(request=self, question=line.question))
        if new_answers:
            PerformanceFeedbackAnswer.objects.bulk_create(new_answers, ignore_conflicts=True)
        return len(new_answers)

    def prepare_submission(self):
        template = self.review.cycle.feedback_template
        if template and template.state == FeedbackTemplate.State.ACTIVE:
            answers_by_question = {
                answer.question_id: answer
                for answer in self.answers.select_related("question").iterator(chunk_size=200)
            }
            for line in template.lines.filter(active=True, required=True).select_related("question").iterator(chunk_size=200):
                answer = answers_by_question.get(line.question_id)
                if answer is None:
                    raise ValidationError(f"Answer the required feedback question: {line.question.name}.")
                if line.question.question_type == FeedbackQuestion.QuestionType.LIKERT and answer.score is None:
                    raise ValidationError(f"Score the required feedback question: {line.question.name}.")
                if line.question.question_type == FeedbackQuestion.QuestionType.DESCRIPTIVE and not answer.response.strip():
                    raise ValidationError(f"Answer the required feedback question: {line.question.name}.")
            if self.score is None:
                likert_scores = [
                    answer.score
                    for answer in answers_by_question.values()
                    if answer.question.question_type == FeedbackQuestion.QuestionType.LIKERT and answer.score is not None
                ]
                if likert_scores:
                    self.score = (sum(likert_scores, Decimal("0")) / len(likert_scores)).quantize(Decimal("0.01"))
        if self.score is None and not self.response.strip():
            raise ValidationError("Enter a score, response, or required questionnaire answers before submitting feedback.")
        return self

    def __str__(self):
        return f"{self.review.employee.name} · {self.reviewer.name} · {self.get_reviewer_group_display()}"


class PerformanceFeedbackAnswer(TimeStampedModel):
    """One detailed answer within a 360 feedback request."""

    request = models.ForeignKey(PerformanceFeedbackRequest, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(FeedbackQuestion, on_delete=models.PROTECT, related_name="feedback_answers")
    score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        blank=True,
        null=True,
        validators=[MinValueValidator(0), MaxValueValidator(10)],
    )
    response = models.TextField(blank=True)

    class Meta:
        ordering = ["request_id", "question__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["request", "question"], name="unique_feedback_answer_question"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.request_id and self.request.review.company_id != self.question.company_id:
            errors["question"] = "The feedback question must belong to the review company."
        if self.question_id and self.score is not None:
            if self.question.question_type == FeedbackQuestion.QuestionType.DESCRIPTIVE:
                errors["score"] = "A descriptive feedback question does not accept a score."
            elif self.question.scale_points is not None and self.score > self.question.scale_points:
                errors["score"] = "The score cannot exceed the question scale."
        if self.request_id and self.request.status == PerformanceFeedbackRequest.Status.SUBMITTED:
            errors["request"] = "Submitted feedback answers are immutable."
        if self.request_id and self.request.status == PerformanceFeedbackRequest.Status.SUBMITTED:
            if self.question.question_type == FeedbackQuestion.QuestionType.LIKERT and self.score is None:
                errors["score"] = "A Likert feedback answer requires a score before submission."
            if self.question.question_type == FeedbackQuestion.QuestionType.DESCRIPTIVE and not self.response.strip():
                errors["response"] = "A descriptive feedback answer requires a response before submission."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.request_id and self.request.status == PerformanceFeedbackRequest.Status.SUBMITTED:
            raise ValidationError("Submitted feedback answers are immutable.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.request.reviewer.name} · {self.question.name}"


class CalibrationRangeClass(TimeStampedModel):
    """Configurable score range for one calibration framework axis."""

    class Axis(models.TextChoices):
        X = "x", "X Axis"
        Y = "y", "Y Axis"

    framework = models.ForeignKey("CalibrationFramework", on_delete=models.CASCADE, related_name="range_classes")
    axis = models.CharField(max_length=1, choices=Axis.choices, default=Axis.X)
    sequence = models.PositiveIntegerField(default=10)
    name = models.CharField(max_length=120)
    min_score = models.DecimalField(max_digits=4, decimal_places=2, default=0)
    max_score = models.DecimalField(max_digits=4, decimal_places=2, default=5)

    class Meta:
        ordering = ["framework_id", "axis", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["framework", "axis", "sequence"], name="unique_calibration_range_sequence"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.min_score < 0 or self.max_score > 5:
            errors["min_score"] = "Calibration range scores must stay between 0 and 5."
        if self.max_score < self.min_score:
            errors["max_score"] = "The calibration range maximum must not be lower than its minimum."
        if self.framework_id and self.min_score <= self.max_score and not errors:
            overlapping = type(self).objects.filter(
                framework_id=self.framework_id,
                axis=self.axis,
                min_score__lte=self.max_score,
                max_score__gte=self.min_score,
            ).exclude(pk=self.pk)
            if overlapping.exists():
                errors["min_score"] = "Calibration ranges on one axis cannot overlap."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.framework.name} · {self.get_axis_display()} · {self.name}"


class CalibrationFramework(TimeStampedModel):
    class Dimension(models.TextChoices):
        FOUR_BOX = "4box", "4 Box"
        NINE_BOX = "9box", "9 Box"
        TWELVE_BOX = "12box", "12 Box"

    class AxisSource(models.TextChoices):
        PERFORMANCE = "performance", "Performance"
        COMPETENCY = "competency", "Competency"

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="calibration_frameworks")
    code = models.CharField(max_length=100)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    dimension = models.CharField(max_length=8, choices=Dimension.choices, default=Dimension.NINE_BOX)
    x_axis_source = models.CharField(max_length=16, choices=AxisSource.choices, default=AxisSource.PERFORMANCE)
    y_axis_source = models.CharField(max_length=16, choices=AxisSource.choices, default=AxisSource.COMPETENCY)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    approval_required = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_calibration_framework_code"),
        ]

    @property
    def grid(self):
        return {self.Dimension.FOUR_BOX: (2, 2), self.Dimension.NINE_BOX: (3, 3), self.Dimension.TWELVE_BOX: (3, 4)}.get(
            self.dimension, (3, 3)
        )

    def axis_range_index(self, axis, score):
        for index, range_class in enumerate(
            self.range_classes.filter(axis=axis).order_by("sequence", "min_score", "pk").iterator(chunk_size=100)
        ):
            if range_class.min_score <= score <= range_class.max_score:
                return index
        return None

    def clean(self):
        super().clean()
        if self.state == self.State.ACTIVE and not self.active:
            raise ValidationError({"active": "An active calibration framework must remain enabled."})

    def __str__(self):
        return f"[{self.code}] {self.name}"


class CalibrationBoxClass(TimeStampedModel):
    """Human-readable label and color for one calibration matrix cell."""

    framework = models.ForeignKey(CalibrationFramework, on_delete=models.CASCADE, related_name="box_classes")
    x_index = models.PositiveSmallIntegerField(default=0)
    y_index = models.PositiveSmallIntegerField(default=0)
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True)
    color = models.CharField(max_length=9, default="#43938F")
    sequence = models.PositiveIntegerField(default=10)

    class Meta:
        ordering = ["framework_id", "y_index", "x_index", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["framework", "x_index", "y_index"], name="unique_calibration_box_cell"),
        ]

    def clean(self):
        super().clean()
        columns, rows = self.framework.grid
        errors = {}
        if self.x_index >= columns:
            errors["x_index"] = "The X index is outside the framework grid."
        if self.y_index >= rows:
            errors["y_index"] = "The Y index is outside the framework grid."
        if not self.name.strip():
            errors["name"] = "The calibration box class name is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.framework.name} · {self.name}"


class CalibrationResult(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        FINALIZED = "finalized", "Finalized"

    framework = models.ForeignKey(CalibrationFramework, on_delete=models.PROTECT, related_name="results")
    review = models.ForeignKey(PerformanceReview, on_delete=models.PROTECT, related_name="calibration_results")
    x_score = models.DecimalField(max_digits=4, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(5)])
    y_score = models.DecimalField(max_digits=4, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(5)])
    box_index = models.PositiveSmallIntegerField(default=1, editable=False)
    box_label = models.CharField(max_length=80, blank=True, editable=False)
    box_color = models.CharField(max_length=9, blank=True, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    note = models.TextField(blank=True)
    finalized_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["framework_id", "review__employee__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["framework", "review"], name="unique_calibration_result_review"),
        ]

    def calculate_box(self):
        columns, rows = self.framework.grid
        x_bin = self.framework.axis_range_index(CalibrationRangeClass.Axis.X, self.x_score)
        y_bin = self.framework.axis_range_index(CalibrationRangeClass.Axis.Y, self.y_score)
        if x_bin is None:
            x_bin = min(columns - 1, int(float(self.x_score) / 5 * columns))
        if y_bin is None:
            y_bin = min(rows - 1, int(float(self.y_score) / 5 * rows))
        self.box_index = y_bin * columns + x_bin + 1
        box_class = self.framework.box_classes.filter(x_index=x_bin, y_index=y_bin).first()
        self.box_label = box_class.name if box_class else f"Box {self.box_index}"
        self.box_color = box_class.color if box_class else ""
        return self.box_index

    def derive_axis_scores(self):
        if self.review.status != PerformanceReview.Status.COMPLETED:
            raise ValidationError("Complete the performance review before deriving calibration scores.")

        def score_for(source):
            if source == CalibrationFramework.AxisSource.PERFORMANCE:
                return self.review.score
            return self.review.calculate_competency_score()

        x_score = score_for(self.framework.x_axis_source)
        y_score = score_for(self.framework.y_axis_source)
        if x_score is None or y_score is None:
            raise ValidationError("The selected calibration axes do not have enough review scores.")
        self.x_score = max(Decimal("0"), min(Decimal("5"), Decimal(str(x_score))))
        self.y_score = max(Decimal("0"), min(Decimal("5"), Decimal(str(y_score))))
        self.calculate_box()
        return self

    def clean(self):
        super().clean()
        errors = {}
        if self.framework_id and self.review_id and self.framework.company_id != self.review.company_id:
            errors["framework"] = "The calibration framework must belong to the review company."
        if self.state == self.State.FINALIZED and self.review_id and self.review.status != PerformanceReview.Status.COMPLETED:
            errors["review"] = "Only a completed performance review can be finalized for calibration."
        if self.framework_id and self.x_score is not None and self.y_score is not None:
            self.calculate_box()
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk, state=self.State.FINALIZED).exists():
            raise ValidationError("Finalized calibration results are immutable.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.review.employee.name} · {self.framework.name} · {self.box_label or 'Unclassified'}"


class CalibrationApproval(TimeStampedModel):
    """Approval audit record required by calibration frameworks that enable approval."""

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    result = models.OneToOneField(CalibrationResult, on_delete=models.CASCADE, related_name="approval")
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="submitted_calibration_approvals",
        editable=False,
    )
    submitted_at = models.DateTimeField(blank=True, null=True, editable=False)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="decided_calibration_approvals",
        editable=False,
    )
    decided_at = models.DateTimeField(blank=True, null=True, editable=False)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-submitted_at", "-pk"]

    def clean(self):
        super().clean()
        if self.result_id and not self.result.framework.approval_required:
            raise ValidationError("The calibration framework does not require approval.")
        if self.result_id and self.result.state == CalibrationResult.State.FINALIZED:
            raise ValidationError("Finalized calibration results cannot change approval.")

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk, state=self.State.APPROVED).exists():
            raise ValidationError("Approved calibration decisions are immutable.")
        if self.result_id and type(self.result).objects.filter(pk=self.result_id, state=CalibrationResult.State.FINALIZED).exists():
            raise ValidationError("Finalized calibration results cannot change approval.")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.result.review.employee.name} · {self.get_state_display()}"


class CalibrationAdjustment(TimeStampedModel):
    """Audited manual score adjustment for a draft calibration result."""

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPLIED = "applied", "Applied"

    result = models.ForeignKey(CalibrationResult, on_delete=models.CASCADE, related_name="adjustments")
    requested_x_score = models.DecimalField(max_digits=4, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(5)])
    requested_y_score = models.DecimalField(max_digits=4, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(5)])
    reason = models.TextField()
    previous_x_score = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True, editable=False)
    previous_y_score = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True, editable=False)
    previous_box_label = models.CharField(max_length=80, blank=True, editable=False)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    adjusted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="calibration_adjustments",
        editable=False,
    )
    adjusted_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def clean(self):
        super().clean()
        errors = {}
        if not self.reason.strip():
            errors["reason"] = "An adjustment reason is required."
        if self.state == self.State.APPLIED and self.result_id and self.result.state == CalibrationResult.State.FINALIZED:
            errors["result"] = "A finalized calibration result cannot be adjusted."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.result} · {self.get_state_display()}"
