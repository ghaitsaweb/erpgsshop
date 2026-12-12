# Generated for the HMX Overtime Rules parity slice.

from decimal import Decimal

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


DAY_TYPE_CHOICES = [
    ("workday", "Workday"),
    ("rest_day", "Rest Day"),
    ("rest_day_5_working", "Rest Day (5 Days working)"),
    ("rest_day_6_working", "Rest Day (6 Days working)"),
    ("public_holiday", "Public Holiday"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0019_company_logo"),
        ("gsshop_hr", "0049_lifecycle_fractional_progress"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="overtimerule",
            options={"ordering": ["name", "pk"]},
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="allow_auto_ot_from_request",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="code",
            field=models.CharField(blank=True, max_length=30),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="compensation_interval",
            field=models.PositiveIntegerField(
                blank=True,
                default=10,
                help_text="Duration to which one fixed-compensation amount applies.",
                null=True,
                verbose_name="Compensation Interval (Minutes)",
            ),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="compensation_method",
            field=models.CharField(
                choices=[
                    ("rate_based", "Rate Based"),
                    ("fixed_compensation", "Fixed Compensation"),
                    ("flat_rate", "Flat Rate"),
                ],
                default="rate_based",
                help_text=(
                    "Rate Based uses multiplier tiers; Fixed Compensation pays an amount per interval; "
                    "Flat Rate pays once per configured day type."
                ),
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="deduct_break_from_ot",
            field=models.BooleanField(default=True, verbose_name="Deduct Break from OT Hours"),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="filter_day_type",
            field=models.CharField(
                choices=[("all", "All"), *DAY_TYPE_CHOICES],
                default="all",
                editable=False,
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="minimum_time",
            field=models.PositiveIntegerField(
                blank=True,
                default=0,
                help_text="Minimum overtime minutes before counting.",
                null=True,
                verbose_name="Minimum Time (Minutes)",
            ),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="ot_max_daily",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                blank=True,
                max_digits=7,
                null=True,
                validators=[django.core.validators.MinValueValidator(Decimal("0"))],
                verbose_name="Max OT per Day (hrs)",
            ),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="ot_max_weekly",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                blank=True,
                max_digits=7,
                null=True,
                validators=[django.core.validators.MinValueValidator(Decimal("0"))],
                verbose_name="Max OT per Week (hrs)",
            ),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="ot_max_monthly",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                blank=True,
                max_digits=7,
                null=True,
                validators=[django.core.validators.MinValueValidator(Decimal("0"))],
                verbose_name="Max OT per Month (hrs)",
            ),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="use_localization_preset",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="use_ot_limitation",
            field=models.BooleanField(default=False, verbose_name="Use Overtime Limitation"),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="use_overtime_break",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="use_overtime_meal",
            field=models.BooleanField(default=False, verbose_name="Use Overtime Meal Allowance"),
        ),
        migrations.AddField(
            model_name="overtimerule",
            name="use_overtime_rounding",
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name="overtimerule",
            name="name",
            field=models.CharField(max_length=120, verbose_name="Rule Name"),
        ),
        migrations.AddField(
            model_name="workpattern",
            name="overtime_rule",
            field=models.ForeignKey(
                blank=True,
                help_text="Overtime policy applied to employees using this pattern.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="work_patterns",
                to="gsshop_hr.overtimerule",
            ),
        ),
        migrations.CreateModel(
            name="OvertimeRuleTier",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("name", models.CharField(max_length=120, verbose_name="Tier Name")),
                ("day_type", models.CharField(choices=DAY_TYPE_CHOICES, max_length=20)),
                ("hour_from", models.DecimalField(decimal_places=2, default=0, max_digits=7)),
                ("hour_to", models.DecimalField(decimal_places=2, help_text="Cumulative upper hour for this tier.", max_digits=7)),
                ("multiplier", models.DecimalField(decimal_places=3, max_digits=7)),
                ("overtime_rule", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rate_tiers", to="gsshop_hr.overtimerule")),
            ],
            options={"ordering": ["sequence", "pk"]},
        ),
        migrations.CreateModel(
            name="OvertimeBreakTier",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("min_hours", models.DecimalField(blank=True, decimal_places=2, default=0, max_digits=7, null=True)),
                ("break_duration", models.PositiveIntegerField(default=0, verbose_name="Break Duration (min)")),
                ("overtime_rule", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="break_tiers", to="gsshop_hr.overtimerule")),
            ],
            options={"ordering": ["min_hours", "pk"]},
        ),
        migrations.CreateModel(
            name="OvertimeMealTier",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("min_hours", models.DecimalField(blank=True, decimal_places=2, default=0, max_digits=7, null=True)),
                ("allowance_amount", models.DecimalField(decimal_places=2, default=0, max_digits=18)),
                ("overtime_rule", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="meal_tiers", to="gsshop_hr.overtimerule")),
            ],
            options={"ordering": ["min_hours", "pk"]},
        ),
        migrations.CreateModel(
            name="OvertimeRoundingTier",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("sequence", models.PositiveIntegerField(default=10)),
                ("minute_from", models.PositiveSmallIntegerField(verbose_name="From (Minutes)")),
                ("minute_to", models.PositiveSmallIntegerField(verbose_name="To (Minutes)")),
                ("rounded_to", models.DecimalField(decimal_places=3, default=0, help_text="Rounded hour value between 0 and 1.", max_digits=4)),
                ("overtime_rule", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rounding_tiers", to="gsshop_hr.overtimerule")),
            ],
            options={"ordering": ["sequence", "pk"]},
        ),
        migrations.CreateModel(
            name="OvertimeFixedLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("day_type", models.CharField(choices=DAY_TYPE_CHOICES, max_length=20)),
                ("amount", models.DecimalField(blank=True, decimal_places=2, default=0, max_digits=18, null=True)),
                ("overtime_rule", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="fixed_lines", to="gsshop_hr.overtimerule")),
            ],
            options={"ordering": ["day_type", "pk"]},
        ),
        migrations.CreateModel(
            name="OvertimeFlatLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("day_type", models.CharField(choices=DAY_TYPE_CHOICES, max_length=20)),
                ("amount", models.DecimalField(blank=True, decimal_places=2, default=0, max_digits=18, null=True)),
                ("overtime_rule", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="flat_lines", to="gsshop_hr.overtimerule")),
            ],
            options={"ordering": ["day_type", "pk"]},
        ),
        migrations.AddIndex(
            model_name="overtimerule",
            index=models.Index(fields=["company", "active", "name"], name="hr_ot_rule_company_idx"),
        ),
        migrations.AddConstraint(model_name="overtimerule", constraint=models.CheckConstraint(condition=models.Q(ot_max_daily__gte=0), name="hr_ot_rule_daily_limit_nonnegative")),
        migrations.AddConstraint(model_name="overtimerule", constraint=models.CheckConstraint(condition=models.Q(ot_max_weekly__gte=0), name="hr_ot_rule_weekly_limit_nonnegative")),
        migrations.AddConstraint(model_name="overtimerule", constraint=models.CheckConstraint(condition=models.Q(ot_max_monthly__gte=0), name="hr_ot_rule_monthly_limit_nonnegative")),
        migrations.AddConstraint(model_name="overtimebreaktier", constraint=models.CheckConstraint(condition=models.Q(min_hours__gte=0), name="hr_ot_break_min_nonnegative")),
        migrations.AddConstraint(model_name="overtimefixedline", constraint=models.UniqueConstraint(fields=("overtime_rule", "day_type"), name="hr_ot_fixed_unique_day_type")),
        migrations.AddConstraint(model_name="overtimefixedline", constraint=models.CheckConstraint(condition=models.Q(amount__gte=0), name="hr_ot_fixed_amount_nonnegative")),
        migrations.AddConstraint(model_name="overtimeflatline", constraint=models.UniqueConstraint(fields=("overtime_rule", "day_type"), name="hr_ot_flat_unique_day_type")),
        migrations.AddConstraint(model_name="overtimeflatline", constraint=models.CheckConstraint(condition=models.Q(amount__gte=0), name="hr_ot_flat_amount_nonnegative")),
        migrations.AddConstraint(model_name="overtimemealtier", constraint=models.CheckConstraint(condition=models.Q(min_hours__gte=0), name="hr_ot_meal_min_nonnegative")),
        migrations.AddConstraint(model_name="overtimemealtier", constraint=models.CheckConstraint(condition=models.Q(allowance_amount__gte=0), name="hr_ot_meal_amount_nonnegative")),
        migrations.AddConstraint(model_name="overtimeroundingtier", constraint=models.CheckConstraint(condition=models.Q(minute_from__lte=59), name="hr_ot_round_from_lte_59")),
        migrations.AddConstraint(model_name="overtimeroundingtier", constraint=models.CheckConstraint(condition=models.Q(minute_to__lte=59), name="hr_ot_round_to_lte_59")),
        migrations.AddConstraint(model_name="overtimeroundingtier", constraint=models.CheckConstraint(condition=models.Q(minute_to__gte=models.F("minute_from")), name="hr_ot_round_order")),
        migrations.AddConstraint(model_name="overtimeroundingtier", constraint=models.CheckConstraint(condition=models.Q(rounded_to__gte=0), name="hr_ot_round_value_nonnegative")),
        migrations.AddConstraint(model_name="overtimeroundingtier", constraint=models.CheckConstraint(condition=models.Q(rounded_to__lte=1), name="hr_ot_round_value_lte_1")),
        migrations.AddConstraint(model_name="overtimeruletier", constraint=models.CheckConstraint(condition=models.Q(hour_from__gte=0), name="hr_ot_tier_from_nonnegative")),
        migrations.AddConstraint(model_name="overtimeruletier", constraint=models.CheckConstraint(condition=models.Q(hour_to__gt=0), name="hr_ot_tier_to_positive")),
        migrations.AddConstraint(model_name="overtimeruletier", constraint=models.CheckConstraint(condition=models.Q(multiplier__gt=0), name="hr_ot_tier_multiplier_positive")),
    ]
