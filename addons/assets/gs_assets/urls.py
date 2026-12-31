from django.urls import path

from . import views


urlpatterns = [
    path("apps/assets/dashboard/", views.asset_dashboard, name="gs_assets_dashboard"),
    path("apps/assets/barcodes/", views.asset_barcode_report, name="gs_assets_barcode_report"),
    path("apps/assets/barcodes.csv", views.asset_barcode_report_csv, name="gs_assets_barcode_report_csv"),
    path("mobile/assets/", views.asset_mobile_shell, name="gs_assets_mobile_shell"),
    path("mobile/assets/api/summary/", views.asset_mobile_summary, name="gs_assets_mobile_summary"),
    path("mobile/assets/api/assets/", views.asset_mobile_assets, name="gs_assets_mobile_assets"),
    path("mobile/assets/api/lookup/", views.asset_mobile_lookup, name="gs_assets_mobile_lookup"),
]
