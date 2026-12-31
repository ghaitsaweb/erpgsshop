from django.urls import path

from . import views


urlpatterns = [
    path("apps/assets/control/reports/", views.asset_control_reports, name="gs_asset_control_reports"),
    path("apps/assets/control/reports/movements.csv", views.asset_movement_report_csv, name="gs_asset_movement_report_csv"),
    path("apps/assets/control/reports/usages.csv", views.asset_usage_report_csv, name="gs_asset_usage_report_csv"),
    path("apps/assets/control/reports/physical-verifications.csv", views.asset_physical_verification_report_csv, name="gs_asset_verification_report_csv"),
    path("apps/assets/control/reports/custody.csv", views.employee_asset_custody_report_csv, name="gs_asset_custody_report_csv"),
    path("apps/assets/control/mobile/summary/", views.asset_control_mobile_summary, name="gs_asset_control_mobile_summary"),
    path("apps/assets/control/mobile/queue/", views.asset_control_mobile_queue, name="gs_asset_control_mobile_queue"),
]
