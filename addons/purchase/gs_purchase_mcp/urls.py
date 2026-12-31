from django.urls import path

from . import views


urlpatterns = [
    path("api/mcp/purchase/catalog/", views.purchase_mcp_catalog, name="gs_purchase_mcp_catalog"),
    path("api/mcp/purchase/snapshot/", views.purchase_mcp_snapshot, name="gs_purchase_mcp_snapshot"),
]
