from django.contrib import admin

from .models import Asset, AssetCategory, AssetDocument, AssetImage, AssetStateLog, FacilityArea


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "asset_category", "pic", "facility_area", "state")
    list_filter = ("state", "company", "asset_category")
    search_fields = ("code", "name", "serial_number", "rfid", "location")


@admin.register(AssetCategory)
class AssetCategoryAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "parent", "active")
    list_filter = ("company", "active")
    search_fields = ("code", "name")


@admin.register(FacilityArea)
class FacilityAreaAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "branch", "parent", "active")
    list_filter = ("company", "branch", "active")
    search_fields = ("code", "name")


@admin.register(AssetStateLog)
class AssetStateLogAdmin(admin.ModelAdmin):
    list_display = ("asset", "state_from", "state_to", "source", "changed_by", "created_at")
    list_filter = ("state_to", "source")
    search_fields = ("asset__code", "asset__name", "note")
    readonly_fields = tuple(field.name for field in AssetStateLog._meta.fields)


@admin.register(AssetImage)
class AssetImageAdmin(admin.ModelAdmin):
    list_display = ("asset", "name", "is_default", "created_at")
    search_fields = ("asset__code", "asset__name", "name")


@admin.register(AssetDocument)
class AssetDocumentAdmin(admin.ModelAdmin):
    list_display = ("asset", "name", "expiry_date", "alert_days", "active")
    list_filter = ("active", "expiry_date")
    search_fields = ("asset__code", "asset__name", "name")
