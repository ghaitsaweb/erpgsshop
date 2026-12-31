from django.urls import path

from . import views


urlpatterns = [
    path(
        "app/sales/<int:pk>/intercompany-purchase/",
        views.create_intercompany_purchase,
        name="gs_intercompany_purchase_create",
    ),
    path(
        "app/purchases/<int:pk>/intercompany-sale/",
        views.create_intercompany_sale,
        name="gs_intercompany_sale_create",
    ),
]
