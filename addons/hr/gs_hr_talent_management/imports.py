"""Preview-first XLSX imports for talent master data.

The HMX add-on exposes several Excel wizards. GS starts with the two master
catalogs that feed the existing performance-cycle entities: KPI definitions
and competency definitions. Validation is complete before any write, and the
confirmation path keeps all rows in one transaction with batched writes.
"""

import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
from xml.etree import ElementTree
from xml.sax.saxutils import escape
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .models import (
    Competency,
    CompetencyCategory,
    FeedbackQuestion,
    FeedbackTemplate,
    FeedbackTemplateLine,
    FeedbackTemplateSection,
    PerformanceCycle,
    PerformanceCycleParticipant,
    PerformanceGoal,
    PerformanceReview,
    PerformanceReviewCompetency,
    PerformanceReviewKPI,
    PerformanceFeedbackRequest,
    TalentKPI,
    TalentKPIScoringClass,
    TalentKPITemplate,
    TalentKPITemplateLine,
    CompetencyTemplate,
    CompetencyTemplateLine,
    CompetencyLevel,
)


MAX_COMPRESSED_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 30 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 100
MAX_ROWS = 5000

IMPORT_CONFIG = {
    "kpi": {
        "label": "KPI Library",
        "headers": (
            "Code", "Name", "Description", "Level", "Unit", "Lower Bound", "Upper Bound",
            "Performance Direction", "Scoring Method", "Computation Mode", "Computation Field", "Active",
        ),
    },
    "competency": {
        "label": "Competency Library",
        "headers": ("Category Code", "Code", "Name", "Description", "Scoring Method", "Active"),
    },
}
KPI_LIBRARY_SHEETS = {
    "Instructions": ("Topic", "Rule"),
    "KPI Library": (
        "Company Code", "Branch Code", "KPI Name", "KPI Code (import value)", "Description",
        "KPI Level", "Upper Bound", "Lower Bound", "Computation Mode", "Data Source (technical model)",
        "Field to Sum (technical field)", "Date Reference (technical field)", "Filter Domain",
        "Performance Direction", "Unit", "Active", "Scoring Type",
    ),
    "Likert Scale": ("KPI Code", "KPI Name", "Scale Point", "Scale Label", "Scale Description", "Active"),
}
KPI_LIBRARY_IMPORT_CONFIG = {
    "label": "KPI Library Import v3",
    "headers": KPI_LIBRARY_SHEETS["KPI Library"],
    "sheet_name": "KPI Library",
}
KPI_TEMPLATE_SHEETS = {
    "KPI Template": (
        "Template Code", "Template Name", "Description", "Company Code", "Branch Code", "Scoring Method", "Active",
    ),
    "KPI Template Lines": (
        "Template Code", "KPI Code", "Line Order", "Weightage", "Target Level", "Scoring Method", "Active",
    ),
    "Instructions": ("Topic", "Rule"),
}
KPI_TEMPLATE_IMPORT_CONFIG = {
    "label": "KPI Template Import",
    "headers": KPI_TEMPLATE_SHEETS["KPI Template"],
    "sheet_name": "KPI Template",
}

QUESTIONNAIRE_SHEETS = {
    "Questionnaire Library": (
        "Company Code", "Branch Code", "Question Code", "Question Name", "Question Type",
        "Question Prompt", "Scale Points", "Answer Direction",
    ),
    "Answer Options": ("Company Code", "Branch Code", "Question Code", "Point", "Option Label"),
    "Instructions": ("Topic", "Rule"),
}
QUESTIONNAIRE_IMPORT_CONFIG = {
    "label": "Questionnaire Library",
    "headers": QUESTIONNAIRE_SHEETS["Questionnaire Library"],
    "sheet_name": "Questionnaire Library",
}
QUESTIONNAIRE_TEMPLATE_SHEETS = {
    "Questionnaire Templates": (
        "Company Code", "Branch Code", "Template Reference", "Template Name",
        "Questionnaire Purpose", "Description", "Existing Template Code",
    ),
    "Sections": (
        "Company Code", "Branch Code", "Template Reference", "Section Reference",
        "Section Name", "Sequence", "Weightage (%)",
    ),
    "Section Questions": (
        "Company Code", "Branch Code", "Template Reference", "Section Reference",
        "Question Code", "Sequence", "Comment Allowed",
    ),
    "Instructions": ("Topic", "Rule"),
}
QUESTIONNAIRE_TEMPLATE_IMPORT_CONFIG = {
    "label": "Questionnaire Template Library",
    "headers": QUESTIONNAIRE_TEMPLATE_SHEETS["Questionnaire Templates"],
    "sheet_name": "Questionnaire Templates",
}
COMPETENCY_TEMPLATE_SHEETS = {
    "Competency Template": (
        "Template Code", "Template Name", "Company Code", "Branch Code", "Scoring Method", "Active",
    ),
    "Competency Template Lines": (
        "Template Code", "Competency Code", "Target Level (NAME)", "Line Order",
        "Weightage", "Scoring Method", "Active",
    ),
    "Instructions": ("Topic", "Rule"),
}
COMPETENCY_TEMPLATE_IMPORT_CONFIG = {
    "label": "Competency Template Import",
    "headers": COMPETENCY_TEMPLATE_SHEETS["Competency Template"],
    "sheet_name": "Competency Template",
}
PERFORMANCE_CYCLE_SHEETS = {
    "Evaluation Cycles": (
        "Company Code", "Branch Code", "Cycle Code", "Name", "Description",
        "Start Date", "End Date", "Owner Employee Code", "Status",
    ),
    "Planning Employees": ("Cycle Code", "Employee Code", "Sequence"),
    "Instructions": ("Topic", "Rule"),
}
PERFORMANCE_CYCLE_IMPORT_CONFIG = {
    "label": "Performance Cycle Import",
    "headers": PERFORMANCE_CYCLE_SHEETS["Evaluation Cycles"],
    "sheet_name": "Evaluation Cycles",
}
PERFORMANCE_GOAL_SHEETS = {
    "Performance Goals": (
        "Company Code", "Cycle Code", "Employee Code", "Objective", "Description",
        "Goal Level", "Goal Type", "Target", "Progress", "Metric", "Weight",
        "Target Date", "KPI Code", "Parent Employee Code", "Parent Objective", "Status",
    ),
    "Instructions": ("Topic", "Rule"),
}
PERFORMANCE_GOAL_IMPORT_CONFIG = {
    "label": "Performance Goal Import",
    "headers": PERFORMANCE_GOAL_SHEETS["Performance Goals"],
    "sheet_name": "Performance Goals",
}
PERFORMANCE_REVIEW_SHEETS = {
    "Performance Reviews": (
        "Company Code", "Cycle Code", "Employee Code", "Reviewer Employee Code",
        "Score", "Strengths", "Development Plan", "Status",
    ),
    "Competency Ratings": (
        "Company Code", "Cycle Code", "Employee Code", "Reviewer Employee Code",
        "Competency Code", "Rating", "Weight", "Note",
    ),
    "KPI Ratings": (
        "Company Code", "Cycle Code", "Employee Code", "Reviewer Employee Code",
        "KPI Code", "Baseline Target", "Adjusted Target", "Current Value",
        "Self Score", "Manager Score", "Weight", "Note",
    ),
    "Instructions": ("Topic", "Rule"),
}
PERFORMANCE_REVIEW_IMPORT_CONFIG = {
    "label": "Performance Review Import",
    "headers": PERFORMANCE_REVIEW_SHEETS["Performance Reviews"],
    "sheet_name": "Performance Reviews",
}
FEEDBACK_REQUEST_SHEETS = {
    "Feedback Requests": (
        "Company Code", "Cycle Code", "Employee Code", "Reviewer Employee Code",
        "Reviewer Group", "Status",
    ),
    "Instructions": ("Topic", "Rule"),
}
FEEDBACK_REQUEST_IMPORT_CONFIG = {
    "label": "360 Feedback Request Import",
    "headers": FEEDBACK_REQUEST_SHEETS["Feedback Requests"],
    "sheet_name": "Feedback Requests",
}


def talent_import_template_rows(company, kind, *, include_example=False):
    """Return the blank or filled workbook rows used by the import wizard."""
    config = IMPORT_CONFIG.get(kind)
    if config is None:
        raise ValidationError("Unsupported talent import type.")
    rows = [list(config["headers"])]
    if not include_example:
        return rows
    if kind == "kpi":
        rows.append([
            "KPI-IMPORT-DEMO",
            "Demo Customer Satisfaction",
            "Safe example row for testing the import wizard",
            TalentKPI.Level.INDIVIDUAL,
            "%",
            "0",
            "100",
            TalentKPI.Direction.HIGHER,
            TalentKPI.ScoringMethod.MIN_MAX,
            TalentKPI.ComputationMode.MANUAL,
            TalentKPI.ComputationField.PROGRESS,
            "true",
        ])
        return rows
    category_code = (
        CompetencyCategory.objects.filter(company=company, active=True)
        .order_by("code", "pk")
        .values_list("code", flat=True)
        .first()
    )
    if not category_code:
        raise ValidationError("Create an active competency category before downloading the filled example.")
    rows.append([
        category_code,
        "COMP-IMPORT-DEMO",
        "Demo Competency",
        "Safe example row for testing the import wizard",
        Competency.ScoringMethod.MIN_MAX,
        "true",
    ])
    return rows


def talent_import_preview_rows(kind, payload):
    fields = (
        ("code", "name", "description", "level", "unit", "lower_bound", "upper_bound", "performance_direction", "scoring_method", "computation_mode", "computation_field", "active")
        if kind == "kpi"
        else ("category_code", "code", "name", "description", "scoring_method", "active")
    )
    return [{"values": [row.get(field, "") for field in fields]} for row in payload.get("rows", [])]


def _column_index(reference):
    label = re.match(r"[A-Z]+", reference or "")
    if not label:
        return -1
    value = 0
    for char in label.group(0):
        value = value * 26 + ord(char) - 64
    return value - 1


def _xlsx_rows(content, expected_columns):
    if len(content) > MAX_COMPRESSED_BYTES:
        raise ValidationError("The workbook exceeds the 10 MB compressed size limit.")
    try:
        archive = ZipFile(BytesIO(content))
    except BadZipFile as exc:
        raise ValidationError("The uploaded file is not a valid XLSX workbook.") from exc
    with archive:
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS or sum(item.file_size for item in members) > MAX_UNCOMPRESSED_BYTES:
            raise ValidationError("The workbook exceeds safe archive resource limits.")
        names = {item.filename for item in members}
        required = {"xl/worksheets/sheet1.xml", "xl/workbook.xml"}
        if not required.issubset(names):
            raise ValidationError("The workbook must contain one Talent Import sheet.")
        namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        workbook_root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        sheets = list(workbook_root.iter(f"{namespace}sheet"))
        if len(sheets) != 1 or sheets[0].attrib.get("name") != "Talent Import":
            raise ValidationError("The workbook must contain exactly one sheet named Talent Import.")
        shared = []
        if "xl/sharedStrings.xml" in names:
            shared_root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
            shared = [
                "".join(node.text or "" for node in item.iter(f"{namespace}t"))
                for item in shared_root.findall(f"{namespace}si")
            ]
        root = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))

    rows = []
    for row_node in root.iter(f"{namespace}row"):
        values = [""] * len(expected_columns)
        for cell in row_node.findall(f"{namespace}c"):
            index = _column_index(cell.attrib.get("r", ""))
            if index < 0:
                continue
            if index >= len(expected_columns):
                raise ValidationError("The workbook contains unsupported extra columns.")
            kind = cell.attrib.get("t")
            if kind == "inlineStr":
                value = "".join(node.text or "" for node in cell.iter(f"{namespace}t"))
            else:
                value_node = cell.find(f"{namespace}v")
                raw = value_node.text if value_node is not None else ""
                if kind == "s" and raw:
                    try:
                        value = shared[int(raw)]
                    except (IndexError, ValueError) as exc:
                        raise ValidationError("The workbook contains an invalid shared string reference.") from exc
                else:
                    value = raw
            values[index] = value
        rows.append(values)
        if len(rows) > MAX_ROWS:
            raise ValidationError(f"The workbook is limited to {MAX_ROWS:,} rows.")
    return rows


def _choice_value(raw, choices, field_name, row_number):
    value = str(raw or "").strip().lower()
    labels = {str(choice_value).lower(): choice_value for choice_value, _label in choices}
    labels.update({str(label).strip().lower(): choice_value for choice_value, label in choices})
    if value not in labels:
        allowed = ", ".join(choice_value for choice_value, _label in choices)
        raise ValidationError(f"Row {row_number}: {field_name} must be one of {allowed}.")
    return labels[value]


def _boolean_value(raw, field_name, row_number):
    value = str(raw or "").strip().lower()
    if value in {"", "1", "true", "yes", "y", "active"}:
        return True
    if value in {"0", "false", "no", "n", "inactive"}:
        return False
    raise ValidationError(f"Row {row_number}: {field_name} must be true or false.")


def _decimal_value(raw, field_name, row_number):
    value = str(raw or "").strip()
    if not value:
        return None
    try:
        return str(Decimal(value).quantize(Decimal("0.01")))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"Row {row_number}: {field_name} must be numeric.")


def _raw_rows(content, kind):
    config = IMPORT_CONFIG.get(kind)
    if config is None:
        raise ValidationError("Unsupported talent import type.")
    rows = _xlsx_rows(content, config["headers"])
    if not rows or tuple(str(value).strip().upper() for value in rows[0]) != tuple(
        header.upper() for header in config["headers"]
    ):
        raise ValidationError("Workbook headers are invalid or out of order; download a new template.")
    raw = [(index, row) for index, row in enumerate(rows[1:], start=2) if any(str(value).strip() for value in row)]
    if not raw:
        raise ValidationError("The workbook contains no import rows.")
    return raw


def validate_talent_import(company, kind, content):
    """Validate an entire workbook and return a cache-safe preview payload."""
    raw = _raw_rows(content, kind)
    errors = []
    payload = []
    codes = []
    for row_number, row in raw:
        try:
            if kind == "kpi":
                code = str(row[0]).strip().upper()
                name = str(row[1]).strip()
                if not code or not name:
                    raise ValidationError(f"Row {row_number}: Code and Name are required.")
                parsed = {
                    "code": code,
                    "name": name,
                    "description": str(row[2]).strip(),
                    "level": _choice_value(row[3], TalentKPI.Level.choices, "Level", row_number),
                    "unit": str(row[4]).strip() or "%",
                    "lower_bound": _decimal_value(row[5], "Lower Bound", row_number),
                    "upper_bound": _decimal_value(row[6], "Upper Bound", row_number),
                    "performance_direction": _choice_value(row[7], TalentKPI.Direction.choices, "Performance Direction", row_number),
                    "scoring_method": _choice_value(row[8], TalentKPI.ScoringMethod.choices, "Scoring Method", row_number),
                    "computation_mode": _choice_value(row[9], TalentKPI.ComputationMode.choices, "Computation Mode", row_number),
                    "computation_field": _choice_value(row[10], TalentKPI.ComputationField.choices, "Computation Field", row_number),
                    "active": _boolean_value(row[11], "Active", row_number),
                }
                if (
                    parsed["lower_bound"] is not None
                    and parsed["upper_bound"] is not None
                    and Decimal(parsed["lower_bound"]) >= Decimal(parsed["upper_bound"])
                ):
                    raise ValidationError(f"Row {row_number}: Upper Bound must be greater than Lower Bound.")
                if (
                    parsed["computation_mode"] != TalentKPI.ComputationMode.SUM
                    and parsed["computation_field"] != TalentKPI.ComputationField.PROGRESS
                ):
                    raise ValidationError(f"Row {row_number}: Computation Field must be Progress unless Computation Mode is Sum.")
            else:
                category_code = str(row[0]).strip().upper()
                code = str(row[1]).strip().upper()
                name = str(row[2]).strip()
                if not category_code or not code or not name:
                    raise ValidationError(f"Row {row_number}: Category Code, Code, and Name are required.")
                parsed = {
                    "category_code": category_code,
                    "code": code,
                    "name": name,
                    "description": str(row[3]).strip(),
                    "scoring_method": _choice_value(row[4], Competency.ScoringMethod.choices, "Scoring Method", row_number),
                    "active": _boolean_value(row[5], "Active", row_number),
                }
            codes.append(parsed["code"])
            payload.append(parsed)
        except ValidationError as exc:
            errors.extend(exc.messages)
    duplicate_codes = {code for code, count in Counter(codes).items() if count > 1}
    errors.extend(f"Duplicate Code {code} appears more than once." for code in sorted(duplicate_codes))
    existing_codes = set(
        (TalentKPI if kind == "kpi" else Competency).objects.filter(
            company=company, code__in=set(codes)
        ).values_list("code", flat=True)
    )
    if kind == "competency":
        category_codes = {row["category_code"] for row in payload}
        found_categories = set(
            CompetencyCategory.objects.filter(company=company, code__in=category_codes).values_list("code", flat=True)
        )
        errors.extend(
            f"Category Code {row['category_code']} was not found in {company}."
            for row in payload
            if row["category_code"] not in found_categories
        )
    if errors:
        raise ValidationError(errors[:100])
    return {
        "kind": kind,
        "company_id": company.pk,
        "rows": payload,
        "count": len(payload),
        "update_count": sum(code in existing_codes for code in codes),
        "create_count": sum(code not in existing_codes for code in codes),
        "validated_at": timezone.now().isoformat(),
    }


@transaction.atomic
def apply_talent_import(company, payload):
    """Apply a previously validated payload with batched create/update writes."""
    kind = payload.get("kind")
    rows = payload.get("rows") or []
    model = TalentKPI if kind == "kpi" else Competency if kind == "competency" else None
    if model is None or payload.get("company_id") != company.pk:
        raise ValidationError("The validated import no longer matches the selected company or import type.")
    codes = [row["code"] for row in rows]
    existing = {
        row.code: row
        for row in model.objects.select_for_update().filter(company=company, code__in=codes)
    }
    category_map = {}
    if kind == "competency":
        category_codes = {row["category_code"] for row in rows}
        category_map = {
            row.code: row.pk
            for row in CompetencyCategory.objects.filter(company=company, code__in=category_codes)
        }
    now = timezone.now()
    creates = []
    updates = []
    for row in rows:
        values = dict(row)
        if kind == "competency":
            values["category_id"] = category_map[values.pop("category_code")]
        values["company_id"] = company.pk
        values["updated_at"] = now
        target = existing.get(values["code"])
        if target is None:
            creates.append(model(**values))
            continue
        for field, value in values.items():
            setattr(target, field, value)
        updates.append(target)
    if creates:
        model.objects.bulk_create(creates, batch_size=500)
    if updates:
        update_fields = [
            field for field in ("name", "description", "level", "unit", "lower_bound", "upper_bound", "performance_direction", "scoring_method", "computation_mode", "computation_field", "active", "updated_at")
            if any(field in row for row in rows)
        ]
        if kind == "competency":
            update_fields.append("category")
        model.objects.bulk_update(updates, update_fields, batch_size=500)
    return {"created": len(creates), "updated": len(updates), "total": len(rows)}


def _questionnaire_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in QUESTIONNAIRE_SHEETS.items()}
    if include_example:
        rows_by_sheet["Questionnaire Library"].append([
            "COMPANY-CODE", "", "QUESTION-001", "Collaboration", "likert",
            "How effectively does this employee collaborate?", 5, "higher",
        ])
        for point, label in enumerate(("Very low", "Low", "Moderate", "High", "Very high"), start=1):
            rows_by_sheet["Answer Options"].append(["COMPANY-CODE", "", "QUESTION-001", point, label])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code must match the active company; Branch Code is accepted for HMX workbook compatibility."],
        ["Question Type", "Use likert or descriptive. Descriptive questions do not use scale points or answer options."],
        ["Likert", "Provide one option label for every point from 1 through Scale Points."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def _xlsx_cell(reference, value):
    if isinstance(value, bool):
        return f'<c r="{reference}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float, Decimal)):
        return f'<c r="{reference}"><v>{value}</v></c>'
    return (
        f'<c r="{reference}" t="inlineStr"><is><t xml:space="preserve">'
        f'{escape(str(value or ""))}</t></is></c>'
    )


def _xlsx_column_name(index):
    value = index + 1
    label = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        label = chr(65 + remainder) + label
    return label


def _xlsx_workbook_bytes(rows_by_sheet):
    sheet_names = tuple(rows_by_sheet)
    sheet_xml = {}
    for sheet_name, rows in rows_by_sheet.items():
        rendered_rows = []
        for row_index, row in enumerate(rows, start=1):
            cells = "".join(
                _xlsx_cell(f"{_xlsx_column_name(column_index)}{row_index}", value)
                for column_index, value in enumerate(row)
            )
            rendered_rows.append(f'<row r="{row_index}">{cells}</row>')
        sheet_xml[sheet_name] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{''.join(rendered_rows)}</sheetData></worksheet>"
        )
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        overrides = "".join(
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for index in range(1, len(sheet_names) + 1)
        )
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            f"{overrides}</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        )
        sheets = "".join(
            f'<sheet name="{escape(name)}" sheetId="{index}" r:id="rId{index}"/>'
            for index, name in enumerate(sheet_names, start=1)
        )
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{sheets}</sheets></workbook>",
        )
        relationships = "".join(
            f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{index}.xml"/>'
            for index in range(1, len(sheet_names) + 1)
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{relationships}</Relationships>",
        )
        for index, name in enumerate(sheet_names, start=1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", sheet_xml[name])
    return output.getvalue()


def _kpi_library_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in KPI_LIBRARY_SHEETS.items()}
    if include_example:
        rows_by_sheet["KPI Library"].append([
            "COMPANY-CODE", "", "Service Quality", "KPI-001", "Example Likert KPI", "individual",
            "", "", "manual", "", "", "", "", "higher", "", True, "likert",
        ])
        rows_by_sheet["Likert Scale"].extend([
            ["KPI-001", "Service Quality", 1, "Needs Improvement", "Needs close support.", True],
            ["KPI-001", "Service Quality", 2, "Meets Expectations", "Consistently meets expectations.", True],
            ["KPI-001", "Service Quality", 3, "Exceeds Expectations", "Regularly exceeds expectations.", True],
        ])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code must match the active company; Branch Code is accepted for HMX workbook compatibility and is not stored in GS."],
        ["KPI Code", "Use a unique business KPI code. Re-importing the same code updates the existing KPI."],
        ["Scoring Type", "Use numeric or likert. Numeric maps to GS Min-Max; likert maps to GS Likert/Class Scaling."],
        ["Likert Scale", "Likert KPIs require consecutive Scale Points beginning at 1. Omitted existing classes are archived, not deleted."],
        ["Automatic fields", "Data Source, Field to Sum, Date Reference, and Filter Domain are accepted for HMX compatibility but are not stored by GS. Sum uses GS Progress as its computation field."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def kpi_library_import_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _kpi_library_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="kpi-library-import-v3-{suffix}.xlsx"'
    return response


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


def questionnaire_template_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _questionnaire_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="questionnaire-library-{suffix}.xlsx"'
    return response


def _questionnaire_template_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in QUESTIONNAIRE_TEMPLATE_SHEETS.items()}
    if include_example:
        rows_by_sheet["Questionnaire Templates"].append([
            "COMPANY-CODE", "", "TEMPLATE-001", "360 Collaboration Review", "feedback_360",
            "Example questionnaire template", "",
        ])
        rows_by_sheet["Sections"].append([
            "COMPANY-CODE", "", "TEMPLATE-001", "SECTION-001", "Core Behaviors", 1, 100,
        ])
        rows_by_sheet["Section Questions"].extend([
            ["COMPANY-CODE", "", "TEMPLATE-001", "SECTION-001", "QUESTION-001", 1, "Yes"],
        ])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code must match the active company; Branch Code is accepted for HMX workbook compatibility."],
        ["Create", "Leave Existing Template Code blank. Template Reference and Section Reference are workbook-local keys."],
        ["Update", "Enter the exact Existing Template Code, or leave it blank to use Template Reference as the GS template code."],
        ["Structure", "Sections and Section Questions in the workbook become the active structure; omitted existing rows are archived."],
        ["Question lookup", "Question Code must resolve to one active Questionnaire Library question in the same company."],
        ["Comment Allowed", "Use Yes/No, True/False, or 1/0. Descriptive questions require No."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def questionnaire_template_import_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _questionnaire_template_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="questionnaire-template-{suffix}.xlsx"'
    return response


def _competency_template_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in COMPETENCY_TEMPLATE_SHEETS.items()}
    if include_example:
        rows_by_sheet["Competency Template"].append([
            "COMP-TPL-001", "Leadership Competency Template", "COMPANY-CODE", "", "min_max", True,
        ])
        rows_by_sheet["Competency Template Lines"].append([
            "COMP-TPL-001", "COMP-001", "Advanced", 1, 100, "min_max", True,
        ])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code must match the active company; Branch Code is accepted for HMX workbook compatibility and is not stored in GS."],
        ["Template Code", "Use one business code per template and repeat it on every linked line."],
        ["Competency Code", "Competency Code must resolve to one active Competency Library record in the active company."],
        ["Target Level", "Use an active level name from the linked competency. If blank, GS selects the highest active level deterministically."],
        ["Weightage", "Active lines for each template must total 100%. Omitted existing lines are archived, not deleted."],
        ["Lifecycle", "Imported templates remain Draft. Use the normal Activate action after reviewing the structure."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def competency_template_import_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _competency_template_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="competency-template-{suffix}.xlsx"'
    return response


def _questionnaire_rows(content, *, expected_sheets=QUESTIONNAIRE_SHEETS, workbook_name="Questionnaire Library"):
    if len(content) > 10 * 1024 * 1024:
        raise ValidationError("The workbook exceeds the 10 MB compressed size limit.")
    try:
        archive = ZipFile(BytesIO(content))
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS or sum(item.file_size for item in members) > MAX_UNCOMPRESSED_BYTES:
            raise ValidationError("The workbook exceeds safe archive resource limits.")
        names = {item.filename for item in members}
        required = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
        if not required.issubset(names):
            raise ValidationError("The workbook is missing its workbook metadata.")
        namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        workbook_root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        relationships_root = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_namespace = "{http://schemas.openxmlformats.org/package/2006/relationships}"
        targets = {
            item.attrib["Id"]: item.attrib["Target"]
            for item in relationships_root.findall(f"{rel_namespace}Relationship")
        }
        sheet_targets = []
        for sheet in workbook_root.findall(f"{namespace}sheets/{namespace}sheet"):
            target = targets.get(sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"))
            if not target:
                raise ValidationError("The workbook contains a sheet without a worksheet relationship.")
            sheet_targets.append((sheet.attrib["name"], f"xl/{target.lstrip('/')}", archive))
        if tuple(name for name, _target, _archive in sheet_targets) != tuple(expected_sheets):
            raise ValidationError(f"The workbook must contain the approved {workbook_name} sheets in order.")
    except (BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ValidationError("The uploaded file is not a valid XLSX workbook.") from exc
    result = {}
    for sheet_name, sheet_path, archive in sheet_targets:
        headers = expected_sheets[sheet_name]
        rows = []
        sheet_root = ElementTree.fromstring(archive.read(sheet_path))
        for row_index, row in enumerate(sheet_root.findall(".//" + "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row"), start=1):
            values = [None] * len(headers)
            row_number = int(row.attrib.get("r", row_index))
            for cell in row.findall("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c"):
                column = _column_index(cell.attrib.get("r", ""))
                if column < 0 or column >= len(headers):
                    raise ValidationError(f"{sheet_name} row {row_number} has unsupported extra columns.")
                formula = cell.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}f")
                if formula is not None:
                    values[column] = "=" + (formula.text or "")
                    continue
                inline = cell.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}is")
                if inline is not None:
                    values[column] = "".join(node.text or "" for node in inline.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"))
                    continue
                value_node = cell.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                raw = value_node.text if value_node is not None else ""
                if cell.attrib.get("t") == "b":
                    values[column] = raw == "1"
                elif raw and any(char in raw for char in ".eE"):
                    values[column] = float(raw)
                elif raw:
                    try:
                        values[column] = int(raw)
                    except ValueError:
                        values[column] = raw
            if row_number == 1:
                if tuple(values) != headers:
                    raise ValidationError(f"{sheet_name} headers must match the downloaded template.")
                continue
            if row_number > MAX_ROWS + 1:
                raise ValidationError(f"{sheet_name} is limited to {MAX_ROWS:,} rows.")
            if all(value in (None, "") for value in values):
                continue
            if any(isinstance(value, str) and value.startswith("=") for value in values):
                raise ValidationError(f"{sheet_name} row {row_number} must not contain formulas.")
            rows.append((row_number, dict(zip(headers, values))))
        result[sheet_name] = rows
    archive.close()
    return result


def _questionnaire_text(value, field, row_number, *, required=False, maximum=255):
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise ValidationError(f"{field} is required on row {row_number}.")
    if len(value) > maximum:
        raise ValidationError(f"{field} exceeds {maximum} characters on row {row_number}.")
    return value


def _questionnaire_integer(value, field, row_number, *, required=False, minimum=1, maximum=10):
    if value in (None, ""):
        if required:
            raise ValidationError(f"{field} is required on row {row_number}.")
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValidationError(f"{field} must be a whole number from {minimum} to {maximum} on row {row_number}.")
    return value


def _questionnaire_decimal(value, field, row_number, *, required=False, minimum=Decimal("0"), maximum=Decimal("100")):
    if value in (None, ""):
        if required:
            raise ValidationError(f"{field} is required on row {row_number}.")
        return Decimal("0")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{field} must be numeric on row {row_number}.")
    if parsed < minimum or parsed > maximum:
        raise ValidationError(f"{field} must be between {minimum} and {maximum} on row {row_number}.")
    return parsed.quantize(Decimal("0.01"))


def _questionnaire_boolean(value, field, row_number):
    normalized = str("" if value is None else value).strip().casefold()
    if isinstance(value, bool):
        return value
    if normalized in {"yes", "true", "1"}:
        return True
    if normalized in {"no", "false", "0"}:
        return False
    raise ValidationError(f"{field} must be Yes or No on row {row_number}.")


def validate_questionnaire_import(company, content):
    sheets = _questionnaire_rows(content)
    company_code = str(getattr(company, "code", "")).strip()
    question_rows = []
    codes = []
    for row_number, row in sheets["Questionnaire Library"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        code = _questionnaire_text(row["Question Code"], "Question Code", row_number, required=True, maximum=100).upper()
        name = _questionnaire_text(row["Question Name"], "Question Name", row_number, required=True)
        prompt = _questionnaire_text(row["Question Prompt"], "Question Prompt", row_number, required=True, maximum=5000)
        question_type = _questionnaire_text(row["Question Type"], "Question Type", row_number, required=True).casefold()
        if question_type not in {FeedbackQuestion.QuestionType.LIKERT, FeedbackQuestion.QuestionType.DESCRIPTIVE}:
            raise ValidationError(f"Question Type on row {row_number} must be likert or descriptive.")
        scale_points = _questionnaire_integer(
            row["Scale Points"], "Scale Points", row_number,
            required=question_type == FeedbackQuestion.QuestionType.LIKERT,
        )
        direction = _questionnaire_text(row["Answer Direction"], "Answer Direction", row_number).casefold()
        if question_type == FeedbackQuestion.QuestionType.LIKERT and direction not in {"higher", "lower"}:
            raise ValidationError(f"Answer Direction on row {row_number} must be higher or lower.")
        if question_type == FeedbackQuestion.QuestionType.DESCRIPTIVE:
            scale_points = None
            direction = FeedbackQuestion.AnswerDirection.HIGHER
        if code in codes:
            raise ValidationError(f"Question Code {code} appears more than once.")
        codes.append(code)
        question_rows.append({
            "code": code,
            "name": name,
            "prompt": prompt,
            "question_type": question_type,
            "scale_points": scale_points,
            "answer_direction": direction,
            "active": True,
            "option_labels": {},
        })
    options_by_code = {}
    for row_number, row in sheets["Answer Options"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        code = _questionnaire_text(row["Question Code"], "Question Code", row_number, required=True, maximum=100).upper()
        point = _questionnaire_integer(row["Point"], "Point", row_number, required=True)
        label = _questionnaire_text(row["Option Label"], "Option Label", row_number, required=True)
        if code not in codes:
            raise ValidationError(f"Answer Options row {row_number} references unknown Question Code {code}.")
        if point in options_by_code.setdefault(code, {}):
            raise ValidationError(f"Answer Options row {row_number} duplicates point {point} for {code}.")
        options_by_code[code][point] = label
    for row in question_rows:
        options = options_by_code.get(row["code"], {})
        if row["question_type"] == FeedbackQuestion.QuestionType.LIKERT:
            expected = set(range(1, row["scale_points"] + 1))
            if set(options) != expected:
                raise ValidationError(f"Question {row['code']} must have answer options 1 through {row['scale_points']}.")
            row["option_labels"] = {str(point): label for point, label in sorted(options.items())}
        elif options:
            raise ValidationError(f"Descriptive question {row['code']} cannot have answer options.")
    existing = {
        question.code: question
        for question in FeedbackQuestion.objects.filter(company=company, code__in=codes)
    }
    return {
        "kind": "questionnaire",
        "company_id": company.pk,
        "rows": question_rows,
        "count": len(question_rows),
        "create_count": sum(code not in existing for code in codes),
        "update_count": sum(code in existing for code in codes),
    }


def questionnaire_import_preview_rows(payload):
    return [
        {"values": [row["code"], row["name"], row["question_type"], row["scale_points"] or "", row["answer_direction"]]}
        for row in payload.get("rows", [])
    ]


@transaction.atomic
def apply_questionnaire_import(company, payload):
    if payload.get("kind") != "questionnaire" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated questionnaire import no longer matches the selected company.")
    rows = payload.get("rows") or []
    codes = [row["code"] for row in rows]
    existing = {
        question.code: question
        for question in FeedbackQuestion.objects.select_for_update().filter(company=company, code__in=codes)
    }
    used_question_ids = set(
        FeedbackTemplateLine.objects.filter(question_id__in=[question.pk for question in existing.values()])
        .values_list("question_id", flat=True)
    )
    creates = []
    updates = []
    now = timezone.now()
    for row in rows:
        values = {**row, "company_id": company.pk, "updated_at": now}
        target = existing.get(row["code"])
        if target is None:
            creates.append(FeedbackQuestion(**values))
        else:
            if target.option_labels != row["option_labels"] and target.pk in used_question_ids:
                raise ValidationError(f"Question {row['code']} is used by a template and its options cannot change.")
            for field, value in values.items():
                setattr(target, field, value)
            updates.append(target)
    for question in creates + updates:
        question.full_clean()
    if creates:
        FeedbackQuestion.objects.bulk_create(creates, batch_size=500)
    if updates:
        FeedbackQuestion.objects.bulk_update(
            updates,
            ["name", "prompt", "question_type", "scale_points", "answer_direction", "option_labels", "active", "updated_at"],
            batch_size=500,
        )
    return {"created": len(creates), "updated": len(updates), "total": len(rows)}


def validate_questionnaire_template_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=QUESTIONNAIRE_TEMPLATE_SHEETS,
        workbook_name="Questionnaire Template Library",
    )
    company_code = str(getattr(company, "code", "")).strip()
    templates = []
    template_refs = set()
    for row_number, row in sheets["Questionnaire Templates"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        reference = _questionnaire_text(row["Template Reference"], "Template Reference", row_number, required=True, maximum=100)
        if reference in template_refs:
            raise ValidationError(f"Template Reference {reference} appears more than once.")
        template_refs.add(reference)
        purpose = _questionnaire_text(row["Questionnaire Purpose"], "Questionnaire Purpose", row_number, required=True)
        if purpose not in {value for value, _label in FeedbackTemplate.Purpose.choices}:
            raise ValidationError(f"Questionnaire Purpose on row {row_number} is invalid.")
        existing_code = _questionnaire_text(row["Existing Template Code"], "Existing Template Code", row_number, maximum=100)
        code = existing_code or reference
        templates.append({
            "reference": reference,
            "code": code,
            "name": _questionnaire_text(row["Template Name"], "Template Name", row_number, required=True),
            "purpose": purpose,
            "description": _questionnaire_text(row["Description"], "Description", row_number, maximum=5000),
        })
    if not templates:
        raise ValidationError("The workbook contains no questionnaire templates.")

    sections = []
    section_keys = set()
    for row_number, row in sheets["Sections"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        template_reference = _questionnaire_text(row["Template Reference"], "Template Reference", row_number, required=True, maximum=100)
        section_reference = _questionnaire_text(row["Section Reference"], "Section Reference", row_number, required=True, maximum=100)
        key = (template_reference, section_reference)
        if template_reference not in template_refs:
            raise ValidationError(f"Sections row {row_number} references unknown Template Reference {template_reference}.")
        if key in section_keys:
            raise ValidationError(f"Section Reference {section_reference} is duplicated for {template_reference}.")
        section_keys.add(key)
        sections.append({
            "template_reference": template_reference,
            "reference": section_reference,
            "name": _questionnaire_text(row["Section Name"], "Section Name", row_number, required=True),
            "sequence": _questionnaire_integer(row["Sequence"], "Sequence", row_number, required=True, maximum=100000),
            "weight": _questionnaire_decimal(row["Weightage (%)"], "Weightage (%)", row_number),
        })

    lines = []
    line_keys = set()
    question_codes = set()
    for row_number, row in sheets["Section Questions"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        template_reference = _questionnaire_text(row["Template Reference"], "Template Reference", row_number, required=True, maximum=100)
        section_reference = _questionnaire_text(row["Section Reference"], "Section Reference", row_number, required=True, maximum=100)
        if (template_reference, section_reference) not in section_keys:
            raise ValidationError(f"Section Questions row {row_number} references an unknown section.")
        question_code = _questionnaire_text(row["Question Code"], "Question Code", row_number, required=True, maximum=100).upper()
        key = (template_reference, question_code)
        if key in line_keys:
            raise ValidationError(f"Question {question_code} appears more than once in {template_reference}.")
        line_keys.add(key)
        question_codes.add(question_code)
        lines.append({
            "template_reference": template_reference,
            "section_reference": section_reference,
            "question_code": question_code,
            "sequence": _questionnaire_integer(row["Sequence"], "Sequence", row_number, required=True, maximum=100000),
            "comment_allowed": _questionnaire_boolean(row["Comment Allowed"], "Comment Allowed", row_number),
        })

    sections_by_template = {}
    for section in sections:
        sections_by_template.setdefault(section["template_reference"], []).append(section)
    lines_by_section = {}
    for line in lines:
        lines_by_section.setdefault((line["template_reference"], line["section_reference"]), []).append(line)
    for template in templates:
        template_sections = sections_by_template.get(template["reference"], [])
        if not template_sections:
            raise ValidationError(f"Template {template['reference']} must contain at least one section.")
        sequences = sorted(section["sequence"] for section in template_sections)
        if sequences != list(range(1, len(sequences) + 1)):
            raise ValidationError(f"Section sequences for {template['reference']} must start at 1 and be contiguous.")
        weights = [section["weight"] for section in template_sections]
        if any(weight > 0 for weight in weights) and sum(weights, Decimal("0")) != Decimal("100.00"):
            raise ValidationError(f"Section weights for {template['reference']} must total 100.")
        for section in template_sections:
            section_lines = lines_by_section.get((template["reference"], section["reference"]), [])
            if not section_lines:
                raise ValidationError(f"Section {section['reference']} must contain at least one question.")
            sequences = sorted(line["sequence"] for line in section_lines)
            if sequences != list(range(1, len(sequences) + 1)):
                raise ValidationError(f"Question sequences for {section['reference']} must start at 1 and be contiguous.")

    questions = {
        question.code: question
        for question in FeedbackQuestion.objects.filter(company=company, code__in=question_codes, active=True)
    }
    missing = sorted(question_codes - set(questions))
    if missing:
        raise ValidationError(f"Unknown or inactive Questionnaire Library question(s): {', '.join(missing)}.")
    for template in templates:
        types = {questions[line["question_code"]].question_type for line in lines if line["template_reference"] == template["reference"]}
        if len(types) > 1:
            raise ValidationError(f"Template {template['reference']} must use one question type.")
        if FeedbackQuestion.QuestionType.DESCRIPTIVE in types:
            if any(
                line["comment_allowed"]
                for line in lines
                if line["template_reference"] == template["reference"]
            ):
                raise ValidationError(f"Descriptive questions in {template['reference']} require Comment Allowed = No.")

    existing_codes = {template["code"] for template in templates}
    existing = {
        template.code: template
        for template in FeedbackTemplate.objects.filter(company=company, code__in=existing_codes)
    }
    active_updates = [template.code for template in existing.values() if template.state == FeedbackTemplate.State.ACTIVE]
    if active_updates:
        raise ValidationError(f"Active questionnaire template(s) cannot be updated: {', '.join(sorted(active_updates))}.")
    return {
        "kind": "questionnaire-template",
        "company_id": company.pk,
        "templates": templates,
        "sections": sections,
        "lines": lines,
        "count": len(templates),
        "create_count": sum(template["code"] not in existing for template in templates),
        "update_count": sum(template["code"] in existing for template in templates),
    }


def questionnaire_template_import_preview_rows(payload):
    return [
        {"values": [template["code"], template["name"], template["purpose"]]}
        for template in payload.get("templates", [])
    ]


@transaction.atomic
def apply_questionnaire_template_import(company, payload):
    if payload.get("kind") != "questionnaire-template" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated questionnaire template import no longer matches the selected company.")
    template_rows = payload.get("templates") or []
    codes = [row["code"] for row in template_rows]
    existing = {
        template.code: template
        for template in FeedbackTemplate.objects.select_for_update().filter(company=company, code__in=codes)
    }
    now = timezone.now()
    creates = []
    updates = []
    for row in template_rows:
        target = existing.get(row["code"])
        if target is None:
            target = FeedbackTemplate(company=company, code=row["code"], state=FeedbackTemplate.State.DRAFT, active=True)
            creates.append(target)
        target.name = row["name"]
        target.purpose = row["purpose"]
        target.description = row["description"]
        target.updated_at = now
        if target.pk:
            updates.append(target)
    for template in creates + updates:
        template.full_clean()
    if creates:
        FeedbackTemplate.objects.bulk_create(creates, batch_size=500)
    if updates:
        FeedbackTemplate.objects.bulk_update(updates, ["name", "purpose", "description", "updated_at"], batch_size=500)
    existing.update({template.code: template for template in creates})
    template_by_reference = {row["reference"]: existing[row["code"]] for row in template_rows}
    template_ids = [template.pk for template in template_by_reference.values()]
    old_sections = list(
        FeedbackTemplateSection.objects.select_for_update().select_related("template").filter(template_id__in=template_ids)
    )
    old_lines = list(
        FeedbackTemplateLine.objects.select_for_update().select_related("template", "question", "section").filter(
            template_id__in=template_ids
        )
    )
    section_by_key = {(section.template_id, section.code): section for section in old_sections}
    line_by_key = {(line.template_id, line.question_id): line for line in old_lines}
    questions = {
        question.code: question
        for question in FeedbackQuestion.objects.filter(
            company=company,
            code__in={row["question_code"] for row in payload.get("lines", [])},
        )
    }
    sections_to_create = []
    sections_to_update = []
    target_section_ids = set()
    for row in payload.get("sections", []):
        template = template_by_reference[row["template_reference"]]
        key = (template.pk, row["reference"])
        section = section_by_key.get(key)
        if section is None:
            section = FeedbackTemplateSection(template=template, code=row["reference"])
            sections_to_create.append(section)
        section.sequence = row["sequence"]
        section.name = row["name"]
        section.weight = row["weight"]
        section.active = True
        section.updated_at = now
        target_section_ids.add(id(section))
        if section.pk:
            sections_to_update.append(section)
    stale_sections = []
    for section in old_sections:
        if id(section) not in target_section_ids:
            section.active = False
            section.updated_at = now
            sections_to_update.append(section)
            stale_sections.append(section)
    for section in sections_to_create + [section for section in sections_to_update if section not in stale_sections]:
        section.full_clean()
    if sections_to_create:
        FeedbackTemplateSection.objects.bulk_create(sections_to_create, batch_size=500)
    if sections_to_update:
        FeedbackTemplateSection.objects.bulk_update(
            sections_to_update, ["sequence", "name", "weight", "active", "updated_at"], batch_size=500
        )
    section_by_key.update({(section.template_id, section.code): section for section in sections_to_create})

    lines_to_create = []
    lines_to_update = []
    target_line_ids = set()
    for row in payload.get("lines", []):
        template = template_by_reference[row["template_reference"]]
        question = questions[row["question_code"]]
        section = section_by_key[(template.pk, row["section_reference"])]
        key = (template.pk, question.pk)
        line = line_by_key.get(key)
        if line is None:
            line = FeedbackTemplateLine(template=template, question=question)
            lines_to_create.append(line)
        line.section = section
        line.sequence = row["sequence"]
        line.weight = 0
        line.comment_allowed = row["comment_allowed"]
        line.required = True
        line.active = True
        line.updated_at = now
        target_line_ids.add(id(line))
        if line.pk:
            lines_to_update.append(line)
    stale_lines = []
    for line in old_lines:
        if id(line) not in target_line_ids:
            line.active = False
            line.updated_at = now
            lines_to_update.append(line)
            stale_lines.append(line)
    for line in lines_to_create + [line for line in lines_to_update if line not in stale_lines]:
        line.full_clean()
    if lines_to_create:
        FeedbackTemplateLine.objects.bulk_create(lines_to_create, batch_size=500)
    if lines_to_update:
        FeedbackTemplateLine.objects.bulk_update(
            lines_to_update,
            ["section", "sequence", "weight", "comment_allowed", "required", "active", "updated_at"],
            batch_size=500,
        )
    return {"created": len(creates), "updated": len(updates), "total": len(template_rows)}


def validate_competency_template_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=COMPETENCY_TEMPLATE_SHEETS,
        workbook_name="Competency Template Library",
    )
    company_code = str(getattr(company, "code", "")).strip()
    templates = []
    template_codes = set()
    for row_number, row in sheets["Competency Template"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        code = _questionnaire_text(row["Template Code"], "Template Code", row_number, required=True, maximum=64).upper()
        if code in template_codes:
            raise ValidationError(f"Template Code {code} appears more than once.")
        template_codes.add(code)
        templates.append({
            "code": code,
            "name": _questionnaire_text(row["Template Name"], "Template Name", row_number, required=True),
            "scoring_method": _choice_value(
                row["Scoring Method"], Competency.ScoringMethod.choices, "Scoring Method", row_number
            ),
            "active": _questionnaire_boolean(row["Active"], "Active", row_number),
        })
    if not templates:
        raise ValidationError("The workbook contains no competency templates.")

    lines = []
    line_keys = set()
    line_orders = set()
    for row_number, row in sheets["Competency Template Lines"]:
        code = _questionnaire_text(row["Template Code"], "Template Code", row_number, required=True, maximum=64).upper()
        if code not in template_codes:
            raise ValidationError(f"Template Code {code} on row {row_number} was not found on the template sheet.")
        competency_code = _questionnaire_text(
            row["Competency Code"], "Competency Code", row_number, required=True, maximum=64
        ).upper()
        key = (code, competency_code)
        if key in line_keys:
            raise ValidationError(f"Competency {competency_code} appears more than once in template {code}.")
        line_keys.add(key)
        order = _questionnaire_integer(row["Line Order"], "Line Order", row_number, required=True, maximum=2147483647)
        order_key = (code, order)
        if order_key in line_orders:
            raise ValidationError(f"Line Order {order} appears more than once in template {code}.")
        line_orders.add(order_key)
        lines.append({
            "template_code": code,
            "competency_code": competency_code,
            "target_level": _questionnaire_text(row["Target Level (NAME)"], "Target Level (NAME)", row_number, maximum=255),
            "sequence": order,
            "weight": _questionnaire_decimal(row["Weightage"], "Weightage", row_number, required=True),
            "scoring_method": _choice_value(
                row["Scoring Method"], Competency.ScoringMethod.choices, "Scoring Method", row_number
            ),
            "active": _questionnaire_boolean(row["Active"], "Active", row_number),
        })

    lines_by_template = {}
    for line in lines:
        lines_by_template.setdefault(line["template_code"], []).append(line)
    for template in templates:
        template_lines = lines_by_template.get(template["code"], [])
        if not template_lines:
            raise ValidationError(f"Template {template['code']} must contain at least one line.")
        active_lines = [line for line in template_lines if line["active"]]
        if not active_lines or sum((line["weight"] for line in active_lines), Decimal("0")) != Decimal("100.00"):
            raise ValidationError(f"Active line weightage for template {template['code']} must total 100.00.")
        for line in template_lines:
            if line["scoring_method"] != template["scoring_method"]:
                raise ValidationError(
                    f"Scoring Method for {line['competency_code']} does not match template {template['code']}."
                )

    competency_codes = {line["competency_code"] for line in lines}
    competencies = {
        competency.code.casefold(): competency
        for competency in Competency.objects.select_related("category").filter(
            company=company, code__in=competency_codes, active=True
        )
    }
    missing = sorted(code for code in competency_codes if code.casefold() not in competencies)
    if missing:
        raise ValidationError(f"Unknown or inactive Competency Code(s): {', '.join(missing)}.")
    levels = list(
        CompetencyLevel.objects.filter(competency_id__in=[competency.pk for competency in competencies.values()], active=True)
        .order_by("competency_id", "sequence", "pk")
    )
    levels_by_competency = {}
    for level in levels:
        levels_by_competency.setdefault(level.competency_id, []).append(level)
    for line in lines:
        competency = competencies[line["competency_code"].casefold()]
        if competency.scoring_method != line["scoring_method"]:
            raise ValidationError(f"Scoring Method for Competency Code {line['competency_code']} does not match its library record.")
        available = levels_by_competency.get(competency.pk, [])
        if line["target_level"]:
            matches = [level for level in available if level.name.strip().casefold() == line["target_level"].casefold()]
            if len(matches) != 1:
                raise ValidationError(
                    f"Target Level {line['target_level']} for {line['competency_code']} must resolve to one active level."
                )
            line["competency_id"] = competency.pk
            line["target_level_id"] = matches[0].pk
            line["target_level_description"] = matches[0].description
        elif available:
            selected = available[-1]
            line["competency_id"] = competency.pk
            line["target_level_id"] = selected.pk
            line["target_level_description"] = selected.description
        else:
            raise ValidationError(f"Competency Code {line['competency_code']} must have an active target level.")

    existing = {
        template.code: template
        for template in CompetencyTemplate.objects.filter(company=company, code__in=template_codes)
    }
    active_updates = [template.code for template in existing.values() if template.state == CompetencyTemplate.State.ACTIVE]
    if active_updates:
        raise ValidationError(
            f"Active competency template(s) cannot be updated: {', '.join(sorted(active_updates))}."
        )
    return {
        "kind": "competency-template",
        "company_id": company.pk,
        "templates": templates,
        "lines": lines,
        "count": len(templates),
        "create_count": sum(template["code"] not in existing for template in templates),
        "update_count": sum(template["code"] in existing for template in templates),
    }


def competency_template_import_preview_rows(payload):
    return [
        {"values": [template["code"], template["name"], template["scoring_method"]]}
        for template in payload.get("templates", [])
    ]


@transaction.atomic
def apply_competency_template_import(company, payload):
    if payload.get("kind") != "competency-template" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated competency template import no longer matches the selected company.")
    template_rows = payload.get("templates") or []
    line_rows = payload.get("lines") or []
    codes = [row["code"] for row in template_rows]
    existing = {
        template.code: template
        for template in CompetencyTemplate.objects.select_for_update().filter(company=company, code__in=codes)
    }
    if any(template.state == CompetencyTemplate.State.ACTIVE for template in existing.values()):
        raise ValidationError("An active competency template cannot be changed by import.")
    competency_ids = {row["competency_id"] for row in line_rows}
    competencies = {
        competency.pk: competency
        for competency in Competency.objects.filter(company=company, pk__in=competency_ids, active=True)
    }
    if len(competencies) != len(competency_ids):
        raise ValidationError("One or more competency lines are no longer active in the selected company.")
    target_level_ids = {row["target_level_id"] for row in line_rows}
    target_levels = {
        level.pk: level
        for level in CompetencyLevel.objects.select_related("competency").filter(
            pk__in=target_level_ids, competency_id__in=competency_ids, active=True
        )
    }
    if len(target_levels) != len(target_level_ids):
        raise ValidationError("One or more competency target levels are no longer active.")
    now = timezone.now()
    creates = []
    updates = []
    for row in template_rows:
        target = existing.get(row["code"])
        if target is None:
            target = CompetencyTemplate(company=company, code=row["code"], state=CompetencyTemplate.State.DRAFT)
            creates.append(target)
        target.name = row["name"]
        target.scoring_method = row["scoring_method"]
        target.active = row["active"]
        target.updated_at = now
        if target.pk:
            updates.append(target)
    for template in creates + updates:
        template.full_clean()
    if creates:
        CompetencyTemplate.objects.bulk_create(creates, batch_size=500)
    if updates:
        CompetencyTemplate.objects.bulk_update(
            updates, ["name", "scoring_method", "active", "updated_at"], batch_size=500
        )
    template_by_code = {template.code: template for template in creates + updates}
    existing_lines = list(
        CompetencyTemplateLine.objects.select_for_update().select_related("template", "competency", "target_level").filter(
            template_id__in=[template.pk for template in template_by_code.values()]
        )
    )
    line_by_key = {(line.template_id, line.competency_id): line for line in existing_lines}
    lines_to_create = []
    lines_to_update = []
    submitted_keys = set()
    for row in line_rows:
        template = template_by_code[row["template_code"]]
        competency = competencies[row["competency_id"]]
        key = (template.pk, competency.pk)
        submitted_keys.add(key)
        line = line_by_key.get(key)
        if line is None:
            line = CompetencyTemplateLine(template=template, competency=competency)
            lines_to_create.append(line)
        line.target_level = target_levels[row["target_level_id"]]
        line.sequence = row["sequence"]
        line.weight = row["weight"]
        line.description = row["target_level_description"]
        line.active = row["active"]
        line.updated_at = now
        if line.pk:
            lines_to_update.append(line)
    for line in existing_lines:
        if (line.template_id, line.competency_id) not in submitted_keys:
            line.active = False
            line.updated_at = now
            lines_to_update.append(line)
    for line in lines_to_create + lines_to_update:
        line.full_clean()
    if lines_to_create:
        CompetencyTemplateLine.objects.bulk_create(lines_to_create, batch_size=500)
    if lines_to_update:
        CompetencyTemplateLine.objects.bulk_update(
            lines_to_update,
            ["target_level", "sequence", "weight", "description", "active", "updated_at"],
            batch_size=500,
        )
    return {
        "created": len(creates),
        "updated": len(updates),
        "lines_created": len(lines_to_create),
        "lines_updated": len(lines_to_update),
        "total": len(template_rows),
    }


def _kpi_decimal(value, field, row_number, *, required=False):
    if value in (None, ""):
        if required:
            raise ValidationError(f"{field} is required on row {row_number}.")
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{field} must be numeric on row {row_number}.")
    if not parsed.is_finite():
        raise ValidationError(f"{field} must be finite on row {row_number}.")
    return parsed.quantize(Decimal("0.01"))


def validate_kpi_library_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=KPI_LIBRARY_SHEETS,
        workbook_name="KPI Library Import v3",
    )
    company_code = str(getattr(company, "code", "")).strip()
    rows = []
    codes = set()
    for row_number, row in sheets["KPI Library"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        code = _questionnaire_text(row["KPI Code (import value)"], "KPI Code (import value)", row_number, required=True, maximum=100).upper()
        if code in codes:
            raise ValidationError(f"KPI Code {code} appears more than once.")
        codes.add(code)
        name = _questionnaire_text(row["KPI Name"], "KPI Name", row_number, required=True)
        level = _choice_value(row["KPI Level"], TalentKPI.Level.choices, "KPI Level", row_number)
        mode = _choice_value(row["Computation Mode"], TalentKPI.ComputationMode.choices, "Computation Mode", row_number)
        direction = _choice_value(
            row["Performance Direction"], TalentKPI.Direction.choices, "Performance Direction", row_number
        )
        scoring_type = _questionnaire_text(row["Scoring Type"], "Scoring Type", row_number, required=True).casefold()
        if scoring_type not in {"numeric", "likert"}:
            raise ValidationError(f"Scoring Type on row {row_number} must be numeric or likert.")
        numeric = scoring_type == "numeric"
        lower_bound = _kpi_decimal(row["Lower Bound"], "Lower Bound", row_number, required=numeric)
        upper_bound = _kpi_decimal(row["Upper Bound"], "Upper Bound", row_number, required=numeric)
        if numeric and lower_bound >= upper_bound:
            raise ValidationError(f"Upper Bound must be greater than Lower Bound on row {row_number}.")
        unit = _questionnaire_text(row["Unit"], "Unit", row_number, required=numeric, maximum=50)
        if not unit:
            unit = "score"
        data_source = _questionnaire_text(row["Data Source (technical model)"], "Data Source (technical model)", row_number, maximum=255)
        sum_field = _questionnaire_text(row["Field to Sum (technical field)"], "Field to Sum (technical field)", row_number, maximum=255)
        date_field = _questionnaire_text(row["Date Reference (technical field)"], "Date Reference (technical field)", row_number, maximum=255)
        filter_domain = _questionnaire_text(row["Filter Domain"], "Filter Domain", row_number, maximum=5000)
        if mode == TalentKPI.ComputationMode.MANUAL and any((data_source, sum_field, date_field, filter_domain)):
            raise ValidationError(f"Automatic computation fields must be empty for manual KPI {code}.")
        if mode != TalentKPI.ComputationMode.MANUAL and not data_source:
            raise ValidationError(f"Data Source (technical model) is required for automatic KPI {code}.")
        if mode == TalentKPI.ComputationMode.SUM and not sum_field:
            raise ValidationError(f"Field to Sum (technical field) is required for sum KPI {code}.")
        if mode != TalentKPI.ComputationMode.SUM and sum_field:
            raise ValidationError(f"Field to Sum (technical field) only applies to sum KPI {code}.")
        rows.append({
            "code": code,
            "name": name,
            "description": _questionnaire_text(row["Description"], "Description", row_number, maximum=5000),
            "level": level,
            "unit": unit,
            "lower_bound": lower_bound if numeric else None,
            "upper_bound": upper_bound if numeric else None,
            "performance_direction": direction,
            "scoring_method": TalentKPI.ScoringMethod.MIN_MAX if numeric else TalentKPI.ScoringMethod.LIKERT,
            "computation_mode": mode,
            "computation_field": TalentKPI.ComputationField.PROGRESS,
            "active": _questionnaire_boolean(row["Active"], "Active", row_number),
        })

    if not rows:
        raise ValidationError("The workbook contains no KPI Library rows.")
    classes = []
    class_keys = set()
    class_orders = {}
    row_by_code = {row["code"]: row for row in rows}
    for row_number, row in sheets["Likert Scale"]:
        code = _questionnaire_text(row["KPI Code"], "KPI Code", row_number, required=True, maximum=100).upper()
        parent = row_by_code.get(code)
        if parent is None:
            raise ValidationError(f"KPI Code {code} on Likert Scale row {row_number} was not found in KPI Library.")
        if parent["scoring_method"] != TalentKPI.ScoringMethod.LIKERT:
            raise ValidationError(f"Likert Scale rows require a Likert KPI: {code}.")
        provided_name = _questionnaire_text(row["KPI Name"], "KPI Name", row_number, maximum=255)
        if provided_name and provided_name != parent["name"]:
            raise ValidationError(f"KPI Name on Likert Scale row {row_number} must match KPI {code}.")
        point = _questionnaire_integer(row["Scale Point"], "Scale Point", row_number, required=True, maximum=1000)
        key = (code, point)
        if key in class_keys:
            raise ValidationError(f"Scale Point {point} appears more than once for KPI {code}.")
        class_keys.add(key)
        class_orders.setdefault(code, set()).add(point)
        classes.append({
            "kpi_code": code,
            "sequence": point,
            "name": _questionnaire_text(row["Scale Label"], "Scale Label", row_number, required=True),
            "description": _questionnaire_text(row["Scale Description"], "Scale Description", row_number, required=True, maximum=5000),
            "active": _questionnaire_boolean(row["Active"], "Active", row_number),
        })
    for row in rows:
        if row["scoring_method"] != TalentKPI.ScoringMethod.LIKERT:
            continue
        points = class_orders.get(row["code"], set())
        if not points:
            raise ValidationError(f"Likert KPI {row['code']} requires at least one Scale Point.")
        if points != set(range(1, len(points) + 1)):
            raise ValidationError(f"Scale Points for KPI {row['code']} must be consecutive beginning at 1.")
    existing = {
        kpi.code: kpi
        for kpi in TalentKPI.objects.filter(company=company, code__in=codes)
    }
    return {
        "kind": "kpi-library-v3",
        "company_id": company.pk,
        "rows": rows,
        "classes": classes,
        "count": len(rows),
        "create_count": sum(row["code"] not in existing for row in rows),
        "update_count": sum(row["code"] in existing for row in rows),
    }


def kpi_library_import_preview_rows(payload):
    return [
        {"values": [row["code"], row["name"], row["scoring_method"], row["computation_mode"]]}
        for row in payload.get("rows", [])
    ]


@transaction.atomic
def apply_kpi_library_import(company, payload):
    if payload.get("kind") != "kpi-library-v3" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated KPI Library import no longer matches the selected company.")
    rows = payload.get("rows") or []
    classes = payload.get("classes") or []
    codes = [row["code"] for row in rows]
    existing = {
        kpi.code: kpi
        for kpi in TalentKPI.objects.select_for_update().filter(company=company, code__in=codes)
    }
    now = timezone.now()
    creates = []
    updates = []
    for row in rows:
        target = existing.get(row["code"])
        if target is None:
            target = TalentKPI(company=company, code=row["code"])
            creates.append(target)
        for field in (
            "name", "description", "level", "unit", "lower_bound", "upper_bound",
            "performance_direction", "scoring_method", "computation_mode", "computation_field", "active",
        ):
            setattr(target, field, row[field])
        target.updated_at = now
        if target.pk:
            updates.append(target)
    for kpi in creates + updates:
        kpi.full_clean()
    if creates:
        TalentKPI.objects.bulk_create(creates, batch_size=500)
    if updates:
        TalentKPI.objects.bulk_update(
            updates,
            [
                "name", "description", "level", "unit", "lower_bound", "upper_bound",
                "performance_direction", "scoring_method", "computation_mode", "computation_field", "active", "updated_at",
            ],
            batch_size=500,
        )
    kpis_by_code = {kpi.code: kpi for kpi in creates + updates}
    class_existing = list(
        TalentKPIScoringClass.objects.select_for_update().select_related("kpi").filter(
            kpi_id__in=[kpi.pk for kpi in kpis_by_code.values()]
        )
    )
    class_by_key = {(item.kpi_id, item.sequence): item for item in class_existing}
    classes_to_create = []
    classes_to_update = []
    submitted_keys = set()
    for row in classes:
        kpi = kpis_by_code[row["kpi_code"]]
        key = (kpi.pk, row["sequence"])
        submitted_keys.add(key)
        item = class_by_key.get(key)
        if item is None:
            item = TalentKPIScoringClass(kpi=kpi, sequence=row["sequence"])
            classes_to_create.append(item)
        item.name = row["name"]
        item.description = row["description"]
        item.active = row["active"]
        item.updated_at = now
        if item.pk:
            classes_to_update.append(item)
    for item in class_existing:
        if (item.kpi_id, item.sequence) not in submitted_keys:
            item.active = False
            item.updated_at = now
            classes_to_update.append(item)
    for item in classes_to_create + classes_to_update:
        item.full_clean()
    if classes_to_create:
        TalentKPIScoringClass.objects.bulk_create(classes_to_create, batch_size=500)
    if classes_to_update:
        TalentKPIScoringClass.objects.bulk_update(
            classes_to_update, ["name", "description", "active", "updated_at"], batch_size=500
        )
    return {
        "created": len(creates),
        "updated": len(updates),
        "classes_created": len(classes_to_create),
        "classes_updated": len(classes_to_update),
        "total": len(rows),
    }


def _performance_cycle_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in PERFORMANCE_CYCLE_SHEETS.items()}
    if include_example:
        rows_by_sheet["Evaluation Cycles"].append([
            "COMPANY-CODE", "", "CYCLE-001", "2027 Performance Cycle",
            "Example cycle imported from the HMX evaluation-cycle surface.",
            "2027-01-01", "2027-03-31", "EMP-001", "Draft",
        ])
        rows_by_sheet["Planning Employees"].append(["CYCLE-001", "EMP-002", 1])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code must match the active company. Branch Code is accepted for HMX workbook compatibility and is not stored because GS cycles are company-scoped."],
        ["Lifecycle", "Use Draft for a new cycle. Confirmed maps to GS Manager Review; later publication and activation remain explicit workflow actions."],
        ["Owner", "Owner Employee Code must resolve to an active employee with an active related login."],
        ["Planning Employees", "Employee Code must resolve to an active employee in the same company. Manager is copied from the employee supervisor."],
        ["Retry", "Re-importing the same Cycle Code and Employee Code updates the existing records; omitted participants remain unchanged."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def performance_cycle_template_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _performance_cycle_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="performance-cycle-{suffix}.xlsx"'
    return response


def _performance_cycle_date(value, field, row_number):
    if value in (None, ""):
        raise ValidationError(f"{field} is required on row {row_number}.")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if int(value) != value or value < 1 or value > 2958465:
            raise ValidationError(f"{field} must be an Excel date or YYYY-MM-DD on row {row_number}.")
        return date(1899, 12, 30) + timedelta(days=int(value))
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ValidationError(f"{field} must be an Excel date or YYYY-MM-DD on row {row_number}.") from exc


def validate_performance_cycle_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=PERFORMANCE_CYCLE_SHEETS,
        workbook_name="Performance Cycle Import",
    )
    company_code = str(getattr(company, "code", "")).strip()
    cycles = []
    cycle_codes = set()
    owner_codes = set()
    for row_number, row in sheets["Evaluation Cycles"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True, maximum=100)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        code = _questionnaire_text(row["Cycle Code"], "Cycle Code", row_number, required=True, maximum=50).upper()
        if code in cycle_codes:
            raise ValidationError(f"Cycle Code {code} appears more than once.")
        cycle_codes.add(code)
        status = _questionnaire_text(row["Status"], "Status", row_number, required=True).casefold()
        status = {"confirmed": PerformanceCycle.Status.MANAGER_REVIEW, "active": PerformanceCycle.Status.MANAGER_REVIEW}.get(status, status)
        if status not in {
            PerformanceCycle.Status.DRAFT,
            PerformanceCycle.Status.MANAGER_REVIEW,
            PerformanceCycle.Status.ACTIVE,
        }:
            raise ValidationError(f"Status on row {row_number} must be Draft, Confirmed, or Active.")
        start_date = _performance_cycle_date(row["Start Date"], "Start Date", row_number)
        end_date = _performance_cycle_date(row["End Date"], "End Date", row_number)
        if end_date < start_date:
            raise ValidationError(f"End Date must not precede Start Date on row {row_number}.")
        owner_code = _questionnaire_text(row["Owner Employee Code"], "Owner Employee Code", row_number, required=True, maximum=30)
        owner_codes.add(owner_code)
        cycles.append({
            "code": code,
            "name": _questionnaire_text(row["Name"], "Name", row_number, required=True),
            "description": _questionnaire_text(row["Description"], "Description", row_number, maximum=5000),
            "planned_start_date": start_date,
            "planned_end_date": end_date,
            "owner_code": owner_code,
            "status": status,
        })
    if not cycles:
        raise ValidationError("The workbook contains no Evaluation Cycles rows.")

    participants = []
    participant_keys = set()
    employee_codes = set(owner_codes)
    for row_number, row in sheets["Planning Employees"]:
        cycle_code = _questionnaire_text(row["Cycle Code"], "Cycle Code", row_number, required=True, maximum=50).upper()
        if cycle_code not in cycle_codes:
            raise ValidationError(f"Planning Employees row {row_number} references unknown Cycle Code {cycle_code}.")
        employee_code = _questionnaire_text(row["Employee Code"], "Employee Code", row_number, required=True, maximum=30)
        key = (cycle_code, employee_code)
        if key in participant_keys:
            raise ValidationError(f"Employee {employee_code} appears more than once in cycle {cycle_code}.")
        participant_keys.add(key)
        employee_codes.add(employee_code)
        participants.append({
            "cycle_code": cycle_code,
            "employee_code": employee_code,
            "sequence": _questionnaire_integer(row["Sequence"], "Sequence", row_number, required=True, maximum=100000),
        })

    from core.models import Employee

    employees_by_code = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company,
            employee_id__in=employee_codes,
            status=Employee.Status.ACTIVE,
        ).select_related("user", "supervisor")
    }
    missing = sorted(employee_codes - set(employees_by_code))
    if missing:
        raise ValidationError(f"Unknown or inactive employee code(s): {', '.join(missing)}.")
    missing_owner_login = sorted({row["owner_code"] for row in cycles if not employees_by_code[row["owner_code"]].user_id})
    if missing_owner_login:
        raise ValidationError(f"Cycle owner(s) need an active related login: {', '.join(missing_owner_login)}.")
    inactive_owner_login = sorted({
        row["owner_code"]
        for row in cycles
        if not getattr(employees_by_code[row["owner_code"]].user, "is_active", False)
    })
    if inactive_owner_login:
        raise ValidationError(f"Cycle owner(s) need an active related login: {', '.join(inactive_owner_login)}.")
    existing = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.filter(company=company, code__in=cycle_codes)
    }
    locked = sorted(
        cycle.code
        for cycle in existing.values()
        if cycle.status in {PerformanceCycle.Status.PUBLISHED_PARTIALLY, PerformanceCycle.Status.ACTIVE, PerformanceCycle.Status.CLOSED}
    )
    if locked:
        raise ValidationError(f"Published, active, or closed cycles cannot be updated: {', '.join(locked)}.")
    return {
        "kind": "performance-cycle",
        "company_id": company.pk,
        "cycles": cycles,
        "participants": participants,
        "count": len(cycles),
        "participant_count": len(participants),
        "create_count": sum(row["code"] not in existing for row in cycles),
        "update_count": sum(row["code"] in existing for row in cycles),
        "employee_ids": {code: employee.pk for code, employee in employees_by_code.items()},
    }


def performance_cycle_import_preview_rows(payload):
    return [
        {"values": [row["code"], row["name"], row["planned_start_date"], row["planned_end_date"], row["status"]]}
        for row in payload.get("cycles", [])
    ]


@transaction.atomic
def apply_performance_cycle_import(company, payload):
    if payload.get("kind") != "performance-cycle" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated performance cycle import no longer matches the selected company.")
    from core.models import Employee

    cycle_rows = payload.get("cycles") or []
    cycle_codes = [row["code"] for row in cycle_rows]
    existing = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.select_for_update().filter(company=company, code__in=cycle_codes)
    }
    employees_by_id = {
        employee.pk: employee
        for employee in Employee.objects.filter(
            company=company,
            pk__in=list(payload.get("employee_ids", {}).values()),
        ).select_related("user", "supervisor")
    }
    creates = []
    updates = []
    now = timezone.now()
    for row in cycle_rows:
        owner = employees_by_id[payload["employee_ids"][row["owner_code"]]]
        target = existing.get(row["code"])
        if target is None:
            target = PerformanceCycle(company=company, code=row["code"])
            creates.append(target)
        target.name = row["name"]
        target.description = row["description"]
        target.planned_start_date = row["planned_start_date"]
        target.planned_end_date = row["planned_end_date"]
        target.owner = owner.user
        target.status = row["status"]
        target.updated_at = now
        if target.pk:
            updates.append(target)
    for cycle in creates + updates:
        cycle.full_clean()
    if creates:
        PerformanceCycle.objects.bulk_create(creates, batch_size=500)
    if updates:
        PerformanceCycle.objects.bulk_update(
            updates,
            ["name", "description", "planned_start_date", "planned_end_date", "owner", "status", "updated_at"],
            batch_size=500,
        )
    existing.update({cycle.code: cycle for cycle in creates})
    cycle_by_code = {row["code"]: existing[row["code"]] for row in cycle_rows}
    participants_rows = payload.get("participants") or []
    employee_codes = {row["employee_code"] for row in participants_rows}
    employees_by_code = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company,
            employee_id__in=employee_codes,
            status=Employee.Status.ACTIVE,
        ).select_related("supervisor")
    }
    cycle_ids = [cycle.pk for cycle in cycle_by_code.values()]
    existing_participants = {
        (participant.cycle_id, participant.employee_id): participant
        for participant in PerformanceCycleParticipant.objects.select_for_update().select_related(
            "cycle", "employee", "manager"
        ).filter(cycle_id__in=cycle_ids)
    }
    participant_creates = []
    participant_updates = []
    for row in participants_rows:
        cycle = cycle_by_code[row["cycle_code"]]
        employee = employees_by_code[row["employee_code"]]
        target = existing_participants.get((cycle.pk, employee.pk))
        if target is None:
            target = PerformanceCycleParticipant(cycle=cycle, employee=employee)
            participant_creates.append(target)
        manager = employee.supervisor
        sequence = row["sequence"]
        changed = target.manager_id != (manager.pk if manager else None) or target.sequence != sequence
        target.manager = manager
        target.sequence = sequence
        target.updated_at = now
        if target.pk and changed:
            participant_updates.append(target)
    for participant in participant_creates + participant_updates:
        participant.full_clean()
    if participant_creates:
        PerformanceCycleParticipant.objects.bulk_create(participant_creates, batch_size=500)
    if participant_updates:
        PerformanceCycleParticipant.objects.bulk_update(
            participant_updates, ["manager", "sequence", "updated_at"], batch_size=500
        )
    return {
        "created": len(creates) + len(participant_creates),
        "updated": len(updates) + len(participant_updates),
        "total": len(cycle_rows) + len(participants_rows),
    }


def _performance_goal_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in PERFORMANCE_GOAL_SHEETS.items()}
    if include_example:
        rows_by_sheet["Performance Goals"].append([
            "COMPANY-CODE", "CYCLE-001", "EMP-002", "Improve customer satisfaction",
            "Example goal imported from the HMX planning/goal surface.", "individual", "percentage",
            100, 0, "%", 20, "2027-03-31", "", "", "", "Draft",
        ])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code, Cycle Code, and Employee Code must resolve in the same active company."],
        ["Participant", "The employee must already be included in the selected Performance Cycle."],
        ["KPI", "KPI Code is optional; when supplied it must resolve to an active KPI in the same company."],
        ["Parent Goal", "Parent Employee Code and Parent Objective are optional and must be supplied together. A parent must exist in the same cycle."],
        ["Lifecycle", "Draft and Active are accepted. Completed goals are immutable to this importer and must use the normal workflow."],
        ["Retry", "Re-importing the same Cycle Code, Employee Code, and Objective updates the existing goal."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def performance_goal_template_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _performance_goal_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="performance-goal-{suffix}.xlsx"'
    return response


def _performance_goal_decimal(value, field, row_number, *, minimum=Decimal("0"), maximum=None):
    if value in (None, ""):
        return Decimal("0")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{field} must be numeric on row {row_number}.") from exc
    if parsed < minimum or (maximum is not None and parsed > maximum):
        bound = f" between {minimum} and {maximum}" if maximum is not None else f" greater than or equal to {minimum}"
        raise ValidationError(f"{field} must be{bound} on row {row_number}.")
    return parsed.quantize(Decimal("0.01"))


def validate_performance_goal_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=PERFORMANCE_GOAL_SHEETS,
        workbook_name="Performance Goal Import",
    )
    from core.models import Employee

    company_code = str(getattr(company, "code", "")).strip()
    rows = []
    keys = set()
    cycle_codes = set()
    employee_codes = set()
    kpi_codes = set()
    for row_number, row in sheets["Performance Goals"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True, maximum=100)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        cycle_code = _questionnaire_text(row["Cycle Code"], "Cycle Code", row_number, required=True, maximum=50).upper()
        employee_code = _questionnaire_text(row["Employee Code"], "Employee Code", row_number, required=True, maximum=30)
        objective = _questionnaire_text(row["Objective"], "Objective", row_number, required=True, maximum=500)
        key = (cycle_code, employee_code, objective)
        if key in keys:
            raise ValidationError(f"Objective {objective} appears more than once for {employee_code} in {cycle_code}.")
        keys.add(key)
        goal_level = _questionnaire_text(row["Goal Level"], "Goal Level", row_number, required=True).casefold()
        if goal_level not in {value for value, _label in PerformanceGoal.GoalLevel.choices}:
            raise ValidationError(f"Goal Level on row {row_number} is invalid.")
        goal_type = _questionnaire_text(row["Goal Type"], "Goal Type", row_number, required=True).casefold()
        if goal_type not in {value for value, _label in PerformanceGoal.GoalType.choices}:
            raise ValidationError(f"Goal Type on row {row_number} is invalid.")
        status = _questionnaire_text(row["Status"], "Status", row_number, required=True).casefold()
        if status not in {PerformanceGoal.Status.DRAFT, PerformanceGoal.Status.ACTIVE}:
            raise ValidationError(f"Status on row {row_number} must be Draft or Active.")
        kpi_code = _questionnaire_text(row["KPI Code"], "KPI Code", row_number, maximum=100).upper()
        parent_employee_code = _questionnaire_text(row["Parent Employee Code"], "Parent Employee Code", row_number, maximum=30)
        parent_objective = _questionnaire_text(row["Parent Objective"], "Parent Objective", row_number, maximum=500)
        if bool(parent_employee_code) != bool(parent_objective):
            raise ValidationError(f"Parent Employee Code and Parent Objective must be supplied together on row {row_number}.")
        target_date = None
        if row["Target Date"] not in (None, ""):
            target_date = _performance_cycle_date(row["Target Date"], "Target Date", row_number)
        rows.append({
            "cycle_code": cycle_code,
            "employee_code": employee_code,
            "objective": objective,
            "description": _questionnaire_text(row["Description"], "Description", row_number, maximum=5000),
            "goal_level": goal_level,
            "goal_type": goal_type,
            "target": _performance_goal_decimal(row["Target"], "Target", row_number),
            "progress": _performance_goal_decimal(row["Progress"], "Progress", row_number),
            "metric": _questionnaire_text(row["Metric"], "Metric", row_number, required=True, maximum=50),
            "weight": _performance_goal_decimal(row["Weight"], "Weight", row_number, maximum=Decimal("100")),
            "target_date": target_date,
            "kpi_code": kpi_code,
            "parent_employee_code": parent_employee_code,
            "parent_objective": parent_objective,
            "status": status,
        })
        cycle_codes.add(cycle_code)
        employee_codes.add(employee_code)
        employee_codes.update({code for code in (parent_employee_code,) if code})
        kpi_codes.update({kpi_code} if kpi_code else set())
    if not rows:
        raise ValidationError("The workbook contains no Performance Goals rows.")

    cycles = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.filter(company=company, code__in=cycle_codes)
    }
    missing_cycles = sorted(cycle_codes - set(cycles))
    if missing_cycles:
        raise ValidationError(f"Unknown Performance Cycle code(s): {', '.join(missing_cycles)}.")
    for row in rows:
        target_date = row["target_date"]
        cycle = cycles[row["cycle_code"]]
        if target_date and not cycle.planned_start_date <= target_date <= cycle.planned_end_date:
            raise ValidationError(
                f"Target Date for {row['objective']} must fall inside cycle {row['cycle_code']}."
            )
    employees = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company,
            employee_id__in=employee_codes,
            status=Employee.Status.ACTIVE,
        )
    }
    missing_employees = sorted(employee_codes - set(employees))
    if missing_employees:
        raise ValidationError(f"Unknown or inactive employee code(s): {', '.join(missing_employees)}.")
    kpis = {
        kpi.code: kpi
        for kpi in TalentKPI.objects.filter(company=company, code__in=kpi_codes, active=True)
    }
    missing_kpis = sorted(kpi_codes - set(kpis))
    if missing_kpis:
        raise ValidationError(f"Unknown or inactive KPI code(s): {', '.join(missing_kpis)}.")
    participant_pairs = set(
        PerformanceCycleParticipant.objects.filter(
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employee.pk for employee in employees.values()],
        ).values_list("cycle_id", "employee_id")
    )
    missing_participants = sorted(
        f"{row['cycle_code']}/{row['employee_code']}"
        for row in rows
        if (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk) not in participant_pairs
    )
    if missing_participants:
        raise ValidationError(f"Employees must be cycle participants: {', '.join(missing_participants)}.")
    parent_keys = {
        (row["cycle_code"], row["parent_employee_code"], row["parent_objective"])
        for row in rows
        if row["parent_objective"]
    }
    row_keys = {(row["cycle_code"], row["employee_code"], row["objective"]) for row in rows}
    self_parent_keys = {
        (row["cycle_code"], row["employee_code"], row["objective"])
        for row in rows
        if row["parent_employee_code"] == row["employee_code"] and row["parent_objective"] == row["objective"]
    }
    if self_parent_keys:
        raise ValidationError("A goal cannot be its own parent.")
    existing = {
        (goal.cycle_id, goal.employee_id, goal.objective): goal
        for goal in PerformanceGoal.objects.filter(
            company=company,
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employee.pk for employee in employees.values()],
            objective__in=[row["objective"] for row in rows] + [key[2] for key in parent_keys],
        )
    }
    cycle_codes_by_id = {cycle.pk: cycle.code for cycle in cycles.values()}
    employee_codes_by_id = {employee.pk: employee.employee_id for employee in employees.values()}
    existing_keys = {
        (cycle_codes_by_id[cycle_id], employee_codes_by_id[employee_id], objective)
        for cycle_id, employee_id, objective in existing
    }
    missing_parents = sorted(parent_keys - row_keys - existing_keys)
    if missing_parents:
        raise ValidationError(f"Parent goal(s) were not found: {', '.join('/'.join(key) for key in missing_parents)}.")
    imported_keys = {
        (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, row["objective"])
        for row in rows
    }
    locked = sorted(
        f"{cycle_codes_by_id[cycle_id]}/{employee_codes_by_id[employee_id]}/{objective}"
        for (cycle_id, employee_id, objective), goal in existing.items()
        if goal.status == PerformanceGoal.Status.COMPLETED and (cycle_id, employee_id, objective) in imported_keys
    )
    if locked:
        raise ValidationError(f"Completed goals cannot be updated: {', '.join(locked)}.")
    return {
        "kind": "performance-goal",
        "company_id": company.pk,
        "rows": rows,
        "count": len(rows),
        "create_count": sum((cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, row["objective"]) not in existing for row in rows),
        "update_count": sum((cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, row["objective"]) in existing for row in rows),
    }


def performance_goal_import_preview_rows(payload):
    return [
        {"values": [row["cycle_code"], row["employee_code"], row["objective"], row["target"], row["status"]]}
        for row in payload.get("rows", [])
    ]


@transaction.atomic
def apply_performance_goal_import(company, payload):
    if payload.get("kind") != "performance-goal" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated performance goal import no longer matches the selected company.")
    from core.models import Employee

    rows = payload.get("rows") or []
    cycle_codes = {row["cycle_code"] for row in rows}
    employee_codes = {row["employee_code"] for row in rows} | {row["parent_employee_code"] for row in rows if row["parent_employee_code"]}
    kpi_codes = {row["kpi_code"] for row in rows if row["kpi_code"]}
    cycles = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.select_for_update().filter(company=company, code__in=cycle_codes)
    }
    if set(cycles) != cycle_codes:
        raise ValidationError("A referenced Performance Cycle no longer exists in the selected company.")
    employees = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company, employee_id__in=employee_codes, status=Employee.Status.ACTIVE
        )
    }
    if set(employees) != employee_codes:
        raise ValidationError("A referenced employee is no longer active in the selected company.")
    kpis = {
        kpi.code: kpi
        for kpi in TalentKPI.objects.filter(company=company, code__in=kpi_codes, active=True)
    }
    if set(kpis) != kpi_codes:
        raise ValidationError("A referenced KPI is no longer active in the selected company.")
    existing = {
        (goal.cycle_id, goal.employee_id, goal.objective): goal
        for goal in PerformanceGoal.objects.select_for_update().filter(
            company=company,
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employee.pk for employee in employees.values()],
            objective__in=[row["objective"] for row in rows] + [row["parent_objective"] for row in rows if row["parent_objective"]],
        )
    }
    if any(goal.status == PerformanceGoal.Status.COMPLETED for goal in existing.values()):
        raise ValidationError("Completed goals cannot be updated.")
    participant_pairs = set(
        PerformanceCycleParticipant.objects.filter(
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employee.pk for employee in employees.values()],
        ).values_list("cycle_id", "employee_id")
    )
    if any(
        (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk) not in participant_pairs
        for row in rows
    ):
        raise ValidationError("All goal employees must remain participants in their selected cycle.")
    creates = []
    updates = []
    targets_by_key = {}
    now = timezone.now()
    for row in rows:
        cycle = cycles[row["cycle_code"]]
        employee = employees[row["employee_code"]]
        key = (cycle.pk, employee.pk, row["objective"])
        target = existing.get(key)
        if target is None:
            target = PerformanceGoal(company=company, cycle=cycle, employee=employee, objective=row["objective"])
            creates.append(target)
        target.description = row["description"]
        target.goal_level = row["goal_level"]
        target.goal_type = row["goal_type"]
        target.target = row["target"]
        target.progress = row["progress"]
        target.metric = row["metric"]
        target.weight = row["weight"]
        target.target_date = row["target_date"]
        target.kpi = kpis.get(row["kpi_code"])
        target.status = row["status"]
        target.updated_at = now
        targets_by_key[key] = target
        if target.pk:
            updates.append(target)
    if creates:
        PerformanceGoal.objects.bulk_create(creates, batch_size=500)
    existing.update({(goal.cycle_id, goal.employee_id, goal.objective): goal for goal in creates})
    all_targets = creates + updates
    for row in rows:
        target = targets_by_key[(cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, row["objective"])]
        if row["parent_objective"]:
            parent_employee = employees[row["parent_employee_code"]]
            target.parent_goal = existing.get((cycles[row["cycle_code"]].pk, parent_employee.pk, row["parent_objective"]))
            if target.parent_goal is None:
                raise ValidationError(f"Parent goal was changed or removed for {row['objective']}.")
        else:
            target.parent_goal = None
    if all_targets:
        PerformanceGoal.objects.bulk_update(
            all_targets,
            [
                "description", "goal_level", "goal_type", "target", "progress", "metric", "weight",
                "target_date", "kpi", "parent_goal", "status", "updated_at",
            ],
            batch_size=500,
        )
    return {"created": len(creates), "updated": len(updates), "total": len(rows)}


def _performance_review_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in PERFORMANCE_REVIEW_SHEETS.items()}
    if include_example:
        rows_by_sheet["Performance Reviews"].append([
            "COMPANY-CODE", "CYCLE-001", "EMP-002", "EMP-001", 0, "Strengths from review", "Development focus", "Draft",
        ])
        rows_by_sheet["Competency Ratings"].append([
            "COMPANY-CODE", "CYCLE-001", "EMP-002", "EMP-001", "COMP-001", 3, 100, "Example competency note",
        ])
        rows_by_sheet["KPI Ratings"].append([
            "COMPANY-CODE", "CYCLE-001", "EMP-002", "EMP-001", "KPI-001", 100, 100, 75, 75, "", 100,
            "Example KPI note",
        ])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code, Cycle Code, Employee Code, and Reviewer Employee Code must resolve in the same company."],
        ["Review", "The reviewed employee must be a participant in the selected cycle. Reviewer is an employee snapshot and is not auto-created."],
        ["Competency Ratings", "Competency Code must resolve to an active competency in the same company and the rating must be between 0 and 5."],
        ["KPI Ratings", "KPI Code must resolve to an active KPI in the same company; targets are non-negative and self/manager scores are percentages from 0 to 100."],
        ["Lifecycle", "Draft and In Review are accepted. Completed reviews and their ratings are immutable to this importer."],
        ["Workflow", "Import does not start, complete, or publish a review; those remain explicit GS workflow actions."],
        ["Retry", "Re-importing the same Cycle, Employee, and Reviewer updates the review and its KPI/competency ratings."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def performance_review_template_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _performance_review_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="performance-review-{suffix}.xlsx"'
    return response


def _performance_review_optional_decimal(value, field, row_number, *, maximum):
    if value in (None, ""):
        return None
    return _performance_goal_decimal(value, field, row_number, maximum=maximum)


def validate_performance_review_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=PERFORMANCE_REVIEW_SHEETS,
        workbook_name="Performance Review Import",
    )
    from core.models import Employee

    company_code = str(getattr(company, "code", "")).strip()
    reviews = []
    review_keys = set()
    cycle_codes = set()
    employee_codes = set()
    reviewer_codes = set()
    for row_number, row in sheets["Performance Reviews"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True, maximum=100)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        cycle_code = _questionnaire_text(row["Cycle Code"], "Cycle Code", row_number, required=True, maximum=50).upper()
        employee_code = _questionnaire_text(row["Employee Code"], "Employee Code", row_number, required=True, maximum=30)
        reviewer_code = _questionnaire_text(row["Reviewer Employee Code"], "Reviewer Employee Code", row_number, required=True, maximum=30)
        key = (cycle_code, employee_code, reviewer_code)
        if key in review_keys:
            raise ValidationError(f"Review key appears more than once: {'/'.join(key)}.")
        review_keys.add(key)
        status = _questionnaire_text(row["Status"], "Status", row_number, required=True).casefold()
        if status not in {PerformanceReview.Status.DRAFT, PerformanceReview.Status.IN_REVIEW}:
            raise ValidationError(f"Status on row {row_number} must be Draft or In Review.")
        score = _performance_goal_decimal(row["Score"], "Score", row_number, maximum=Decimal("5"))
        reviews.append({
            "cycle_code": cycle_code,
            "employee_code": employee_code,
            "reviewer_code": reviewer_code,
            "score": score,
            "strengths": _questionnaire_text(row["Strengths"], "Strengths", row_number, maximum=5000),
            "development_plan": _questionnaire_text(row["Development Plan"], "Development Plan", row_number, maximum=5000),
            "status": status,
        })
        cycle_codes.add(cycle_code)
        employee_codes.add(employee_code)
        reviewer_codes.add(reviewer_code)

    ratings = []
    rating_keys = set()
    competency_codes = set()
    kpi_ratings = []
    kpi_rating_keys = set()
    kpi_codes = set()
    for row_number, row in sheets["Competency Ratings"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True, maximum=100)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        cycle_code = _questionnaire_text(row["Cycle Code"], "Cycle Code", row_number, required=True, maximum=50).upper()
        employee_code = _questionnaire_text(row["Employee Code"], "Employee Code", row_number, required=True, maximum=30)
        reviewer_code = _questionnaire_text(row["Reviewer Employee Code"], "Reviewer Employee Code", row_number, required=True, maximum=30)
        competency_code = _questionnaire_text(row["Competency Code"], "Competency Code", row_number, required=True, maximum=100).upper()
        key = (cycle_code, employee_code, reviewer_code, competency_code)
        if key in rating_keys:
            raise ValidationError(f"Competency rating key appears more than once: {'/'.join(key)}.")
        rating_keys.add(key)
        ratings.append({
            "review_key": (cycle_code, employee_code, reviewer_code),
            "competency_code": competency_code,
            "rating": _performance_goal_decimal(row["Rating"], "Rating", row_number, maximum=Decimal("5")),
            "weight": _performance_goal_decimal(row["Weight"], "Weight", row_number, maximum=Decimal("100")),
            "note": _questionnaire_text(row["Note"], "Note", row_number, maximum=5000),
        })
        cycle_codes.add(cycle_code)
        employee_codes.add(employee_code)
        reviewer_codes.add(reviewer_code)
        competency_codes.add(competency_code)
    for row_number, row in sheets["KPI Ratings"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True, maximum=100)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        cycle_code = _questionnaire_text(row["Cycle Code"], "Cycle Code", row_number, required=True, maximum=50).upper()
        employee_code = _questionnaire_text(row["Employee Code"], "Employee Code", row_number, required=True, maximum=30)
        reviewer_code = _questionnaire_text(row["Reviewer Employee Code"], "Reviewer Employee Code", row_number, required=True, maximum=30)
        kpi_code = _questionnaire_text(row["KPI Code"], "KPI Code", row_number, required=True, maximum=100).upper()
        key = (cycle_code, employee_code, reviewer_code, kpi_code)
        if key in kpi_rating_keys:
            raise ValidationError(f"KPI rating key appears more than once: {'/'.join(key)}.")
        kpi_rating_keys.add(key)
        kpi_ratings.append({
            "review_key": (cycle_code, employee_code, reviewer_code),
            "kpi_code": kpi_code,
            "baseline_target": _performance_goal_decimal(row["Baseline Target"], "Baseline Target", row_number),
            "adjusted_target": _performance_goal_decimal(row["Adjusted Target"], "Adjusted Target", row_number),
            "current_value": _performance_review_optional_decimal(row["Current Value"], "Current Value", row_number, maximum=Decimal("1000000000000")),
            "self_score": _performance_review_optional_decimal(row["Self Score"], "Self Score", row_number, maximum=Decimal("100")),
            "manager_score": _performance_review_optional_decimal(row["Manager Score"], "Manager Score", row_number, maximum=Decimal("100")),
            "weight": _performance_goal_decimal(row["Weight"], "Weight", row_number, maximum=Decimal("100")),
            "note": _questionnaire_text(row["Note"], "Note", row_number, maximum=5000),
        })
        cycle_codes.add(cycle_code)
        employee_codes.add(employee_code)
        reviewer_codes.add(reviewer_code)
        kpi_codes.add(kpi_code)
    if not reviews:
        raise ValidationError("The workbook contains no Performance Reviews rows.")
    if any(rating["review_key"] not in review_keys for rating in ratings):
        raise ValidationError("Every Competency Ratings row must have a matching Performance Reviews row.")
    if any(rating["review_key"] not in review_keys for rating in kpi_ratings):
        raise ValidationError("Every KPI Ratings row must have a matching Performance Reviews row.")

    cycles = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.filter(company=company, code__in=cycle_codes)
    }
    if set(cycles) != cycle_codes:
        raise ValidationError("A referenced Performance Cycle was not found in the selected company.")
    employees = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company,
            employee_id__in=employee_codes | reviewer_codes,
            status=Employee.Status.ACTIVE,
        )
    }
    missing_employees = sorted((employee_codes | reviewer_codes) - set(employees))
    if missing_employees:
        raise ValidationError(f"Unknown or inactive employee code(s): {', '.join(missing_employees)}.")
    participant_pairs = set(
        PerformanceCycleParticipant.objects.filter(
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employees[code].pk for code in employee_codes],
        ).values_list("cycle_id", "employee_id")
    )
    missing_participants = sorted(
        f"{row['cycle_code']}/{row['employee_code']}"
        for row in reviews
        if (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk) not in participant_pairs
    )
    if missing_participants:
        raise ValidationError(f"Reviewed employees must be cycle participants: {', '.join(missing_participants)}.")
    competencies = {
        competency.code: competency
        for competency in Competency.objects.filter(company=company, code__in=competency_codes, active=True)
    }
    if set(competencies) != competency_codes:
        raise ValidationError("A referenced competency was not found or is inactive in the selected company.")
    kpis = {
        kpi.code: kpi
        for kpi in TalentKPI.objects.filter(company=company, code__in=kpi_codes, active=True)
    }
    if set(kpis) != kpi_codes:
        raise ValidationError("A referenced KPI was not found or is inactive in the selected company.")
    existing = {
        (review.cycle_id, review.employee_id, review.reviewer_id): review
        for review in PerformanceReview.objects.filter(
            company=company,
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employees[code].pk for code in employee_codes],
            reviewer_id__in=[employees[code].pk for code in reviewer_codes],
        )
    }
    imported_review_keys = {
        (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)
        for row in reviews
    }
    if any(review.status == PerformanceReview.Status.COMPLETED and key in imported_review_keys for key, review in existing.items()):
        raise ValidationError("Completed performance reviews cannot be updated.")
    return {
        "kind": "performance-review",
        "company_id": company.pk,
        "reviews": reviews,
        "ratings": ratings,
        "kpi_ratings": kpi_ratings,
        "competency_ids": {code: competency.pk for code, competency in competencies.items()},
        "kpi_ids": {code: kpi.pk for code, kpi in kpis.items()},
        "count": len(reviews),
        "rating_count": len(ratings) + len(kpi_ratings),
        "competency_rating_count": len(ratings),
        "kpi_rating_count": len(kpi_ratings),
        "create_count": sum((cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk) not in existing for row in reviews),
        "update_count": sum((cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk) in existing for row in reviews),
    }


def performance_review_import_preview_rows(payload):
    return [
        {"values": [row["cycle_code"], row["employee_code"], row["reviewer_code"], row["score"], row["status"]]}
        for row in payload.get("reviews", [])
    ]


@transaction.atomic
def apply_performance_review_import(company, payload):
    if payload.get("kind") != "performance-review" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated performance review import no longer matches the selected company.")
    from core.models import Employee

    reviews_rows = payload.get("reviews") or []
    cycle_codes = {row["cycle_code"] for row in reviews_rows}
    employee_codes = {row["employee_code"] for row in reviews_rows} | {row["reviewer_code"] for row in reviews_rows}
    cycles = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.select_for_update().filter(company=company, code__in=cycle_codes)
    }
    employees = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company, employee_id__in=employee_codes, status=Employee.Status.ACTIVE
        )
    }
    if set(cycles) != cycle_codes or set(employees) != employee_codes:
        raise ValidationError("The selected company, cycle, or employee scope changed; validate again.")
    participant_pairs = set(
        PerformanceCycleParticipant.objects.filter(
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employees[row["employee_code"]].pk for row in reviews_rows],
        ).values_list("cycle_id", "employee_id")
    )
    if any(
        (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk) not in participant_pairs
        for row in reviews_rows
    ):
        raise ValidationError("A reviewed employee is no longer a participant; validate again.")
    existing = {
        (review.cycle_id, review.employee_id, review.reviewer_id): review
        for review in PerformanceReview.objects.select_for_update().filter(
            company=company,
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employees[code].pk for code in {row["employee_code"] for row in reviews_rows}],
            reviewer_id__in=[employees[code].pk for code in {row["reviewer_code"] for row in reviews_rows}],
        )
    }
    imported_review_keys = {
        (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)
        for row in reviews_rows
    }
    if any(
        review.status == PerformanceReview.Status.COMPLETED and key in imported_review_keys
        for key, review in existing.items()
    ):
        raise ValidationError("Completed performance reviews cannot be updated; validate again.")
    creates = []
    updates = []
    targets_by_key = {}
    now = timezone.now()
    for row in reviews_rows:
        cycle = cycles[row["cycle_code"]]
        employee = employees[row["employee_code"]]
        reviewer = employees[row["reviewer_code"]]
        key = (cycle.pk, employee.pk, reviewer.pk)
        target = existing.get(key)
        if target is None:
            target = PerformanceReview(company=company, cycle=cycle, employee=employee, reviewer=reviewer)
            creates.append(target)
        target.score = row["score"]
        target.strengths = row["strengths"]
        target.development_plan = row["development_plan"]
        target.status = row["status"]
        target.updated_at = now
        targets_by_key[key] = target
        if target.pk:
            updates.append(target)
    if creates:
        PerformanceReview.objects.bulk_create(creates, batch_size=500)
    all_reviews = creates + updates
    ratings_rows = payload.get("ratings") or []
    competency_ids = payload.get("competency_ids") or {}
    review_targets = {key: target for key, target in targets_by_key.items()}
    review_rows_by_key = {
        (row["cycle_code"], row["employee_code"], row["reviewer_code"]): row
        for row in reviews_rows
    }
    existing_ratings = {
        (rating.review_id, rating.competency_id): rating
        for rating in PerformanceReviewCompetency.objects.select_for_update().filter(
            review_id__in=[review.pk for review in all_reviews],
            competency_id__in=list(competency_ids.values()),
        )
    }
    rating_creates = []
    rating_updates = []
    for row in ratings_rows:
        review_row = review_rows_by_key[row["review_key"]]
        review = review_targets[(cycles[review_row["cycle_code"]].pk, employees[review_row["employee_code"]].pk, employees[review_row["reviewer_code"]].pk)]
        competency_id = competency_ids[row["competency_code"]]
        target = existing_ratings.get((review.pk, competency_id))
        if target is None:
            target = PerformanceReviewCompetency(review=review, competency_id=competency_id)
            rating_creates.append(target)
        target.rating = row["rating"]
        target.weight = row["weight"]
        target.note = row["note"]
        target.updated_at = now
        if target.pk:
            rating_updates.append(target)
    if rating_creates:
        PerformanceReviewCompetency.objects.bulk_create(rating_creates, batch_size=500)
    if rating_updates:
        PerformanceReviewCompetency.objects.bulk_update(
            rating_updates, ["rating", "weight", "note", "updated_at"], batch_size=500
        )
    kpi_ratings_rows = payload.get("kpi_ratings") or []
    kpi_ids = payload.get("kpi_ids") or {}
    existing_kpi_ratings = {
        (rating.review_id, rating.kpi_id): rating
        for rating in PerformanceReviewKPI.objects.select_for_update().filter(
            review_id__in=[review.pk for review in all_reviews],
            kpi_id__in=list(kpi_ids.values()),
        )
    }
    kpi_rating_creates = []
    kpi_rating_updates = []
    for row in kpi_ratings_rows:
        review_row = review_rows_by_key[row["review_key"]]
        review = review_targets[(cycles[review_row["cycle_code"]].pk, employees[review_row["employee_code"]].pk, employees[review_row["reviewer_code"]].pk)]
        kpi_id = kpi_ids[row["kpi_code"]]
        target = existing_kpi_ratings.get((review.pk, kpi_id))
        if target is None:
            target = PerformanceReviewKPI(review=review, kpi_id=kpi_id)
            kpi_rating_creates.append(target)
        target.baseline_target = row["baseline_target"]
        target.adjusted_target = row["adjusted_target"]
        target.current_value = row["current_value"]
        target.self_score = row["self_score"]
        target.manager_score = row["manager_score"]
        target.weight = row["weight"]
        target.status = target.calculate_status()
        target.note = row["note"]
        target.updated_at = now
        if target.pk:
            kpi_rating_updates.append(target)
    if kpi_rating_creates:
        PerformanceReviewKPI.objects.bulk_create(kpi_rating_creates, batch_size=500)
    if kpi_rating_updates:
        PerformanceReviewKPI.objects.bulk_update(
            kpi_rating_updates,
            ["baseline_target", "adjusted_target", "current_value", "self_score", "manager_score", "weight", "status", "note", "updated_at"],
            batch_size=500,
        )
    if updates:
        PerformanceReview.objects.bulk_update(
            updates, ["score", "strengths", "development_plan", "status", "updated_at"], batch_size=500
        )
    return {
        "created": len(creates) + len(rating_creates) + len(kpi_rating_creates),
        "updated": len(updates) + len(rating_updates) + len(kpi_rating_updates),
        "total": len(reviews_rows) + len(ratings_rows) + len(kpi_ratings_rows),
    }


def _feedback_request_workbook_bytes(*, include_example=False):
    rows_by_sheet = {name: [list(headers)] for name, headers in FEEDBACK_REQUEST_SHEETS.items()}
    if include_example:
        rows_by_sheet["Feedback Requests"].append([
            "COMPANY-CODE", "CYCLE-001", "EMP-002", "EMP-001", "peer", "requested",
        ])
    rows_by_sheet["Instructions"].extend([
        ["Scope", "Company Code, Cycle Code, Employee Code, and Reviewer Employee Code must resolve in the same company."],
        ["Review", "A matching Performance Review must already exist for the cycle, employee, and reviewer."],
        ["Template", "The cycle must have an active Feedback Template before a request can be imported."],
        ["Reviewer Group", "Use manager, subordinate, or peer. External contacts are not part of this GS adaptation."],
        ["Lifecycle", "Requested and In Progress are accepted. Submitted feedback requests are immutable."],
        ["Retry", "Re-importing the same Review and Reviewer Employee Code updates the existing request."],
        ["Status", "Validate and preview the complete workbook before confirming the import."],
    ])
    return _xlsx_workbook_bytes(rows_by_sheet)


def feedback_request_template_response(_company, *, include_example=False):
    from django.http import HttpResponse

    response = HttpResponse(
        _feedback_request_workbook_bytes(include_example=include_example),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    suffix = "example" if include_example else "template"
    response["Content-Disposition"] = f'attachment; filename="feedback-request-{suffix}.xlsx"'
    return response


def validate_feedback_request_import(company, content):
    sheets = _questionnaire_rows(
        content,
        expected_sheets=FEEDBACK_REQUEST_SHEETS,
        workbook_name="360 Feedback Request Import",
    )
    from core.models import Employee

    company_code = str(getattr(company, "code", "")).strip()
    rows = []
    keys = set()
    cycle_codes = set()
    employee_codes = set()
    reviewer_codes = set()
    for row_number, row in sheets["Feedback Requests"]:
        row_company = _questionnaire_text(row["Company Code"], "Company Code", row_number, required=True, maximum=100)
        if row_company.casefold() != company_code.casefold():
            raise ValidationError(f"Company Code on row {row_number} does not match the active company.")
        cycle_code = _questionnaire_text(row["Cycle Code"], "Cycle Code", row_number, required=True, maximum=50).upper()
        employee_code = _questionnaire_text(row["Employee Code"], "Employee Code", row_number, required=True, maximum=30)
        reviewer_code = _questionnaire_text(row["Reviewer Employee Code"], "Reviewer Employee Code", row_number, required=True, maximum=30)
        key = (cycle_code, employee_code, reviewer_code)
        if key in keys:
            raise ValidationError(f"Feedback request key appears more than once: {'/'.join(key)}.")
        keys.add(key)
        group = _questionnaire_text(row["Reviewer Group"], "Reviewer Group", row_number, required=True).casefold()
        if group not in {
            PerformanceFeedbackRequest.ReviewerGroup.MANAGER,
            PerformanceFeedbackRequest.ReviewerGroup.SUBORDINATE,
            PerformanceFeedbackRequest.ReviewerGroup.PEER,
        }:
            raise ValidationError(f"Reviewer Group on row {row_number} must be manager, subordinate, or peer.")
        status = _questionnaire_text(row["Status"], "Status", row_number, required=True).casefold()
        if status not in {
            PerformanceFeedbackRequest.Status.REQUESTED,
            PerformanceFeedbackRequest.Status.IN_PROGRESS,
        }:
            raise ValidationError(f"Status on row {row_number} must be Requested or In Progress.")
        if employee_code == reviewer_code:
            raise ValidationError(f"Employee cannot review themselves on row {row_number}.")
        rows.append({
            "cycle_code": cycle_code,
            "employee_code": employee_code,
            "reviewer_code": reviewer_code,
            "reviewer_group": group,
            "status": status,
        })
        cycle_codes.add(cycle_code)
        employee_codes.add(employee_code)
        reviewer_codes.add(reviewer_code)
    if not rows:
        raise ValidationError("The workbook contains no Feedback Requests rows.")

    cycles = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.filter(company=company, code__in=cycle_codes)
    }
    if set(cycles) != cycle_codes:
        raise ValidationError("A referenced Performance Cycle was not found in the selected company.")
    employees = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company,
            employee_id__in=employee_codes | reviewer_codes,
            status=Employee.Status.ACTIVE,
        )
    }
    if set(employees) != employee_codes | reviewer_codes:
        raise ValidationError("A referenced employee is unknown or inactive in the selected company.")
    participant_pairs = set(
        PerformanceCycleParticipant.objects.filter(
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employees[code].pk for code in employee_codes],
        ).values_list("cycle_id", "employee_id")
    )
    if any(
        (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk) not in participant_pairs
        for row in rows
    ):
        raise ValidationError("Every feedback subject must be a participant in the selected cycle.")
    reviews = {
        (review.cycle_id, review.employee_id, review.reviewer_id): review
        for review in PerformanceReview.objects.filter(
            company=company,
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employees[code].pk for code in employee_codes],
            reviewer_id__in=[employees[code].pk for code in reviewer_codes],
        ).select_related("cycle", "cycle__feedback_template")
    }
    missing_reviews = sorted(
        "/".join(row[key] for key in ("cycle_code", "employee_code", "reviewer_code"))
        for row in rows
        if (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk) not in reviews
    )
    if missing_reviews:
        raise ValidationError(f"Create the matching Performance Review first: {', '.join(missing_reviews)}.")
    without_template = sorted(
        row["cycle_code"]
        for row in rows
        if not reviews[(cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)].cycle.feedback_template_id
        or reviews[(cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)].cycle.feedback_template.state != FeedbackTemplate.State.ACTIVE
    )
    if without_template:
        raise ValidationError(f"The cycle must have an active Feedback Template: {', '.join(sorted(set(without_template)))}.")
    existing = {
        (request.review_id, request.reviewer_id): request
        for request in PerformanceFeedbackRequest.objects.filter(
            review_id__in=[review.pk for review in reviews.values()],
            reviewer_id__in=[employees[code].pk for code in reviewer_codes],
        )
    }
    imported_review_keys = {
        (reviews[(cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)].pk, employees[row["reviewer_code"]].pk)
        for row in rows
    }
    if any(request.status == PerformanceFeedbackRequest.Status.SUBMITTED and key in imported_review_keys for key, request in existing.items()):
        raise ValidationError("Submitted feedback requests cannot be updated.")
    return {
        "kind": "feedback-request",
        "company_id": company.pk,
        "rows": rows,
        "count": len(rows),
        "create_count": sum((reviews[(cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)].pk, employees[row["reviewer_code"]].pk) not in existing for row in rows),
        "update_count": sum((reviews[(cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)].pk, employees[row["reviewer_code"]].pk) in existing for row in rows),
    }


def feedback_request_import_preview_rows(payload):
    return [
        {"values": [row["cycle_code"], row["employee_code"], row["reviewer_code"], row["reviewer_group"], row["status"]]}
        for row in payload.get("rows", [])
    ]


@transaction.atomic
def apply_feedback_request_import(company, payload):
    if payload.get("kind") != "feedback-request" or payload.get("company_id") != company.pk:
        raise ValidationError("The validated feedback request import no longer matches the selected company.")
    from core.models import Employee

    rows = payload.get("rows") or []
    cycle_codes = {row["cycle_code"] for row in rows}
    employee_codes = {row["employee_code"] for row in rows} | {row["reviewer_code"] for row in rows}
    cycles = {
        cycle.code: cycle
        for cycle in PerformanceCycle.objects.select_for_update().filter(company=company, code__in=cycle_codes)
    }
    employees = {
        employee.employee_id: employee
        for employee in Employee.objects.filter(
            company=company, employee_id__in=employee_codes, status=Employee.Status.ACTIVE
        )
    }
    if set(cycles) != cycle_codes or set(employees) != employee_codes:
        raise ValidationError("The selected company, cycle, or employee scope changed; validate again.")
    reviews = {
        (review.cycle_id, review.employee_id, review.reviewer_id): review
        for review in PerformanceReview.objects.select_for_update().filter(
            company=company,
            cycle_id__in=[cycle.pk for cycle in cycles.values()],
            employee_id__in=[employees[row["employee_code"]].pk for row in rows],
            reviewer_id__in=[employees[row["reviewer_code"]].pk for row in rows],
        ).select_related("cycle", "cycle__feedback_template")
    }
    targets = []
    for row in rows:
        key = (cycles[row["cycle_code"]].pk, employees[row["employee_code"]].pk, employees[row["reviewer_code"]].pk)
        review = reviews.get(key)
        if review is None or not review.cycle.feedback_template_id or review.cycle.feedback_template.state != FeedbackTemplate.State.ACTIVE:
            raise ValidationError("A matching review with an active Feedback Template is required; validate again.")
        targets.append((row, review))
    existing = {
        (request.review_id, request.reviewer_id): request
        for request in PerformanceFeedbackRequest.objects.select_for_update().filter(
            review_id__in=[review.pk for _row, review in targets],
            reviewer_id__in=[employees[row["reviewer_code"]].pk for row, _review in targets],
        )
    }
    creates = []
    updates = []
    for row, review in targets:
        key = (review.pk, employees[row["reviewer_code"]].pk)
        target = existing.get(key)
        if target is not None and target.status == PerformanceFeedbackRequest.Status.SUBMITTED:
            raise ValidationError("Submitted feedback requests cannot be updated.")
        if target is None:
            target = PerformanceFeedbackRequest(review=review, reviewer=employees[row["reviewer_code"]])
            creates.append(target)
        target.reviewer_group = row["reviewer_group"]
        target.status = row["status"]
        target.updated_at = timezone.now()
        if target.pk:
            updates.append(target)
    if creates:
        PerformanceFeedbackRequest.objects.bulk_create(creates, batch_size=500)
    if updates:
        PerformanceFeedbackRequest.objects.bulk_update(
            updates, ["reviewer_group", "status", "updated_at"], batch_size=500
        )
    return {"created": len(creates), "updated": len(updates), "total": len(rows)}
