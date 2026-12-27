"""HMX-compatible preview-first import for Job Position talent assignments."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from modules.hr.models import JobPosition

from .imports import (
    _questionnaire_rows,
    _questionnaire_text,
    _xlsx_workbook_bytes,
)
from .models import (
    CompetencyTemplate,
    TalentCompetencyJobTemplateAssignment,
    TalentKPIJobTemplateAssignment,
    TalentKPITemplate,
)


JOB_POSITION_ASSIGNMENT_SHEETS = {
    "Instructions": ("Topic", "Rule"),
    "Job Position Templates": (
        "Company Code",
        "Branch Code",
        "Job Position Code",
        "Job Position Name",
        "KPI Template Code",
        "Competency Template Code",
    ),
}
JOB_POSITION_ASSIGNMENT_IMPORT_CONFIG = {
    "label": "Job Position Template Assignment Import",
    "headers": JOB_POSITION_ASSIGNMENT_SHEETS["Job Position Templates"],
    "sheet_name": "Job Position Templates",
}
_CLEAR = "CLEAR"


def _assignment_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in JOB_POSITION_ASSIGNMENT_SHEETS.items()}
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code must match the active company. Branch Code is accepted for HMX workbook compatibility and is not stored in GS."],
        ["Job Position", "Use the exact Job Position Code. Job Position Name is checked when supplied."],
        ["Templates", "Use an active KPI or active Competency Template code from the same company. Use CLEAR to archive an existing assignment."],
        ["Supported areas", "GS currently imports KPI and Competency assignments. HMX OKR, Review Scheme, and Task & Challenge assignments remain deferred."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    if include_example:
        rows_by_sheet["Job Position Templates"].append([
            "COMPANY-CODE", "", "POS-001", "Service Associate", "KPI-TPL-001", "COMP-TPL-001",
        ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def job_position_template_assignment_import_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _assignment_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="job-position-template-assignments-{suffix}.xlsx"'
    return response


def _assignment_code(value, field, row_number):
    code = _questionnaire_text(value, field, row_number, maximum=100).upper()
    return _CLEAR if code == _CLEAR else code


def _codes_by_casefold(records):
    result = {}
    for record in records:
        result.setdefault(record.code.casefold(), []).append(record)
    return result


def _resolve_one(mapping, code, label, row_number):
    matches = mapping.get(code.casefold(), [])
    if len(matches) != 1:
        raise ValidationError(f"{label} {code} must resolve to one record on row {row_number}.")
    return matches[0]


def validate_job_position_template_assignment_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=JOB_POSITION_ASSIGNMENT_SHEETS,
        workbook_name="Job Position Template Assignments",
    )
    company_code = str(getattr(company, "code", "")).strip()
    rows = []
    row_keys = set()
    position_codes = set()
    kpi_codes = set()
    competency_codes = set()
    for row_number, raw in sheets["Job Position Templates"]:
        row_company = _questionnaire_text(raw["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        position_code = _questionnaire_text(raw["Job Position Code"], "Job Position Code", row_number, required=True, maximum=30).upper()
        position_name = _questionnaire_text(raw["Job Position Name"], "Job Position Name", row_number, maximum=120)
        kpi_code = _assignment_code(raw["KPI Template Code"], "KPI Template Code", row_number)
        competency_code = _assignment_code(raw["Competency Template Code"], "Competency Template Code", row_number)
        if not kpi_code and not competency_code:
            raise ValidationError(f"Row {row_number} must specify a KPI or Competency Template Code.")
        if position_code.casefold() in row_keys:
            raise ValidationError(f"Job Position Code {position_code} appears more than once.")
        row_keys.add(position_code.casefold())
        position_codes.add(position_code)
        if kpi_code != _CLEAR and kpi_code:
            kpi_codes.add(kpi_code)
        if competency_code != _CLEAR and competency_code:
            competency_codes.add(competency_code)
        rows.append({
            "row_number": row_number,
            "position_code": position_code,
            "position_name": position_name,
            "kpi_code": kpi_code,
            "competency_code": competency_code,
        })
    if not rows:
        raise ValidationError("The workbook contains no Job Position assignment rows.")

    positions = list(JobPosition.objects.filter(company=company, code__in=position_codes).select_related("company"))
    positions_by_code = _codes_by_casefold(positions)
    kpi_templates = list(TalentKPITemplate.objects.filter(company=company, code__in=kpi_codes))
    competency_templates = list(CompetencyTemplate.objects.filter(company=company, code__in=competency_codes))
    kpis_by_code = _codes_by_casefold(kpi_templates)
    competencies_by_code = _codes_by_casefold(competency_templates)
    position_ids = []
    for row in rows:
        position = _resolve_one(positions_by_code, row["position_code"], "Job Position Code", row["row_number"])
        if row["position_name"] and position.name.casefold() != row["position_name"].casefold():
            raise ValidationError(f"Job Position Name on row {row['row_number']} does not match {row['position_code']}.")
        position_ids.append(position.pk)
        if row["kpi_code"] and row["kpi_code"] != _CLEAR:
            template = _resolve_one(kpis_by_code, row["kpi_code"], "KPI Template Code", row["row_number"])
            if not template.active:
                raise ValidationError(f"KPI Template {row['kpi_code']} is inactive.")
        if row["competency_code"] and row["competency_code"] != _CLEAR:
            template = _resolve_one(competencies_by_code, row["competency_code"], "Competency Template Code", row["row_number"])
            if template.state != CompetencyTemplate.State.ACTIVE or not template.active:
                raise ValidationError(f"Competency Template {row['competency_code']} is not active.")

    existing_kpis = {
        assignment.job_position_id: assignment
        for assignment in TalentKPIJobTemplateAssignment.objects.select_related("template").filter(
            company=company, job_position_id__in=position_ids
        )
    }
    existing_competencies = {
        assignment.job_position_id: assignment
        for assignment in TalentCompetencyJobTemplateAssignment.objects.select_related("template").filter(
            company=company, job_position_id__in=position_ids
        )
    }
    create_count = 0
    update_count = 0
    for row in rows:
        position = _resolve_one(positions_by_code, row["position_code"], "Job Position Code", row["row_number"])
        for kind, code, existing in (
            ("kpi", row["kpi_code"], existing_kpis),
            ("competency", row["competency_code"], existing_competencies),
        ):
            if not code:
                continue
            current = existing.get(position.pk)
            target_id = None if code == _CLEAR else (
                _resolve_one(kpis_by_code if kind == "kpi" else competencies_by_code, code, f"{kind.title()} Template Code", row["row_number"]).pk
            )
            if current is None:
                if target_id is not None:
                    create_count += 1
            elif current.template_id != target_id or current.active != (target_id is not None):
                update_count += 1
    return {
        "kind": "job-position-template-assignments",
        "company_id": company.pk,
        "rows": rows,
        "count": len(rows),
        "create_count": create_count,
        "update_count": update_count,
    }


def job_position_template_assignment_import_preview_rows(payload):
    return [
        {"values": [row["position_code"], row["position_name"], row["kpi_code"], row["competency_code"]]}
        for row in payload.get("rows", [])
    ]


def _prepare_assignment(existing, model, company, position, template):
    active = template is not None
    if existing is None:
        if not active:
            return None, False, False
        assignment = model(company=company, job_position=position, template=template, active=True)
        assignment.full_clean()
        return assignment, True, False
    if existing.template_id == (template.pk if template else None) and existing.active == active:
        return existing, False, False
    existing.template = template or existing.template
    existing.active = active
    existing.updated_at = timezone.now()
    existing.full_clean()
    return existing, False, True


@transaction.atomic
def apply_job_position_template_assignment_import(company, payload):
    if payload.get("kind") != "job-position-template-assignments" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated Job Position assignment import no longer matches the selected company.")
    rows = payload.get("rows") or []
    position_codes = [row["position_code"] for row in rows]
    positions = list(JobPosition.objects.select_for_update().filter(company=company, code__in=position_codes))
    positions_by_code = _codes_by_casefold(positions)
    kpi_codes = {row["kpi_code"] for row in rows if row["kpi_code"] and row["kpi_code"] != _CLEAR}
    competency_codes = {row["competency_code"] for row in rows if row["competency_code"] and row["competency_code"] != _CLEAR}
    kpi_templates = list(TalentKPITemplate.objects.filter(company=company, code__in=kpi_codes))
    competency_templates = list(CompetencyTemplate.objects.filter(company=company, code__in=competency_codes))
    kpis_by_code = _codes_by_casefold(kpi_templates)
    competencies_by_code = _codes_by_casefold(competency_templates)
    position_ids = [position.pk for position in positions]
    existing_kpis = {
        assignment.job_position_id: assignment
        for assignment in TalentKPIJobTemplateAssignment.objects.select_for_update().select_related("template").filter(
            company=company, job_position_id__in=position_ids
        )
    }
    existing_competencies = {
        assignment.job_position_id: assignment
        for assignment in TalentCompetencyJobTemplateAssignment.objects.select_for_update().select_related("template").filter(
            company=company, job_position_id__in=position_ids
        )
    }
    kpi_creates, kpi_updates = [], []
    competency_creates, competency_updates = [], []
    for row in rows:
        position = _resolve_one(positions_by_code, row["position_code"], "Job Position Code", row["row_number"])
        if row["position_name"] and position.name.casefold() != row["position_name"].casefold():
            raise ValidationError(f"Job Position Name on row {row['row_number']} no longer matches {row['position_code']}.")
        for kind, code, existing, model, creates, updates, templates_by_code in (
            ("kpi", row["kpi_code"], existing_kpis, TalentKPIJobTemplateAssignment, kpi_creates, kpi_updates, kpis_by_code),
            ("competency", row["competency_code"], existing_competencies, TalentCompetencyJobTemplateAssignment, competency_creates, competency_updates, competencies_by_code),
        ):
            if not code:
                continue
            template = None if code == _CLEAR else _resolve_one(templates_by_code, code, f"{kind.title()} Template Code", row["row_number"])
            if template is not None and (not template.active or (kind == "competency" and template.state != CompetencyTemplate.State.ACTIVE)):
                raise ValidationError(f"{kind.title()} Template {code} is no longer active.")
            assignment, created, updated = _prepare_assignment(existing.get(position.pk), model, company, position, template)
            if created:
                creates.append(assignment)
            elif updated:
                updates.append(assignment)
    if kpi_creates:
        TalentKPIJobTemplateAssignment.objects.bulk_create(kpi_creates, batch_size=500)
    if kpi_updates:
        TalentKPIJobTemplateAssignment.objects.bulk_update(kpi_updates, ["template", "active", "updated_at"], batch_size=500)
    if competency_creates:
        TalentCompetencyJobTemplateAssignment.objects.bulk_create(competency_creates, batch_size=500)
    if competency_updates:
        TalentCompetencyJobTemplateAssignment.objects.bulk_update(competency_updates, ["template", "active", "updated_at"], batch_size=500)
    return {
        "created": len(kpi_creates) + len(competency_creates),
        "updated": len(kpi_updates) + len(competency_updates),
        "total": len(rows),
    }
