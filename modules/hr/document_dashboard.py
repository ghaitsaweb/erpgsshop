"""Module-owned Employee Documents compliance board and replacement defaults."""

from django.db.models import Count, F, Q
from django.shortcuts import render

from .access import scope_hr_queryset
from .models import Department, DocumentType, EmployeeDocument


MAX_DASHBOARD_CARDS_PER_STATUS = 50
MAX_DASHBOARD_FILTER_OPTIONS = 200


def employee_document_create_initial(request):
    replacement_id = request.GET.get("replace", "").strip()
    if not replacement_id.isdecimal():
        return None
    replacement = (
        scope_hr_queryset(
            request.user,
            "employee-documents",
            EmployeeDocument.objects.filter(
                status=EmployeeDocument.Status.ACTIVE,
                is_latest_version=True,
                document_type__allow_multiple_versions=False,
            ),
        )
        .only(
            "pk", "employee_id", "document_type_id", "issued_date", "expiry_date"
        )
        .filter(pk=int(replacement_id))
        .first()
    )
    if replacement is None:
        return None
    return {
        "replacement_document": replacement.pk,
        "employee": replacement.employee_id,
        "document_type": replacement.document_type_id,
        "issued_date": replacement.issued_date,
        "expiry_date": replacement.expiry_date,
    }


def employee_document_dashboard(*, request, entity, config, queryset, can_add, can_change):
    if request.GET.get("view") == "table":
        return None

    source = queryset.exclude(status=EmployeeDocument.Status.ARCHIVED).filter(
        is_latest_version=True
    )
    department_ids = source.order_by().exclude(department_id=None).values("department_id").distinct()
    document_type_ids = source.order_by().values("document_type_id").distinct()

    query = request.GET.get("q", "").strip()[:100]
    department_id = request.GET.get("department", "").strip()
    document_type_id = request.GET.get("document_type", "").strip()
    compliance = request.GET.get("compliance", "").strip()
    if query:
        source = source.filter(
            Q(name__icontains=query)
            | Q(document_code__icontains=query)
            | Q(employee__name__icontains=query)
            | Q(document_type__name__icontains=query)
        )
    if department_id.isdecimal():
        source = source.filter(department_id=int(department_id))
    if document_type_id.isdecimal():
        source = source.filter(document_type_id=int(document_type_id))
    if compliance in EmployeeDocument.ComplianceStatus.values:
        source = source.filter(compliance_status=compliance)
    else:
        compliance = ""

    counts = source.aggregate(
        valid=Count("pk", filter=Q(document_status=EmployeeDocument.DocumentStatus.VALID)),
        expiring=Count("pk", filter=Q(document_status=EmployeeDocument.DocumentStatus.EXPIRING)),
        expired=Count("pk", filter=Q(document_status=EmployeeDocument.DocumentStatus.EXPIRED)),
    )
    columns = []
    for status, label in (
        (EmployeeDocument.DocumentStatus.VALID, "Active & Valid"),
        (EmployeeDocument.DocumentStatus.EXPIRING, "Expiring Soon"),
        (EmployeeDocument.DocumentStatus.EXPIRED, "Expired"),
    ):
        records = list(
            source.filter(document_status=status)
            .select_related("employee", "department", "job_position", "document_type", "replaced_by")
            .order_by(F("expiry_date").asc(nulls_last=True), "name", "pk")[
                : MAX_DASHBOARD_CARDS_PER_STATUS + 1
            ]
        )
        columns.append({
            "key": status,
            "label": label,
            "count": counts[status],
            "records": records[:MAX_DASHBOARD_CARDS_PER_STATUS],
            "has_more": len(records) > MAX_DASHBOARD_CARDS_PER_STATUS,
        })

    departments = Department.objects.filter(pk__in=department_ids).order_by("name", "pk")[
        :MAX_DASHBOARD_FILTER_OPTIONS
    ]
    document_types = DocumentType.objects.filter(
        pk__in=document_type_ids,
        active=True,
    ).order_by("name", "pk")[:MAX_DASHBOARD_FILTER_OPTIONS]
    return render(request, "hr/employee_document_dashboard.html", {
        "entity": entity,
        "config": config,
        "columns": columns,
        "query": query,
        "selected_department": int(department_id) if department_id.isdecimal() else None,
        "selected_document_type": int(document_type_id) if document_type_id.isdecimal() else None,
        "selected_compliance": compliance,
        "departments": departments,
        "document_types": document_types,
        "can_add": can_add,
        "can_change": can_change,
        "can_bulk_upload": request.user.has_perm("gsshop_hr.add_employeedocumentbulkupload"),
    })
