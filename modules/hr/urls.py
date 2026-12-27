from django.urls import path

from . import (
    attendance_biometrics,
    bonus_worksheet,
    leave_attachments,
    payroll_documents,
    payroll_reports,
    payroll_status,
    payslip_locations,
    raw_attendance,
    live_tracking,
    recruitment_views,
    recruitment_documents,
    portal_views,
)


urlpatterns = [
    path("jobs/<str:company_code>/", portal_views.public_job_portal, name="public_job_portal"),
    path("jobs/<str:company_code>/<slug:portal_slug>/", portal_views.public_job_detail, name="public_job_detail"),
    path("jobs/<str:company_code>/<slug:portal_slug>/apply/", portal_views.public_job_apply, name="public_job_apply"),
    path("jobs/<str:company_code>/<slug:portal_slug>/success/", portal_views.public_job_application_success, name="public_job_application_success"),
    path(
        "app/recruitment-offer-letters/<int:pk>/print.pdf",
        recruitment_documents.offer_letter_pdf,
        name="recruitment_offer_letter_pdf",
    ),
    path(
        "app/candidates/<int:pk>/merge/",
        recruitment_views.candidate_merge,
        name="candidate_merge",
    ),
    path(
        "app/payroll-runs/<int:pk>/status/",
        payroll_status.payroll_run_status,
        name="payroll_run_status",
    ),
    path("app/payroll-report/", payroll_reports.payroll_report, name="payroll_report"),
    path("app/bonus-payslips/<int:pk>/worksheet.xlsx", bonus_worksheet.bonus_worksheet_template, name="payroll_bonus_worksheet_template"),
    path("app/bonus-payslips/<int:pk>/import/", bonus_worksheet.bonus_worksheet_import, name="payroll_bonus_worksheet_import"),
    path(
        "app/payslips/<int:pk>/print.pdf",
        payroll_documents.payslip_pdf,
        name="payroll_payslip_pdf",
    ),
    path(
        "app/payslips/<int:pk>/send/",
        payroll_documents.send_payslip_email,
        name="payroll_payslip_send",
    ),
    path(
        "app/payslips/<int:pk>/recompute-locations/",
        payslip_locations.recompute_payslip_locations,
        name="payroll_payslip_recompute_locations",
    ),
    path(
        "app/bonus-payslip-lines/<int:pk>/print.pdf",
        payroll_documents.bonus_payslip_pdf,
        name="payroll_bonus_payslip_pdf",
    ),
    path(
        "app/bonus-payslips/<int:pk>/print.zip",
        payroll_documents.bonus_payslip_cycle_pdf,
        name="payroll_bonus_cycle_pdf",
    ),
    path(
        "app/bonus-payslips/<int:pk>/send/",
        payroll_documents.send_bonus_payslip_cycle,
        name="payroll_bonus_cycle_send",
    ),
    path(
        "app/leave-requests/<int:pk>/attachment/",
        leave_attachments.leave_request_attachment,
        name="leave_request_attachment",
    ),
    path(
        "hr/attendance/face-enroll/",
        attendance_biometrics.attendance_face_enroll,
        name="hr_attendance_face_enroll",
    ),
    path(
        "hr/attendance/punch/",
        raw_attendance.attendance_punch,
        name="hr_attendance_punch",
    ),
    path(
        "hr/mobile/live-tracking/policy/",
        live_tracking.live_tracking_policy_api,
        name="hr_live_tracking_policy_api",
    ),
    path(
        "hr/mobile/live-tracking/sessions/active/",
        live_tracking.live_tracking_active_api,
        name="hr_live_tracking_active_api",
    ),
    path(
        "hr/mobile/live-tracking/sessions/start/",
        live_tracking.live_tracking_start_api,
        name="hr_live_tracking_start_api",
    ),
    path(
        "hr/mobile/live-tracking/sessions/<int:pk>/",
        live_tracking.live_tracking_detail_api,
        name="hr_live_tracking_detail_api",
    ),
    path(
        "hr/mobile/live-tracking/sessions/<int:pk>/stop/",
        live_tracking.live_tracking_stop_api,
        name="hr_live_tracking_stop_api",
    ),
    path(
        "hr/mobile/live-tracking/sessions/<int:pk>/locations/",
        live_tracking.live_tracking_location_api,
        name="hr_live_tracking_location_api",
    ),
]
