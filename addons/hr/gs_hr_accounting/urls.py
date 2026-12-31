from django.urls import path

from . import views


urlpatterns = [
    path(
        "app/payroll-runs/<int:pk>/accounting/retry/",
        views.retry_accrual_posting,
        name="gs_payroll_accrual_retry",
    ),
    path(
        "app/payroll-disbursements/<int:pk>/payment/",
        views.update_disbursement_payment,
        name="gs_payroll_disbursement_payment",
    ),
    path(
        "app/payroll-disbursements/<int:pk>/proof/",
        views.disbursement_payment_proof,
        name="gs_payroll_disbursement_proof",
    ),
    path(
        "app/payroll-disbursements/<int:pk>/accounting/retry/",
        views.retry_payment_posting,
        name="gs_payroll_disbursement_retry",
    ),
    path(
        "app/payroll-disbursements/<int:pk>/accounting/retry-settlement/",
        views.retry_settlement_sync_view,
        name="gs_payroll_disbursement_settlement_retry",
    ),
]
