import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("gsshop_hr", "0069_recruitment_core_vertical_slice"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecruitmentScorecardTemplate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=160)),
                ("description", models.TextField(blank=True)),
                ("version", models.PositiveIntegerField(default=1)),
                ("status", models.CharField(choices=[("draft", "Draft"), ("active", "Active"), ("archived", "Archived")], default="draft", max_length=16)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_scorecard_templates", to="core.company")),
                ("superseded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="supersedes", to="gsshop_hr.recruitmentscorecardtemplate")),
            ],
            options={"ordering": ["name", "version", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentscorecardtemplate",
            constraint=models.UniqueConstraint(fields=("company", "code", "version"), name="unique_recruit_scorecard_version"),
        ),
        migrations.AddIndex(
            model_name="recruitmentscorecardtemplate",
            index=models.Index(fields=["company", "status", "code"], name="hr_recruit_scorecard_idx"),
        ),
        migrations.CreateModel(
            name="RecruitmentScorecardCriterion",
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
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="recruitment_scorecard_criteria", to="core.company")),
                ("template", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="criteria", to="gsshop_hr.recruitmentscorecardtemplate")),
            ],
            options={"ordering": ["template", "sequence", "pk"]},
        ),
        migrations.AddConstraint(
            model_name="recruitmentscorecardcriterion",
            constraint=models.UniqueConstraint(fields=("template", "label"), name="unique_recruit_scorecard_criterion"),
        ),
        migrations.AddIndex(
            model_name="recruitmentscorecardcriterion",
            index=models.Index(fields=["company", "template", "sequence"], name="hr_recruit_scorecrit_idx"),
        ),
    ]
