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
)


urlpatterns = [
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
]
