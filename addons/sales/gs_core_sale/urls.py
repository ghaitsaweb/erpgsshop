from django.urls import path

from . import views


urlpatterns = [
    path("app/direct-sales/<int:pk>/confirm/", views.direct_sale_confirm, name="gs_direct_sale_confirm"),
]
