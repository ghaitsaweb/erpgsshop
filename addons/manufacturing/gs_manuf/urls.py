from django.urls import path

from . import views


urlpatterns = [
    path("apps/manufacturing/kiosk/", views.manufacturing_kiosk, name="gs_manuf_kiosk"),
    path("apps/manufacturing/kiosk/action/", views.manufacturing_kiosk_action, name="gs_manuf_kiosk_action"),
    path("apps/manufacturing/schedule-gantt/", views.manufacturing_schedule_gantt, name="gs_manuf_schedule_gantt"),
    path("apps/manufacturing/reports/", views.manufacturing_reports, name="gs_manuf_reports"),
]
