import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0070_recruitment_scorecard_rubric"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecruitmentInterviewPanel",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=160)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("waiting_inputs", "Waiting for Interviewer Inputs"), ("ready_for_review", "Ready for Review"), ("finalized", "Finalized"), ("cancelled", "Cancelled")], default="draft", max_length=20)),
                ("shared_note", models.TextField(blank=True)),
                ("finalized_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("cancel_reason", models.TextField(blank=True)),
                ("application", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="scorecard_panels", to="gsshop_hr.recruitmentapplication")),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_interview_panels", to="core.company")),
                ("interview", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="scorecard_panels", to="gsshop_hr.recruitmentinterview")),
                ("panel_chair", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_scorecard_chairs", to=settings.AUTH_USER_MODEL)),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="interview_panels", to="gsshop_hr.recruitmentscorecardtemplate")),
                ("finalized_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="recruitment_scorecard_finalized_panels", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentinterviewpanel",
            constraint=models.UniqueConstraint(condition=models.Q(status__in=["draft", "waiting_inputs", "ready_for_review"]), fields=("application", "template"), name="unique_active_recruit_interview_panel"),
        ),
        migrations.AddIndex(
            model_name="recruitmentinterviewpanel",
            index=models.Index(fields=["company", "status", "created_at"], name="hr_recruit_panel_status_idx"),
        ),
        migrations.CreateModel(
            name="RecruitmentInterviewPanelCriterion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("label", models.CharField(max_length=160)),
                ("weight", models.PositiveSmallIntegerField(default=0, validators=[django.core.validators.MaxValueValidator(100)])),
                ("minimum_score", models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)])),
                ("is_required", models.BooleanField(default=True)),
                ("rubric", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_panel_criteria", to="core.company")),
                ("panel", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="criteria", to="gsshop_hr.recruitmentinterviewpanel")),
                ("source_criterion", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="panel_snapshots", to="gsshop_hr.recruitmentscorecardcriterion")),
            ],
            options={"ordering": ["panel", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentinterviewpanelcriterion",
            constraint=models.UniqueConstraint(fields=("panel", "label"), name="unique_recruit_panel_criterion"),
        ),
        migrations.CreateModel(
            name="RecruitmentInterviewPanelMember",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("is_required", models.BooleanField(default=True)),
                ("participation_status", models.CharField(choices=[("pending", "Pending"), ("submitted", "Submitted"), ("skipped", "Skipped"), ("not_attended", "Not Attended"), ("excused", "Excused")], default="pending", max_length=20)),
                ("participation_reason", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_panel_members", to="core.company")),
                ("interviewer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_scorecard_memberships", to=settings.AUTH_USER_MODEL)),
                ("panel", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="members", to="gsshop_hr.recruitmentinterviewpanel")),
            ],
            options={"ordering": ["panel", "interviewer_id", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentinterviewpanelmember",
            constraint=models.UniqueConstraint(fields=("panel", "interviewer"), name="unique_recruit_panel_member"),
        ),
        migrations.CreateModel(
            name="RecruitmentInterviewEvaluation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("submitted", "Submitted")], default="draft", max_length=16)),
                ("recommendation", models.CharField(blank=True, choices=[("strong_hire", "Strong Hire"), ("hire", "Hire"), ("lean_hire", "Lean Hire"), ("lean_no_hire", "Lean No Hire"), ("no_hire", "No Hire")], max_length=20)),
                ("overall_note", models.TextField(blank=True)),
                ("submitted_at", models.DateTimeField(blank=True, editable=False, null=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_interview_evaluations", to="core.company")),
                ("member", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="evaluation", to="gsshop_hr.recruitmentinterviewpanelmember")),
                ("panel", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="evaluations", to="gsshop_hr.recruitmentinterviewpanel")),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
        migrations.AddIndex(
            model_name="recruitmentinterviewevaluation",
            index=models.Index(fields=["company", "status", "created_at"], name="hr_recruit_eval_status_idx"),
        ),
        migrations.CreateModel(
            name="RecruitmentInterviewEvaluationLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("score", models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)])),
                ("score_state", models.CharField(blank=True, choices=[("not_observed", "Not Observed"), ("not_applicable", "Not Applicable"), ("recused", "Recused")], max_length=20)),
                ("note", models.TextField(blank=True)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_evaluation_lines", to="core.company")),
                ("criterion", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="evaluation_lines", to="gsshop_hr.recruitmentinterviewpanelcriterion")),
                ("evaluation", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="gsshop_hr.recruitmentinterviewevaluation")),
            ],
            options={"ordering": ["criterion__sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentinterviewevaluationline",
            constraint=models.UniqueConstraint(fields=("evaluation", "criterion"), name="unique_recruit_evaluation_line"),
        ),
    ]
