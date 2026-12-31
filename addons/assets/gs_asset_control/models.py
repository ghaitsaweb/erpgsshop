"""HMX-style Asset Control documents kept outside the Asset Register app."""

from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.models import Company, Employee, TimeStampedModel


def _document_code(prefix):
    return f"{prefix}-{uuid4().hex[:10].upper()}"


class AssetMovement(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        READY = "ready", "Ready to Transfer"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="asset_movements")
    branch = models.ForeignKey("organization.Branch", on_delete=models.PROTECT, blank=True, null=True, related_name="asset_movements")
    code = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=160)
    source_facility_area = models.ForeignKey(
        "gsshop_operations.FacilityArea", on_delete=models.PROTECT, related_name="outbound_asset_movements"
    )
    destination_facility_area = models.ForeignKey(
        "gsshop_operations.FacilityArea", on_delete=models.PROTECT, related_name="inbound_asset_movements"
    )
    requestor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="asset_movements_requested")
    target_transfer_date = models.DateField(default=timezone.localdate)
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    start_date = models.DateField(blank=True, null=True)
    end_date = models.DateField(blank=True, null=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_asset_movement_code_per_company"),
        ]

    def clean(self):
        super().clean()
        if not self.code:
            self.code = _document_code("MOV")
        if self.source_facility_area_id and self.source_facility_area.company_id != self.company_id:
            raise ValidationError({"source_facility_area": "Source facility area must belong to the company."})
        if self.destination_facility_area_id and self.destination_facility_area.company_id != self.company_id:
            raise ValidationError({"destination_facility_area": "Destination facility area must belong to the company."})
        if self.source_facility_area_id == self.destination_facility_area_id:
            raise ValidationError("Source and destination facility areas must be different.")

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = _document_code("MOV")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class AssetMovementLine(TimeStampedModel):
    movement = models.ForeignKey(AssetMovement, on_delete=models.CASCADE, related_name="lines")
    asset = models.ForeignKey("gsshop_operations.Asset", on_delete=models.PROTECT, related_name="movement_lines")
    from_facility_area = models.ForeignKey(
        "gsshop_operations.FacilityArea", on_delete=models.PROTECT, related_name="asset_movement_from_lines"
    )
    to_facility_area = models.ForeignKey(
        "gsshop_operations.FacilityArea", on_delete=models.PROTECT, related_name="asset_movement_to_lines"
    )
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["movement", "id"]
        constraints = [
            models.UniqueConstraint(fields=["movement", "asset"], name="unique_asset_per_movement"),
        ]

    def clean(self):
        super().clean()
        if self.asset_id and self.asset.company_id != self.movement.company_id:
            raise ValidationError({"asset": "Asset must belong to the movement company."})
        if self.from_facility_area_id and self.from_facility_area.company_id != self.movement.company_id:
            raise ValidationError({"from_facility_area": "Source area must belong to the movement company."})
        if self.to_facility_area_id and self.to_facility_area.company_id != self.movement.company_id:
            raise ValidationError({"to_facility_area": "Destination area must belong to the movement company."})
        if self.movement_id and self.from_facility_area_id != self.movement.source_facility_area_id:
            raise ValidationError({"from_facility_area": "Movement line source must match the movement header."})
        if self.movement_id and self.to_facility_area_id != self.movement.destination_facility_area_id:
            raise ValidationError({"to_facility_area": "Movement line destination must match the movement header."})

    def __str__(self):
        return f"{self.movement.code} · {self.asset.code}"


class AssetUsage(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        APPROVED = "approved", "Approved"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="asset_usages")
    branch = models.ForeignKey("organization.Branch", on_delete=models.PROTECT, blank=True, null=True, related_name="asset_usages")
    code = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=160, blank=True)
    asset = models.ForeignKey("gsshop_operations.Asset", on_delete=models.PROTECT, related_name="usage_records")
    operator = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="asset_usages")
    start_date = models.DateTimeField(default=timezone.now)
    end_date = models.DateTimeField(blank=True, null=True)
    hour_meter_start = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    hour_meter_end = models.DecimalField(max_digits=18, decimal_places=2, blank=True, null=True)
    odometer_start = models.PositiveIntegerField(default=0)
    odometer_end = models.PositiveIntegerField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    note = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["-start_date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_asset_usage_code_per_company"),
        ]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = _document_code("USE")
        if not self.name:
            self.name = f"Usage · {self.asset.code}" if self.asset_id else self.code
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.asset_id and self.asset.company_id != self.company_id:
            raise ValidationError({"asset": "Asset must belong to the usage company."})
        if self.operator_id and self.operator.company_id != self.company_id:
            raise ValidationError({"operator": "Operator must belong to the usage company."})
        if self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be before start date."})
        if self.hour_meter_end is not None and self.hour_meter_end < self.hour_meter_start:
            raise ValidationError({"hour_meter_end": "Hour meter cannot go backward."})
        if self.odometer_end is not None and self.odometer_end < self.odometer_start:
            raise ValidationError({"odometer_end": "Odometer cannot go backward."})

    @property
    def hour_meter(self):
        return max((self.hour_meter_end or self.hour_meter_start) - self.hour_meter_start, 0)

    @property
    def odometer_distance(self):
        return max((self.odometer_end or self.odometer_start) - self.odometer_start, 0)

    def __str__(self):
        return f"{self.code} - {self.asset}"


class AssetUsageLine(TimeStampedModel):
    usage = models.ForeignKey(AssetUsage, on_delete=models.CASCADE, related_name="lines")
    asset = models.ForeignKey("gsshop_operations.Asset", on_delete=models.PROTECT, related_name="usage_lines")
    sequence = models.PositiveIntegerField(default=1)
    start_date = models.DateTimeField(blank=True, null=True)
    end_date = models.DateTimeField(blank=True, null=True)
    operator = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="asset_usage_lines")
    hour_meter = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    odometer = models.PositiveIntegerField(default=0)
    note = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["usage", "sequence", "id"]
        constraints = [
            models.UniqueConstraint(fields=["usage", "sequence"], name="unique_asset_usage_line_sequence"),
        ]


class AssetPhysicalVerification(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_PROGRESS = "in_progress", "In Progress"
        VALIDATED = "validated", "Validated"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="asset_physical_verifications")
    branch = models.ForeignKey("organization.Branch", on_delete=models.PROTECT, blank=True, null=True, related_name="asset_physical_verifications")
    facility_area = models.ForeignKey("gsshop_operations.FacilityArea", on_delete=models.PROTECT, blank=True, null=True, related_name="asset_physical_verifications")
    code = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=160)
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["-start_date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_asset_verification_code_per_company"),
        ]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = _document_code("VER")
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class AssetPhysicalVerificationLine(TimeStampedModel):
    class Result(models.TextChoices):
        PENDING = "pending", "Pending"
        FOUND = "found", "Found"
        MISSING = "missing", "Missing"

    verification = models.ForeignKey(AssetPhysicalVerification, on_delete=models.CASCADE, related_name="lines")
    asset = models.ForeignKey("gsshop_operations.Asset", on_delete=models.PROTECT, related_name="physical_verification_lines")
    result = models.CharField(max_length=12, choices=Result.choices, default=Result.PENDING)
    current_facility_area = models.ForeignKey("gsshop_operations.FacilityArea", on_delete=models.PROTECT, blank=True, null=True, related_name="verification_current_lines")
    found_facility_area = models.ForeignKey("gsshop_operations.FacilityArea", on_delete=models.PROTECT, blank=True, null=True, related_name="verification_found_lines")
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["verification", "asset__code", "id"]
        constraints = [
            models.UniqueConstraint(fields=["verification", "asset"], name="unique_asset_per_physical_verification"),
        ]


class AssetMissingHistory(TimeStampedModel):
    asset = models.ForeignKey("gsshop_operations.Asset", on_delete=models.PROTECT, related_name="missing_histories")
    verification = models.ForeignKey(AssetPhysicalVerification, on_delete=models.PROTECT, related_name="missing_histories")
    marked_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["-marked_at", "-id"]


class EmployeeAssetRequest(TimeStampedModel):
    class RequestType(models.TextChoices):
        PERMANENT = "permanent", "Permanent Assignment"
        TEMPORARY = "temporary", "Temporary Loan"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        APPROVED = "approved", "Approved"
        HANDED_OVER = "handed_over", "Handed Over"
        PARTIALLY_RETURNED = "partially_returned", "Partially Returned"
        RETURNED = "returned", "Returned"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_asset_requests")
    branch = models.ForeignKey("organization.Branch", on_delete=models.PROTECT, blank=True, null=True, related_name="employee_asset_requests")
    code = models.CharField(max_length=40, blank=True)
    requester = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="asset_requests")
    request_type = models.CharField(max_length=16, choices=RequestType.choices, default=RequestType.PERMANENT)
    required_date = models.DateField(default=timezone.localdate)
    expected_return_date = models.DateField(blank=True, null=True)
    purpose = models.TextField()
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_employee_asset_request_code"),
        ]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = _document_code("EAR")
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.requester_id and self.requester.company_id != self.company_id:
            raise ValidationError({"requester": "Requester must belong to the request company."})
        if self.required_date and self.request_type == self.RequestType.TEMPORARY and self.expected_return_date:
            if self.expected_return_date < self.required_date:
                raise ValidationError({"expected_return_date": "Expected return cannot be before required date."})
        if self.status == self.Status.WAITING_APPROVAL and not self.purpose.strip():
            raise ValidationError({"purpose": "Purpose is required before submitting the request."})

    def __str__(self):
        return f"{self.code} - {self.requester.name}"


class EmployeeAssetRequestLine(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING = "pending", "Pending"
        HANDED_OVER = "handed_over", "Handed Over"
        RETURNED = "returned", "Returned"
        CANCELLED = "cancelled", "Cancelled"

    request = models.ForeignKey(EmployeeAssetRequest, on_delete=models.CASCADE, related_name="lines")
    asset = models.ForeignKey("gsshop_operations.Asset", on_delete=models.PROTECT, related_name="employee_request_lines")
    previous_pic = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="previous_request_asset_pics")
    previous_held_by = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="previous_request_asset_holders")
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    return_status = models.CharField(max_length=16, default="not_returned")
    notes = models.TextField(blank=True)
    timestamp = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["request", "id"]
        constraints = [
            models.UniqueConstraint(fields=["request", "asset"], name="unique_asset_per_employee_request"),
        ]


class EmployeeAssetReturn(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"

    request = models.ForeignKey(EmployeeAssetRequest, on_delete=models.PROTECT, related_name="returns")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="employee_asset_returns")
    branch = models.ForeignKey("organization.Branch", on_delete=models.PROTECT, blank=True, null=True, related_name="employee_asset_returns")
    code = models.CharField(max_length=40, blank=True)
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="asset_returns")
    requested_date = models.DateField(default=timezone.localdate)
    return_date = models.DateField(blank=True, null=True)
    actual_return_date = models.DateField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_employee_asset_return_code"),
        ]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = _document_code("EAT")
        if self.return_date is None and self.status == self.Status.CONFIRMED:
            self.return_date = timezone.localdate()
        return super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        if self.request_id and self.request.company_id != self.company_id:
            raise ValidationError({"request": "Source request must belong to the return company."})
        if self.employee_id and self.employee.company_id != self.company_id:
            raise ValidationError({"employee": "Employee must belong to the return company."})

    def __str__(self):
        return f"{self.code} - {self.employee.name}"


class EmployeeAssetReturnLine(TimeStampedModel):
    return_document = models.ForeignKey(EmployeeAssetReturn, on_delete=models.CASCADE, related_name="lines")
    asset = models.ForeignKey("gsshop_operations.Asset", on_delete=models.PROTECT, related_name="employee_return_lines")
    condition_in = models.CharField(max_length=24, choices=[("good", "Good"), ("damaged", "Damaged"), ("missing", "Missing")], default="good")
    reason = models.TextField(blank=True)
    timestamp = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = "gs_asset_control"
        ordering = ["return_document", "id"]
        constraints = [
            models.UniqueConstraint(fields=["return_document", "asset"], name="unique_asset_per_employee_return"),
        ]
