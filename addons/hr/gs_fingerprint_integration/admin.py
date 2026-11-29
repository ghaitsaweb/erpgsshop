from django.contrib import admin

from core.models import Company, Employee

from .models import FingerprintDevice, FingerprintEnrollment, FingerprintSyncRun


class CompanyScopedAdmin(admin.ModelAdmin):
    company_lookup = "company_id"

    def _company_ids(self, request):
        return Employee.objects.filter(user=request.user).values("company_id")

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if request.user.is_superuser:
            return queryset
        return queryset.filter(**{f"{self.company_lookup}__in": self._company_ids(request)})

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if not request.user.is_superuser:
            company_ids = self._company_ids(request)
            if db_field.remote_field.model is Company:
                kwargs["queryset"] = Company.objects.filter(pk__in=company_ids)
            elif db_field.remote_field.model is Employee:
                kwargs["queryset"] = Employee.objects.filter(company_id__in=company_ids)
            elif db_field.remote_field.model is FingerprintDevice:
                kwargs["queryset"] = FingerprintDevice.objects.filter(company_id__in=company_ids)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(FingerprintDevice)
class FingerprintDeviceAdmin(CompanyScopedAdmin):
    list_display = ("code", "name", "company", "active", "require_approval", "last_synced_at")
    readonly_fields = ("last_event_key", "last_synced_at", "last_error")


@admin.register(FingerprintEnrollment)
class FingerprintEnrollmentAdmin(CompanyScopedAdmin):
    company_lookup = "device__company_id"
    list_display = ("device", "employee", "device_user_id", "fingerprint_index", "active")


@admin.register(FingerprintSyncRun)
class FingerprintSyncRunAdmin(CompanyScopedAdmin):
    company_lookup = "device__company_id"
    list_display = ("device", "status", "received_count", "created_count", "duplicate_count", "created_at")
    readonly_fields = (
        "device", "status", "received_count", "created_count", "duplicate_count",
        "error_message", "completed_at", "created_at", "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
