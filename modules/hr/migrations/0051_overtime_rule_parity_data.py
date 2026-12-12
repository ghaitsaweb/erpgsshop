from decimal import Decimal

from django.db import migrations


INDONESIA_TIERS = (
    (10, "Workday - 1st hour", "workday", "0", "1", "1.5"),
    (20, "Workday - subsequent hours", "workday", "1", "4", "2"),
    (30, "Rest day - hours 1-7", "rest_day", "0", "7", "2"),
    (40, "Rest day - 8th hour", "rest_day", "7", "8", "3"),
    (50, "Rest day - 9th-10th hour", "rest_day", "8", "10", "4"),
    (60, "Rest day (5 days working) - hours 1-8", "rest_day_5_working", "0", "8", "2"),
    (70, "Rest day (5 days working) - 9th hour", "rest_day_5_working", "8", "9", "3"),
    (80, "Rest day (5 days working) - 10th-11th hour", "rest_day_5_working", "9", "11", "4"),
    (90, "Rest day (6 days working) - hours 1-7", "rest_day_6_working", "0", "7", "2"),
    (100, "Rest day (6 days working) - 8th hour", "rest_day_6_working", "7", "8", "3"),
    (110, "Rest day (6 days working) - 9th-10th hour", "rest_day_6_working", "8", "10", "4"),
    (120, "Public holiday - hours 1-7", "public_holiday", "0", "7", "2"),
    (130, "Public holiday - 8th hour", "public_holiday", "7", "8", "3"),
    (140, "Public holiday - 9th-10th hour", "public_holiday", "8", "10", "4"),
)


def forward(apps, schema_editor):
    Company = apps.get_model("core", "Company")
    OvertimeRule = apps.get_model("gsshop_hr", "OvertimeRule")
    OvertimeRuleTier = apps.get_model("gsshop_hr", "OvertimeRuleTier")

    last_rule_id = 0
    while True:
        rules = list(OvertimeRule.objects.filter(pk__gt=last_rule_id).order_by("pk")[:500])
        if not rules:
            break
        tiers = []
        for rule in rules:
            maximum = max(rule.maximum_hours or Decimal("0"), Decimal("0"))
            rule.minimum_time = rule.minimum_minutes or 0
            rule.ot_max_daily = maximum
            rule.use_ot_limitation = maximum > 0
            tier_end = maximum if maximum > 0 else Decimal("1")
            tiers.extend(
                [
                    OvertimeRuleTier(
                        overtime_rule_id=rule.pk,
                        sequence=10,
                        name="Legacy Workday Overtime",
                        day_type="workday",
                        hour_from=0,
                        hour_to=tier_end,
                        multiplier=rule.weekday_multiplier,
                    ),
                    OvertimeRuleTier(
                        overtime_rule_id=rule.pk,
                        sequence=20,
                        name="Legacy Rest Day Overtime",
                        day_type="rest_day",
                        hour_from=0,
                        hour_to=tier_end,
                        multiplier=rule.weekend_multiplier,
                    ),
                ]
            )
        OvertimeRule.objects.bulk_update(
            rules,
            ["minimum_time", "ot_max_daily", "use_ot_limitation"],
            batch_size=500,
        )
        OvertimeRuleTier.objects.bulk_create(tiers, batch_size=500)
        last_rule_id = rules[-1].pk

    last_company_id = 0
    preset_name = "Indonesia Government Overtime (PP 35/2021)"
    while True:
        company_ids = list(
            Company.objects.filter(pk__gt=last_company_id)
            .order_by("pk")
            .values_list("pk", flat=True)[:500]
        )
        if not company_ids:
            break
        existing_company_ids = set(
            OvertimeRule.objects.filter(company_id__in=company_ids, name=preset_name)
            .order_by()
            .values_list("company_id", flat=True)
        )
        OvertimeRule.objects.bulk_create(
            [
                OvertimeRule(
                    company_id=company_id,
                    name=preset_name,
                    code="ID-OT",
                    use_localization_preset=True,
                    use_ot_limitation=True,
                    ot_max_daily=Decimal("4"),
                    ot_max_weekly=Decimal("18"),
                    minimum_time=0,
                )
                for company_id in company_ids
                if company_id not in existing_company_ids
            ],
            batch_size=500,
            ignore_conflicts=True,
        )
        presets = list(
            OvertimeRule.objects.filter(company_id__in=company_ids, name=preset_name).order_by("pk")
        )
        configured_ids = set(
            OvertimeRuleTier.objects.filter(overtime_rule_id__in=[rule.pk for rule in presets])
            .order_by()
            .values_list("overtime_rule_id", flat=True)
            .distinct()
        )
        OvertimeRuleTier.objects.bulk_create(
            [
                OvertimeRuleTier(
                    overtime_rule_id=preset.pk,
                    sequence=sequence,
                    name=name,
                    day_type=day_type,
                    hour_from=Decimal(hour_from),
                    hour_to=Decimal(hour_to),
                    multiplier=Decimal(multiplier),
                )
                for preset in presets
                if preset.pk not in configured_ids
                for sequence, name, day_type, hour_from, hour_to, multiplier in INDONESIA_TIERS
            ],
            batch_size=500,
        )
        last_company_id = company_ids[-1]


def reverse(apps, schema_editor):
    OvertimeRule = apps.get_model("gsshop_hr", "OvertimeRule")
    OvertimeRuleTier = apps.get_model("gsshop_hr", "OvertimeRuleTier")
    OvertimeRule.objects.filter(
        code="ID-OT",
        use_localization_preset=True,
        name="Indonesia Government Overtime (PP 35/2021)",
    ).delete()
    last_rule_id = 0
    while True:
        rules = list(OvertimeRule.objects.filter(pk__gt=last_rule_id).order_by("pk")[:500])
        if not rules:
            break
        tiers_by_rule = {}
        for tier in OvertimeRuleTier.objects.filter(
            overtime_rule_id__in=[rule.pk for rule in rules]
        ).order_by("overtime_rule_id", "sequence", "pk"):
            tiers_by_rule.setdefault(tier.overtime_rule_id, []).append(tier)
        for rule in rules:
            tiers = tiers_by_rule.get(rule.pk, [])
            workday = next((tier for tier in tiers if tier.day_type == "workday"), None)
            rest_day = next((tier for tier in tiers if tier.day_type == "rest_day"), None)
            rule.minimum_minutes = rule.minimum_time or 0
            rule.maximum_hours = rule.ot_max_daily or 0
            if workday:
                rule.weekday_multiplier = workday.multiplier
            if rest_day:
                rule.weekend_multiplier = rest_day.multiplier
        OvertimeRule.objects.bulk_update(
            rules,
            ["minimum_minutes", "maximum_hours", "weekday_multiplier", "weekend_multiplier"],
            batch_size=500,
        )
        last_rule_id = rules[-1].pk


class Migration(migrations.Migration):
    dependencies = [("gsshop_hr", "0050_overtime_rule_parity_schema")]

    operations = [
        migrations.RunPython(forward, reverse, elidable=False),
    ]
