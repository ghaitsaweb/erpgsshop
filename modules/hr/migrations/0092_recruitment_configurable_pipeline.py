from django.conf import settings
from django.db import migrations, models
from django.db.models import Q
from django.utils import timezone


def backfill_recruitment_pipeline(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    Application = apps.get_model("gsshop_hr", "RecruitmentApplication")
    Pipeline = apps.get_model("gsshop_hr", "RecruitmentPipeline")
    Stage = apps.get_model("gsshop_hr", "RecruitmentStage")
    History = apps.get_model("gsshop_hr", "RecruitmentStageHistory")
    stage_specs = (
        (10, "APPLIED", "Applied", "initial"),
        (20, "SCREENING", "Screening", "screening"),
        (30, "ASSESSMENT", "Assessment", "assessment"),
        (40, "INTERVIEW", "Interview", "interview"),
        (50, "OFFERING", "Offering", "offering"),
        (90, "HIRED", "Hired", "hired"),
        (100, "REJECTED", "Rejected", "rejected"),
        (110, "WITHDRAWN", "Withdrawn", "withdrawn"),
    )
    for company in Company.objects.all().iterator(chunk_size=200):
        pipeline, _created = Pipeline.objects.get_or_create(
            company_id=company.pk,
            code="DEFAULT",
            defaults={"name": "Default Recruitment Pipeline", "active": True},
        )
        stages = {}
        for sequence, code, name, category in stage_specs:
            stage, _created = Stage.objects.get_or_create(
                pipeline_id=pipeline.pk,
                code=code,
                defaults={
                    "name": name,
                    "sequence": sequence,
                    "category": category,
                    "is_initial": category == "initial",
                    "active": True,
                },
            )
            stages[category] = stage
        for application in Application.objects.filter(company_id=company.pk, pipeline__isnull=True).iterator(chunk_size=200):
            stage = stages.get("initial")
            status_map = {
                "applied": "initial",
                "screening": "screening",
                "interview": "interview",
                "offer": "offering",
                "hired": "hired",
                "rejected": "rejected",
                "withdrawn": "withdrawn",
            }
            stage = stages.get(status_map.get(application.status, "initial"), stage)
            entered_at = application.created_at or timezone.now()
            application.pipeline_id = pipeline.pk
            application.current_stage_id = stage.pk
            application.stage_entered_at = entered_at
            application.stage_sla_deadline = None
            application.outcome = "hired" if application.status == "hired" else "rejected" if application.status == "rejected" else "withdrawn" if application.status == "withdrawn" else "active"
            application.closed_at = entered_at if application.outcome != "active" else None
            application.save(update_fields=["pipeline", "current_stage", "stage_entered_at", "stage_sla_deadline", "outcome", "closed_at", "updated_at"])
            if not History.objects.filter(application_id=application.pk, to_stage_id=stage.pk, movement_type="initial").exists():
                History.objects.create(
                    application_id=application.pk,
                    company_id=company.pk,
                    to_stage_id=stage.pk,
                    movement_type="initial",
                    source="migration",
                    entered_at=entered_at,
                    snapshot={"status": application.status, "pipeline": pipeline.code, "stage": stage.code},
                )


class Migration(migrations.Migration):
    dependencies = [
        ("gsshop_hr", "0091_payrolldisbursement_payment_reference_length"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecruitmentPipeline",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=160)),
                ("description", models.TextField(blank=True)),
                ("active", models.BooleanField(default=True)),
                ("company", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="recruitment_pipelines", to="core.company")),
            ],
            options={
                "ordering": ["name", "code", "pk"],
            },
        ),
        migrations.CreateModel(
            name="RecruitmentStage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=160)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("category", models.CharField(choices=[("initial", "Initial"), ("screening", "Screening"), ("assessment", "Assessment"), ("interview", "Interview"), ("offering", "Offering"), ("hired", "Hired"), ("rejected", "Rejected"), ("withdrawn", "Withdrawn")], default="screening", max_length=20)),
                ("is_initial", models.BooleanField(default=False)),
                ("assessment_required", models.BooleanField(default=False)),
                ("assessment_type", models.CharField(blank=True, choices=[("technical", "Technical"), ("behavioral", "Behavioral"), ("language", "Language"), ("cognitive", "Cognitive"), ("other", "Other")], max_length=20)),
                ("passing_score", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("sla_days", models.PositiveIntegerField(blank=True, null=True)),
                ("active", models.BooleanField(default=True)),
                ("pipeline", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="stages", to="gsshop_hr.recruitmentpipeline")),
            ],
            options={"ordering": ["pipeline_id", "sequence", "pk"]},
        ),
        migrations.CreateModel(
            name="RecruitmentStageAssessment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=160)),
                ("provider", models.CharField(default="internal", max_length=80)),
                ("assessment_type", models.CharField(choices=[("technical", "Technical"), ("behavioral", "Behavioral"), ("language", "Language"), ("cognitive", "Cognitive"), ("other", "Other")], max_length=20)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("required", models.BooleanField(default=True)),
                ("active", models.BooleanField(default=True)),
                ("configuration", models.JSONField(blank=True, default=dict)),
                ("stage", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="assessment_configs", to="gsshop_hr.recruitmentstage")),
            ],
            options={"ordering": ["stage_id", "sequence", "pk"]},
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="pipeline",
            field=models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name="applications", to="gsshop_hr.recruitmentpipeline"),
        ),
        migrations.AddField(
            model_name="recruitmentapplication",
            name="current_stage",
            field=models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name="applications", to="gsshop_hr.recruitmentstage"),
        ),
        migrations.AddField(model_name="recruitmentapplication", name="assessment_type", field=models.CharField(blank=True, max_length=100)),
        migrations.AddField(model_name="recruitmentapplication", name="proposed_salary", field=models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
        migrations.AddField(model_name="recruitmentapplication", name="offer_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="recruitmentapplication", name="offer_accepted", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="recruitmentapplication", name="start_date", field=models.DateField(blank=True, null=True)),
        migrations.AddField(model_name="recruitmentapplication", name="stage_entered_at", field=models.DateTimeField(default=timezone.now, editable=False)),
        migrations.AddField(model_name="recruitmentapplication", name="stage_sla_deadline", field=models.DateTimeField(blank=True, editable=False, null=True)),
        migrations.AddField(model_name="recruitmentapplication", name="outcome", field=models.CharField(choices=[("active", "Active"), ("withdrawn", "Withdrawn"), ("rejected", "Rejected"), ("hired", "Hired")], default="active", max_length=16)),
        migrations.AddField(model_name="recruitmentapplication", name="closed_at", field=models.DateTimeField(blank=True, editable=False, null=True)),
        migrations.CreateModel(
            name="RecruitmentStageHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("movement_type", models.CharField(default="next", max_length=16)),
                ("source", models.CharField(default="manual", max_length=16)),
                ("reason", models.TextField(blank=True)),
                ("entered_at", models.DateTimeField(default=timezone.now)),
                ("sla_deadline", models.DateTimeField(blank=True, null=True)),
                ("snapshot", models.JSONField(blank=True, default=dict)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name="recruitment_stage_movements", to=settings.AUTH_USER_MODEL)),
                ("application", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="stage_history", to="gsshop_hr.recruitmentapplication")),
                ("company", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="recruitment_stage_history", to="core.company")),
                ("from_stage", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name="outgoing_history", to="gsshop_hr.recruitmentstage")),
                ("to_stage", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="incoming_history", to="gsshop_hr.recruitmentstage")),
            ],
            options={"ordering": ["-entered_at", "-pk"]},
        ),
        migrations.CreateModel(
            name="RecruitmentApplicationAssessment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("assessment_key", models.CharField(max_length=128)),
                ("name", models.CharField(max_length=160)),
                ("provider", models.CharField(default="internal", max_length=80)),
                ("assessment_type", models.CharField(choices=[("technical", "Technical"), ("behavioral", "Behavioral"), ("language", "Language"), ("cognitive", "Cognitive"), ("other", "Other")], max_length=20)),
                ("status", models.CharField(choices=[("queued", "Queued"), ("processing", "Processing"), ("assigned", "Assigned"), ("in_progress", "In Progress"), ("submitted", "Submitted"), ("passed", "Passed"), ("failed", "Failed"), ("cancelled", "Cancelled")], default="queued", max_length=16)),
                ("passing_score", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("score", models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True)),
                ("assessment_url", models.URLField(blank=True, max_length=2048)),
                ("external_reference", models.CharField(blank=True, max_length=255)),
                ("queued_at", models.DateTimeField(default=timezone.now, editable=False)),
                ("assigned_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("attempt_count", models.PositiveIntegerField(default=0, editable=False)),
                ("last_error", models.TextField(blank=True, editable=False)),
                ("result_payload", models.JSONField(blank=True, default=dict, editable=False)),
                ("application", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="assessments", to="gsshop_hr.recruitmentapplication")),
                ("company", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="recruitment_assessments", to="core.company")),
                ("configuration", models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name="assignments", to="gsshop_hr.recruitmentstageassessment")),
                ("stage", models.ForeignKey(on_delete=models.deletion.PROTECT, related_name="application_assessments", to="gsshop_hr.recruitmentstage")),
            ],
            options={"ordering": ["application_id", "stage_id", "assessment_key", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentpipeline",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="unique_hr_recruitment_pipeline_code"),
        ),
        migrations.AddConstraint(
            model_name="recruitmentstage",
            constraint=models.UniqueConstraint(fields=("pipeline", "code"), name="unique_hr_recruitment_stage_code"),
        ),
        migrations.AddConstraint(
            model_name="recruitmentstage",
            constraint=models.UniqueConstraint(fields=("pipeline", "sequence"), name="unique_hr_recruitment_stage_sequence"),
        ),
        migrations.AddConstraint(
            model_name="recruitmentstage",
            constraint=models.UniqueConstraint(condition=Q(is_initial=True, active=True), fields=("pipeline",), name="unique_active_hr_recruitment_initial_stage"),
        ),
        migrations.AddConstraint(
            model_name="recruitmentstageassessment",
            constraint=models.UniqueConstraint(fields=("stage", "code"), name="unique_hr_recruitment_stage_assessment"),
        ),
        migrations.AddConstraint(
            model_name="recruitmentapplicationassessment",
            constraint=models.UniqueConstraint(fields=("application", "stage", "assessment_key"), name="unique_hr_recruit_application_assessment"),
        ),
        migrations.AddIndex(model_name="recruitmentpipeline", index=models.Index(fields=["company", "active", "name"], name="hr_recruit_pipeline_idx")),
        migrations.AddIndex(model_name="recruitmentstage", index=models.Index(fields=["pipeline", "active", "sequence"], name="hr_recruit_stage_order_idx")),
        migrations.AddIndex(model_name="recruitmentstageassessment", index=models.Index(fields=["stage", "active", "sequence"], name="hr_recruit_stage_assess_idx")),
        migrations.AddIndex(model_name="recruitmentapplication", index=models.Index(fields=["pipeline", "current_stage", "stage_entered_at"], name="hr_recruit_app_stage_idx")),
        migrations.AddIndex(model_name="recruitmentstagehistory", index=models.Index(fields=["company", "application", "entered_at"], name="hr_recruit_stage_hist_idx")),
        migrations.AddIndex(model_name="recruitmentapplicationassessment", index=models.Index(fields=["company", "status", "queued_at"], name="hr_recruit_assess_queue_idx")),
        migrations.RunPython(backfill_recruitment_pipeline, migrations.RunPython.noop),
    ]
