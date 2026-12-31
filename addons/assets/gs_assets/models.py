"""GS Assets register model.

Accounting and maintenance remain owned by their own modules.
"""

from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.models import Company, Contact, Employee, Product, TimeStampedModel


class AssetCategory(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="asset_categories")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=160)
    parent = models.ForeignKey("self", on_delete=models.SET_NULL, blank=True, null=True, related_name="children")
    prefix = models.CharField(max_length=12, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        app_label = "gsshop_operations"
        db_table = "gsshop_operations_asset_category"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_asset_category_code_per_company"),
        ]

    def clean(self):
        super().clean()
        if self.parent_id == self.pk:
            raise ValidationError({"parent": "An asset category cannot be its own parent."})
        if self.parent_id and self.parent.company_id != self.company_id:
            raise ValidationError({"parent": "Parent category must belong to the same company."})

    @property
    def complete_name(self):
        names = [self.name]
        parent = self.parent
        while parent:
            names.append(parent.name)
            parent = parent.parent
        return " / ".join(reversed(names))

    def __str__(self):
        return f"{self.code} - {self.complete_name}"


class FacilityArea(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="asset_facility_areas")
    branch = models.ForeignKey(
        "organization.Branch", on_delete=models.PROTECT, blank=True, null=True, related_name="asset_facility_areas"
    )
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=160)
    parent = models.ForeignKey("self", on_delete=models.SET_NULL, blank=True, null=True, related_name="children")
    active = models.BooleanField(default=True)

    class Meta:
        app_label = "gsshop_operations"
        db_table = "gsshop_operations_facility_area"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_asset_facility_area_code_per_company"),
        ]

    def clean(self):
        super().clean()
        if self.branch_id and self.branch.company_id != self.company_id:
            raise ValidationError({"branch": "Facility area branch must belong to the same company."})
        if self.parent_id == self.pk:
            raise ValidationError({"parent": "A facility area cannot be its own parent."})
        if self.parent_id and self.parent.company_id != self.company_id:
            raise ValidationError({"parent": "Parent facility area must belong to the same company."})

    @property
    def complete_name(self):
        names = [self.name]
        parent = self.parent
        while parent:
            names.append(parent.name)
            parent = parent.parent
        return " / ".join(reversed(names))

    def __str__(self):
        return f"{self.code} - {self.complete_name}"

class Asset(TimeStampedModel):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        IN_USE = "in_use", "In Use"
        MAINTENANCE = "maintenance", "Maintenance"
        RETIRED = "retired", "Retired"

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        OPERATIONAL = "operational", "Operational"
        BREAKDOWN = "breakdown", "Breakdown"
        MAINTENANCE = "maintenance", "Under Maintenance"
        DISPOSAL = "disposal", "Disposal"
        SOLD = "sold", "Sold"
        CANCELLED = "cancelled", "Cancelled"

    STATE_TRANSITIONS = {
        State.DRAFT: {State.OPERATIONAL, State.CANCELLED},
        State.OPERATIONAL: {State.BREAKDOWN, State.MAINTENANCE, State.DISPOSAL},
        State.BREAKDOWN: {State.MAINTENANCE, State.OPERATIONAL, State.DISPOSAL},
        State.MAINTENANCE: {State.OPERATIONAL, State.BREAKDOWN, State.DISPOSAL},
        State.DISPOSAL: {State.SOLD, State.OPERATIONAL},
        State.CANCELLED: {State.DRAFT},
        State.SOLD: set(),
    }

    STATE_TO_LEGACY_STATUS = {
        State.DRAFT: Status.AVAILABLE,
        State.OPERATIONAL: Status.IN_USE,
        State.BREAKDOWN: Status.MAINTENANCE,
        State.MAINTENANCE: Status.MAINTENANCE,
        State.DISPOSAL: Status.RETIRED,
        State.SOLD: Status.RETIRED,
        State.CANCELLED: Status.RETIRED,
    }

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="assets")
    branch = models.ForeignKey(
        "organization.Branch", on_delete=models.PROTECT, blank=True, null=True, related_name="assets"
    )
    code = models.CharField(max_length=40, blank=True)
    name = models.CharField(max_length=160)
    active = models.BooleanField(default=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT, db_index=True)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, blank=True, null=True, related_name="assets")
    asset_category = models.ForeignKey(
        AssetCategory, on_delete=models.PROTECT, blank=True, null=True, related_name="assets"
    )
    purchase_date = models.DateField(blank=True, null=True)
    acquisition_value = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    owner = models.ForeignKey(Contact, on_delete=models.SET_NULL, blank=True, null=True, related_name="owned_assets")
    assigned_employee = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="assigned_assets"
    )
    pic = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="pic_assets")
    held_by = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="held_assets")
    facility_area = models.ForeignKey(
        FacilityArea, on_delete=models.PROTECT, blank=True, null=True, related_name="assets"
    )
    location = models.CharField(max_length=160, blank=True)
    model = models.CharField(max_length=160, blank=True)
    serial_number = models.CharField(max_length=128, blank=True)
    rfid = models.CharField(max_length=128, blank=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="assets/images/", blank=True, null=True)
    disposed_date = models.DateField(blank=True, null=True)
    sold_date = models.DateField(blank=True, null=True)
    qr_token = models.CharField(max_length=36, blank=True, editable=False)
    qr_code = models.FileField(upload_to="assets/qrcodes/", blank=True)
    barcode_image = models.FileField(upload_to="assets/barcodes/", blank=True)
    parent_asset = models.ForeignKey(
        "self", on_delete=models.PROTECT, blank=True, null=True, related_name="parts"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.AVAILABLE)

    class Meta:
        app_label = "gsshop_operations"
        db_table = "gsshop_operations_asset"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_asset_code_per_company"),
            models.UniqueConstraint(
                fields=["company", "serial_number"],
                condition=~models.Q(serial_number=""),
                name="unique_asset_serial_per_company",
            ),
            models.UniqueConstraint(
                fields=["company", "rfid"],
                condition=~models.Q(rfid=""),
                name="unique_asset_rfid_per_company",
            ),
        ]
        indexes = [
            models.Index(fields=["company", "state"], name="asset_company_state_idx"),
            models.Index(fields=["company", "facility_area"], name="asset_company_area_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        for field_name, label in (
            ("branch", "Branch"),
            ("product", "Product"),
            ("asset_category", "Asset category"),
            ("facility_area", "Facility area"),
            ("owner", "Owner"),
            ("assigned_employee", "Assigned employee"),
            ("pic", "PIC"),
            ("held_by", "Held by"),
        ):
            related_id = getattr(self, f"{field_name}_id", None)
            if not related_id or not self.company_id:
                continue
            if getattr(self, field_name).company_id != self.company_id:
                errors[field_name] = f"{label} must belong to the asset company."
        if self.parent_asset_id:
            if self.parent_asset_id == self.pk:
                errors["parent_asset"] = "An asset cannot be its own parent."
            elif self.parent_asset.company_id != self.company_id:
                errors["parent_asset"] = "Parent asset must belong to the same company."
        if self.acquisition_value < 0:
            errors["acquisition_value"] = "Acquisition value cannot be negative."
        if self.serial_number and not any(character.isalnum() for character in self.serial_number):
            errors["serial_number"] = "Serial number must contain a letter or number."
        if self.rfid and any(character not in "0123456789abcdefABCDEF:-" for character in self.rfid):
            errors["rfid"] = "RFID must contain hexadecimal characters only."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.code:
            company_code = self.company.code if self.company_id else "ASSET"
            self.code = f"AST-{company_code}-{uuid4().hex[:8].upper()}"[:40]
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"code"}
        previous = None
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "assigned_employee_id", "pic_id", "held_by_id", "facility_area_id", "parent_asset_id"
            ).first()
        result = super().save(*args, **kwargs)
        if previous and any(
            previous[field] != getattr(self, field)
            for field in ("assigned_employee_id", "pic_id", "held_by_id", "facility_area_id", "parent_asset_id")
        ):
            AssetCustodyHistory.objects.create(
                asset=self,
                previous_assigned_employee_id=previous["assigned_employee_id"],
                assigned_employee=self.assigned_employee,
                previous_pic_id=previous["pic_id"],
                new_pic=self.pic,
                previous_held_by_id=previous["held_by_id"],
                new_held_by=self.held_by,
                previous_facility_area_id=previous["facility_area_id"],
                new_facility_area=self.facility_area,
                previous_parent_asset_id=previous["parent_asset_id"],
                new_parent_asset=self.parent_asset,
                effective_date=timezone.localdate(),
                source="asset_record",
            )
        return result

    def transition_state(self, target_state, *, actor=None, source="asset_workflow", note=""):
        if target_state == self.state:
            return self
        if target_state not in self.STATE_TRANSITIONS.get(self.state, set()):
            raise ValidationError(
                f"Asset cannot move from {self.get_state_display()} to {self.State(target_state).label}."
            )
        previous_state = self.state
        self.state = target_state
        self.status = self.STATE_TO_LEGACY_STATUS[target_state]
        if target_state == self.State.DISPOSAL:
            self.disposed_date = timezone.localdate()
        elif target_state == self.State.SOLD:
            self.sold_date = timezone.localdate()
        self.save(update_fields=["state", "status", "disposed_date", "sold_date", "updated_at"])
        AssetStateLog.objects.create(
            asset=self,
            state_from=previous_state,
            state_to=target_state,
            source=source,
            note=note,
            changed_by=actor,
        )
        return self

    @property
    def has_parent(self):
        return bool(self.parent_asset_id)

    @property
    def is_parent_asset(self):
        return self.parts.exists()

    def __str__(self):
        return f"{self.code} - {self.name}"


class AssetStateLog(TimeStampedModel):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="state_logs")
    state_from = models.CharField(max_length=16, blank=True)
    state_to = models.CharField(max_length=16)
    source = models.CharField(max_length=80, default="asset_workflow")
    note = models.TextField(blank=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="asset_state_changes",
    )

    class Meta:
        app_label = "gsshop_operations"
        db_table = "gsshop_operations_asset_state_log"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.asset.code}: {self.state_from or '-'} → {self.state_to}"


class AssetCustodyHistory(TimeStampedModel):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="custody_history")
    previous_assigned_employee = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="previous_asset_assignments"
    )
    assigned_employee = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="asset_assignment_history"
    )
    previous_pic = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="previous_asset_pics"
    )
    new_pic = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="asset_pic_history"
    )
    previous_held_by = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="previous_held_assets"
    )
    new_held_by = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="asset_held_history"
    )
    previous_facility_area = models.ForeignKey(
        FacilityArea, on_delete=models.SET_NULL, blank=True, null=True, related_name="previous_asset_locations"
    )
    new_facility_area = models.ForeignKey(
        FacilityArea, on_delete=models.SET_NULL, blank=True, null=True, related_name="asset_location_history"
    )
    previous_parent_asset = models.ForeignKey(
        Asset, on_delete=models.SET_NULL, blank=True, null=True, related_name="previous_asset_parent_history"
    )
    new_parent_asset = models.ForeignKey(
        Asset, on_delete=models.SET_NULL, blank=True, null=True, related_name="asset_parent_history"
    )
    effective_date = models.DateField(default=timezone.localdate)
    source = models.CharField(max_length=80, default="asset_record")
    reason = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        db_table = "gsshop_operations_asset_custody_history"
        ordering = ["-effective_date", "-id"]


class AssetImage(TimeStampedModel):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="images")
    name = models.CharField(max_length=160, blank=True)
    image = models.ImageField(upload_to="assets/gallery/")
    description = models.TextField(blank=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        app_label = "gsshop_operations"
        db_table = "gsshop_operations_asset_image"
        ordering = ["-is_default", "id"]


class AssetDocument(TimeStampedModel):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="documents")
    name = models.CharField(max_length=160)
    file = models.FileField(upload_to="assets/documents/")
    expiry_date = models.DateField(blank=True, null=True)
    alert_days = models.PositiveIntegerField(default=30)
    active = models.BooleanField(default=True)

    class Meta:
        app_label = "gsshop_operations"
        db_table = "gsshop_operations_asset_document"
        ordering = ["expiry_date", "name"]

    def __str__(self):
        return f"{self.asset.code} - {self.name}"
