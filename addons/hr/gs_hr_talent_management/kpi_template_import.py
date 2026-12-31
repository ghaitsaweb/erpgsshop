"""HMX-compatible KPI Template workbook import owned by GS HR Talent Management."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .imports import (
    KPI_TEMPLATE_SHEETS,
    _choice_value,
    _questionnaire_boolean,
    _questionnaire_decimal,
    _questionnaire_integer,
    _questionnaire_rows,
    _questionnaire_text,
    _xlsx_workbook_bytes,
)
from .models import (
    TalentKPI,
    TalentKPIScoringClass,
    TalentKPITemplate,
    TalentKPITemplateLine,
)


def _kpi_template_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in KPI_TEMPLATE_SHEETS.items()}
    if include_example:
        rows_by_sheet["KPI Template"].append([
            "KPI-TPL-001", "Customer Service KPIs", "Example KPI template", "COMPANY-CODE", "", "likert", True,
        ])
        rows_by_sheet["KPI Template Lines"].append([
            "KPI-TPL-001", "KPI-001", 1, 100, "Exceeds Expectations", "likert", True,
        ])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code must match the active company; Branch Code is accepted for HMX workbook compatibility and is not stored in GS."],
        ["Template Code", "Use one business code per template and repeat it on every linked line."],
        ["KPI Code", "KPI Code must resolve to one active KPI Library record in the same company."],
        ["Target Level", "Likert lines require an active scoring-class name from the linked KPI. Numeric lines leave Target Level blank."],
        ["Weightage", "Active lines for each template must total 100%. Omitted existing lines are archived, not deleted."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def kpi_template_import_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _kpi_template_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="kpi-template-{suffix}.xlsx"'
    return response


def validate_kpi_template_import(company, content):
    sheets = _questionnaire_rows(content, expected_sheets=KPI_TEMPLATE_SHEETS, workbook_name="KPI Template Library")
    company_code = str(getattr(company, "code", "")).strip()
    templates = []
    template_codes = set()
    for row_number, row in sheets["KPI Template"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        code = _questionnaire_text(row["Template Code"], "Template Code", row_number, required=True, maximum=100).upper()
        if code in template_codes:
            raise ValidationError(f"Template Code {code} appears more than once.")
        template_codes.add(code)
        templates.append({
            "code": code,
            "name": _questionnaire_text(row["Template Name"], "Template Name", row_number, required=True),
            "description": _questionnaire_text(row["Description"], "Description", row_number, maximum=5000),
            "scoring_method": _choice_value(row["Scoring Method"], TalentKPI.ScoringMethod.choices, "Scoring Method", row_number),
            "active": _questionnaire_boolean(row["Active"], "Active", row_number),
        })
    if not templates:
        raise ValidationError("The workbook contains no KPI templates.")

    lines = []
    line_keys = set()
    line_orders = set()
    for row_number, row in sheets["KPI Template Lines"]:
        template_code = _questionnaire_text(row["Template Code"], "Template Code", row_number, required=True, maximum=100).upper()
        if template_code not in template_codes:
            raise ValidationError(f"Template Code {template_code} on row {row_number} was not found on the template sheet.")
        kpi_code = _questionnaire_text(row["KPI Code"], "KPI Code", row_number, required=True, maximum=100).upper()
        key = (template_code, kpi_code)
        if key in line_keys:
            raise ValidationError(f"KPI {kpi_code} appears more than once in template {template_code}.")
        line_keys.add(key)
        sequence = _questionnaire_integer(row["Line Order"], "Line Order", row_number, required=True, maximum=2147483647)
        if (template_code, sequence) in line_orders:
            raise ValidationError(f"Line Order {sequence} appears more than once in template {template_code}.")
        line_orders.add((template_code, sequence))
        lines.append({
            "template_code": template_code,
            "kpi_code": kpi_code,
            "sequence": sequence,
            "weight": _questionnaire_decimal(row["Weightage"], "Weightage", row_number, required=True),
            "target_level": _questionnaire_text(row["Target Level"], "Target Level", row_number, maximum=255),
            "scoring_method": _choice_value(row["Scoring Method"], TalentKPI.ScoringMethod.choices, "Scoring Method", row_number),
            "active": _questionnaire_boolean(row["Active"], "Active", row_number),
        })

    kpi_codes = {line["kpi_code"] for line in lines}
    kpis = {kpi.code.casefold(): kpi for kpi in TalentKPI.objects.filter(company=company, code__in=kpi_codes, active=True)}
    missing = sorted(code for code in kpi_codes if code.casefold() not in kpis)
    if missing:
        raise ValidationError(f"Unknown or inactive KPI Code(s): {', '.join(missing)}.")
    scoring_classes = TalentKPIScoringClass.objects.filter(
        kpi_id__in=[kpi.pk for kpi in kpis.values()], active=True
    ).order_by("kpi_id", "sequence", "pk")
    classes_by_kpi_name = {(item.kpi_id, item.name.casefold()): item for item in scoring_classes}
    lines_by_template = {}
    levels_by_template = {}
    templates_by_code = {template["code"]: template for template in templates}
    existing = {
        template.code: template
        for template in TalentKPITemplate.objects.filter(company=company, code__in=template_codes)
    }
    for line in lines:
        kpi = kpis[line["kpi_code"].casefold()]
        template = templates_by_code[line["template_code"]]
        if line["scoring_method"] != template["scoring_method"] or line["scoring_method"] != kpi.scoring_method:
            raise ValidationError(f"Scoring Method for KPI {line['kpi_code']} does not match its template and library.")
        levels_by_template.setdefault(line["template_code"], set()).add(kpi.level)
        if kpi.scoring_method == TalentKPI.ScoringMethod.LIKERT:
            if not line["target_level"]:
                raise ValidationError(f"Target Level is required for Likert KPI {line['kpi_code']}.")
            target = classes_by_kpi_name.get((kpi.pk, line["target_level"].casefold()))
            if target is None:
                raise ValidationError(f"Target Level {line['target_level']} is not an active class of KPI {line['kpi_code']}.")
            line.update(target_level_id=target.pk, target_level_description=target.description, kpi_target=Decimal("0.00"))
        else:
            if line["target_level"]:
                raise ValidationError(f"Target Level must be blank for numeric KPI {line['kpi_code']}.")
            if kpi.lower_bound is None or kpi.upper_bound is None or kpi.lower_bound >= kpi.upper_bound:
                raise ValidationError(f"Numeric KPI {line['kpi_code']} must have valid bounds before template import.")
            target = kpi.lower_bound if kpi.performance_direction == TalentKPI.Direction.LOWER else kpi.upper_bound
            line.update(target_level_id=None, target_level_description="", kpi_target=target)
        line.update(kpi_id=kpi.pk, kpi_description=kpi.description)
        lines_by_template.setdefault(line["template_code"], []).append(line)

    for template in templates:
        template_lines = lines_by_template.get(template["code"], [])
        if not template_lines:
            raise ValidationError(f"Template {template['code']} must contain at least one line.")
        levels = levels_by_template[template["code"]]
        if len(levels) != 1:
            raise ValidationError(f"All KPIs in template {template['code']} must use the same KPI level.")
        template["level"] = next(iter(levels))
        active_lines = [line for line in template_lines if line["active"]]
        if (
            not active_lines
            or (
                template["code"] not in existing
                and sum((line["weight"] for line in active_lines), Decimal("0")) != Decimal("100.00")
            )
        ):
            raise ValidationError(f"Active line weightage for template {template['code']} must total 100.00.")

    return {
        "kind": "kpi-template",
        "company_id": company.pk,
        "templates": templates,
        "lines": lines,
        "count": len(templates),
        "create_count": sum(template["code"] not in existing for template in templates),
        "update_count": sum(template["code"] in existing for template in templates),
    }


def kpi_template_import_preview_rows(payload):
    return [{"values": [row["code"], row["name"], row["level"], row["scoring_method"]]} for row in payload.get("templates", [])]


@transaction.atomic
def apply_kpi_template_import(company, payload):
    if payload.get("kind") != "kpi-template" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated KPI template import no longer matches the selected company.")
    template_rows = payload.get("templates") or []
    line_rows = payload.get("lines") or []
    codes = [row["code"] for row in template_rows]
    existing = {template.code: template for template in TalentKPITemplate.objects.select_for_update().filter(company=company, code__in=codes)}
    kpi_ids = {row["kpi_id"] for row in line_rows}
    kpis = {kpi.pk: kpi for kpi in TalentKPI.objects.filter(company=company, pk__in=kpi_ids, active=True)}
    if len(kpis) != len(kpi_ids):
        raise ValidationError("One or more KPI lines are no longer active in the selected company.")
    target_level_ids = {row["target_level_id"] for row in line_rows if row["target_level_id"]}
    target_levels = {item.pk: item for item in TalentKPIScoringClass.objects.select_related("kpi").filter(pk__in=target_level_ids, kpi_id__in=kpi_ids, active=True)}
    if len(target_levels) != len(target_level_ids):
        raise ValidationError("One or more KPI target levels are no longer active.")

    now = timezone.now()
    creates, updates = [], []
    for row in template_rows:
        target = existing.get(row["code"])
        if target is None:
            target = TalentKPITemplate(company=company, code=row["code"])
            creates.append(target)
        for field in ("name", "description", "level", "scoring_method", "active"):
            setattr(target, field, row[field])
        target.updated_at = now
        if target.pk:
            updates.append(target)
    for template in creates + updates:
        template.full_clean()
    if creates:
        TalentKPITemplate.objects.bulk_create(creates, batch_size=500)
    if updates:
        TalentKPITemplate.objects.bulk_update(updates, ["name", "description", "level", "scoring_method", "active", "updated_at"], batch_size=500)
    template_by_code = {template.code: template for template in creates + updates}
    existing_lines = list(TalentKPITemplateLine.objects.select_for_update().select_related("template", "kpi", "target_level").filter(template_id__in=[template.pk for template in template_by_code.values()]))
    line_by_key = {(line.template_id, line.kpi_id): line for line in existing_lines}
    lines_to_create, lines_to_update, submitted_keys = [], [], set()
    for row in line_rows:
        template = template_by_code[row["template_code"]]
        kpi = kpis[row["kpi_id"]]
        key = (template.pk, kpi.pk)
        submitted_keys.add(key)
        line = line_by_key.get(key)
        if line is None:
            line = TalentKPITemplateLine(template=template, kpi=kpi)
            lines_to_create.append(line)
        line.target_level = target_levels.get(row["target_level_id"])
        line.sequence = row["sequence"]
        line.weight = row["weight"]
        line.kpi_target = row["kpi_target"]
        line.description = row["kpi_description"]
        line.line_description = row["target_level_description"]
        line.active = row["active"]
        line.updated_at = now
        if line.pk:
            lines_to_update.append(line)
    for line in existing_lines:
        if (line.template_id, line.kpi_id) not in submitted_keys:
            line.active = False
            line.updated_at = now
            lines_to_update.append(line)
    for line in lines_to_create + lines_to_update:
        line.full_clean()
    if lines_to_create:
        TalentKPITemplateLine.objects.bulk_create(lines_to_create, batch_size=500)
    if lines_to_update:
        TalentKPITemplateLine.objects.bulk_update(lines_to_update, ["target_level", "sequence", "weight", "kpi_target", "description", "line_description", "active", "updated_at"], batch_size=500)
    return {"created": len(creates), "updated": len(updates), "lines_created": len(lines_to_create), "lines_updated": len(lines_to_update), "total": len(template_rows)}
