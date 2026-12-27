from django.urls import path

from .views import talent_catalog_import


urlpatterns = [
    path("app/talent-import/<slug:kind>/", talent_catalog_import, name="talent_catalog_import"),
]
