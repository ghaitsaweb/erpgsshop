from django.urls import path

from . import views


urlpatterns = [
    path("app/inventory-scanner/", views.inventory_scanner, name="inventory_scanner"),
    path("app/inventory-reports/overview/", views.inventory_overview, name="inventory_overview"),
    path("app/inventory-import/barcodes/", views.inventory_barcode_import, name="inventory_barcode_import"),
    path(
        "app/inventory-stock-counts/<int:stock_count_id>/scanner/",
        views.inventory_stock_count_scanner,
        name="inventory_stock_count_scanner",
    ),
]
