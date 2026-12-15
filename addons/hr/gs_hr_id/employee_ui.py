from django.urls import reverse

from core.models import Employee
from modules.hr.access import scope_hr_queryset

from .models import EmployeeIndonesiaTaxProfile


def employee_indonesia_detail_context(_request, employee, _base_context):
    profile = EmployeeIndonesiaTaxProfile.objects.filter(employee=employee).select_related(
        "ptkp",
        "tax_object_code",
        "tax_facility",
        "tax_document",
        "kpp",
    ).first()
    if profile is None:
        return {
            "record_links": [{
                "label": "Create Indonesia Tax Information",
                "url": (
                    reverse("entity_create", kwargs={"entity": "indonesia-employee-tax-profiles"})
                    + f"?employee={employee.pk}"
                ),
                "primary": False,
            }],
            "detail_sections": [{
                "title": "Tax Information",
                "rows": [("Status", "Indonesia tax profile is not configured")],
            }],
        }

    return {
        "record_links": [{
            "label": "Edit Indonesia Tax Information",
            "url": reverse(
                "entity_edit",
                kwargs={"entity": "indonesia-employee-tax-profiles", "pk": profile.pk},
            ),
            "primary": False,
        }],
        "detail_sections": [
            {
                "title": "Tax Status",
                "rows": [
                    ("Is Expatriate", "Yes" if profile.is_expatriate else "No"),
                    ("Have NPWP", "Yes" if profile.have_npwp else "No"),
                    ("NPWP No", profile.npwp_no),
                    ("Has Multiple Employers", "Yes" if profile.has_multiple_employers else "No"),
                ],
            },
            {
                "title": "Tax Configuration",
                "rows": [
                    ("Employee Tax Category", profile.get_employee_tax_category_display()),
                    ("Employee Tax Status", profile.get_employee_tax_status_display()),
                    ("Tax Calculation Method", profile.get_tax_calculation_method_display()),
                ],
            },
            {
                "title": "Tax References",
                "rows": [
                    ("PTKP", profile.ptkp),
                    ("Tax Object Code", profile.tax_object_code),
                ],
            },
            {
                "title": "Tax Facility & Documents",
                "rows": [
                    ("Tax Facility", profile.tax_facility),
                    ("Tax Document", profile.tax_document),
                    ("KPP", profile.kpp),
                ],
            },
            {
                "title": "BPJS Information",
                "rows": [
                    ("BPJS Ketenagakerjaan No", profile.bpjs_tk_no),
                    ("BPJS Ketenagakerjaan Date", profile.bpjs_tk_date),
                    ("BPJS Kesehatan No", profile.bpjs_kesehatan_no),
                    ("BPJS Kesehatan Date", profile.bpjs_kesehatan_date),
                ],
            },
        ],
    }


def employee_tax_profile_create_initial(request):
    employee_id = request.GET.get("employee", "")
    if employee_id.isdecimal() and int(employee_id) > 0:
        return {"employee": int(employee_id)}
    return {}


def ptkp_change_create_initial(request):
    employee = (
        scope_hr_queryset(
            request.user,
            "indonesia-ptkp-change-statuses",
            Employee.objects.filter(
                user=request.user,
                indonesia_tax_profile__isnull=False,
            ),
        )
        .order_by("pk")
        .first()
    )
    return {"employee": employee.pk} if employee else {}
