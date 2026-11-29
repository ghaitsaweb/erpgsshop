from django.db import models
from django.utils import timezone

from core.models import Company, Employee, TimeStampedModel


class FingerprintDevice(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="fingerprint_devices")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    endpoint = models.CharField(max_length=255, blank=True)
    timezone = models.CharField(max_length=64, default="Asia/Jakarta")
    require_approval = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    last_event_key = models.CharField(max_length=160, blank=True, editable=False)
    last_synced_at = models.DateTimeField(blank=True, null=True, editable=False)
    last_error = models.TextField(blank=True, editable=False)

    class Meta:
        ordering = ["company__name", "code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_fingerprint_device_code")
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


class FingerprintEnrollment(TimeStampedModel):
    device = models.ForeignKey(FingerprintDevice, on_delete=models.CASCADE, related_name="enrollments")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="fingerprint_enrollments")
    device_user_id = models.CharField(max_length=80)
    fingerprint_index = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)
    enrolled_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["device", "device_user_id", "fingerprint_index"]
        constraints = [
            models.UniqueConstraint(
                fields=["device", "device_user_id"],
                name="unique_fingerprint_device_user",
            )
        ]

    def clean(self):
        super().clean()
        if self.device_id and self.employee_id and self.device.company_id != self.employee.company_id:
            from django.core.exceptions import ValidationError

            raise ValidationError({"employee": "Employee must belong to the fingerprint device company."})

    def __str__(self):
        return f"{self.device} - {self.employee}"


class FingerprintSyncRun(TimeStampedModel):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    device = models.ForeignKey(FingerprintDevice, on_delete=models.PROTECT, related_name="sync_runs")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING)
    received_count = models.PositiveIntegerField(default=0)
    created_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True)
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.device} - {self.status}"
