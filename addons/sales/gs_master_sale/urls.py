from django.urls import path

from . import views


urlpatterns = [
    path("app/sales/<int:pk>/apply-pricelist/", views.apply_pricelist, name="gs_sales_apply_pricelist"),
    path("app/sales/<int:pk>/apply-promotion/", views.apply_promotion, name="gs_sales_apply_promotion"),
    path("app/sales/<int:pk>/salespeople/", views.sales_assignments, name="gs_sales_assignments"),
    path("app/sales/<int:pk>/salespeople/<int:assignment_pk>/delete/", views.delete_sales_assignment, name="gs_sales_assignment_delete"),
    path("app/sales/blanket-orders/<int:pk>/release/", views.release_blanket, name="gs_sales_blanket_release"),
    path("app/sales/loyalty-accounts/<int:pk>/redeem/", views.redeem_loyalty, name="gs_sales_loyalty_redeem"),
]
