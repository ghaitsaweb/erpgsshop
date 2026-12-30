from django.urls import path

from . import views


urlpatterns = [
    path(
        "app/purchase-inventory/settings/",
        views.purchase_inventory_settings,
        name="purchase_inventory_settings",
    ),
]
