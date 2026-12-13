from django.urls import path

from .views import (
    export_bpjs,
    generate_spt,
    generated_spt_download,
    export_coretax,
    mass_calculate_pesangon,
    payroll_bank_transfer,
    payroll_bank_transfer_download,
    previous_employer_attachment,
)


urlpatterns = [
    path(
        "app/indonesia-payroll-bank-transfer/generate/",
        payroll_bank_transfer,
        name="gs_hr_id_payroll_bank_transfer",
    ),
    path(
        "app/indonesia-payroll-bank-transfer/<int:pk>/download/",
        payroll_bank_transfer_download,
        name="gs_hr_id_bank_transfer_download",
    ),
    path(
        "app/indonesia-bpjs/<slug:report_type>/",
        export_bpjs,
        name="gs_hr_id_export_bpjs",
    ),
    path(
        "app/indonesia-coretax/<slug:report_type>/",
        export_coretax,
        name="gs_hr_id_export_coretax",
    ),
    path(
        "app/indonesia-pesangon/mass/",
        mass_calculate_pesangon,
        name="gs_hr_id_mass_calculate_pesangon",
    ),
    path(
        "app/indonesia-spt/generate/",
        generate_spt,
        name="gs_hr_id_generate_spt",
    ),
    path(
        "app/indonesia-generated-spt/<int:pk>/download/",
        generated_spt_download,
        name="gs_hr_id_generated_spt_download",
    ),
    path(
        "app/indonesia-previous-employer-tax-inputs/<int:pk>/attachment/",
        previous_employer_attachment,
        name="gs_hr_id_previous_employer_attachment",
    ),
]
