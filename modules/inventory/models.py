from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
import secrets
from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from core.models import Company, Contact, Product, StockMove, TimeStampedModel, Warehouse
from modules.organization.models import Branch


ZERO = Decimal("0")
MAX_LOCATION_DEPTH = 32
MAX_POD_FILE_SIZE = 10 * 1024 * 1024
POD_DOCUMENT_EXTENSIONS = ["pdf", "doc", "docx", "xls", "xlsx", "csv", "png", "jpg", "jpeg"]
POD_IMAGE_EXTENSIONS = ["png", "jpg", "jpeg"]
_PICKING_SCAN_UNDO_WRITE = ContextVar("picking_scan_undo_write", default=False)


@contextmanager
def picking_scan_undo_write_grant():
    token = _PICKING_SCAN_UNDO_WRITE.set(True)
    try:
        yield
    finally:
        _PICKING_SCAN_UNDO_WRITE.reset(token)


def validate_pod_file_size(value):
    if value and value.size > MAX_POD_FILE_SIZE:
        raise ValidationError("POD evidence files cannot exceed 10 MB.")


class InventoryScannerProfile(TimeStampedModel):
    """Per-warehouse barcode execution policy for mobile Picking scans."""

    class InputMode(models.TextChoices):
        HARDWARE = "hardware", "Hardware Scanner"
        CAMERA = "camera", "Camera Scanner"
        BOTH = "both", "Hardware + Camera"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="inventory_scanner_profiles")
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="inventory_scanner_profiles",
    )
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    input_mode = models.CharField(max_length=12, choices=InputMode.choices, default=InputMode.BOTH)
    default_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=1)
    auto_submit = models.BooleanField(default=False)
    allow_lot_scan = models.BooleanField(default=True)
    allow_manual_product = models.BooleanField(default=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["warehouse_id", "name"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_inventory_scanner_profile_code"),
        ]

    def clean(self):
        super().clean()
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            raise ValidationError({"warehouse": "Scanner warehouse must belong to the selected company."})
        if self.default_quantity <= 0:
            raise ValidationError({"default_quantity": "Default scan quantity must be greater than zero."})

    def __str__(self):
        scope = self.warehouse.code if self.warehouse_id else "All Warehouses"
        return f"{self.code} - {self.name} ({scope})"


class InventoryScannerDevice(TimeStampedModel):
    """Bearer-authenticated mobile scanner identity.

    HMX mobile clients authenticate the operator/device boundary separately from
    the browser session.  The raw token is returned only by ``issue_token`` and
    is never persisted; Inventory APIs can therefore accept a device token
    without weakening the normal session/CSRF web boundary.
    """

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_scanner_devices",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_scanner_devices",
        blank=True,
        null=True,
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_scanner_devices",
        blank=True,
        null=True,
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="inventory_scanner_devices",
    )
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=120)
    device_uuid = models.CharField(max_length=64, unique=True, editable=False)
    token_prefix = models.CharField(max_length=16, editable=False, db_index=True)
    token_digest = models.CharField(max_length=256, editable=False)
    active = models.BooleanField(default=True, db_index=True)
    last_seen_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["company_id", "code", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                name="unique_inventory_scanner_device_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "warehouse", "active"],
                name="inv_scanner_device_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                errors["warehouse"] = "Scanner warehouse must belong to the selected company."
            if self.warehouse.branch_id != self.branch_id:
                errors["branch"] = "Scanner branch must match its warehouse branch."
        if not (self.code or "").strip():
            errors["code"] = "Scanner device code is required."
        if not (self.name or "").strip():
            errors["name"] = "Scanner device name is required."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.device_uuid:
            self.device_uuid = uuid4().hex
        self.code = (self.code or "").strip()
        self.name = (self.name or "").strip()
        self.full_clean()
        return super().save(*args, **kwargs)

    def issue_token(self):
        """Rotate the device credential and return the raw token once."""
        raw_token = f"gsshop_{secrets.token_urlsafe(36)}"
        self.token_prefix = raw_token[:12]
        self.token_digest = make_password(raw_token)
        self.save(update_fields=["token_prefix", "token_digest", "updated_at"])
        return raw_token

    @classmethod
    def authenticate_token(cls, raw_token):
        raw_token = (raw_token or "").strip()
        if not raw_token:
            return None
        candidates = cls.objects.select_related("company", "branch", "warehouse", "operator").filter(
            active=True,
            token_prefix=raw_token[:12],
        )
        for device in candidates:
            if not device.operator.is_active:
                continue
            if check_password(raw_token, device.token_digest):
                device.last_seen_at = timezone.now()
                type(device).objects.filter(pk=device.pk).update(
                    last_seen_at=device.last_seen_at,
                    updated_at=device.updated_at,
                )
                return device
        return None

    def __str__(self):
        return f"{self.code} - {self.name}"


class InventoryLocation(TimeStampedModel):
    """Warehouse location/bin adapted from HMX ``core_inventory.stocklocation``."""

    class Usage(models.TextChoices):
        INTERNAL = "internal", "Internal"
        VIEW = "view", "View"
        VIRTUAL = "virtual", "Virtual"

    class RemovalStrategy(models.TextChoices):
        FIFO = "fifo", "FIFO"
        FEFO = "fefo", "FEFO"

    class CapacityStatus(models.TextChoices):
        NOT_CONFIGURED = "not_configured", "Not Configured"
        EMPTY = "empty", "Empty"
        AVAILABLE = "available", "Available"
        FULL = "full", "Full"
        OVER_CAPACITY = "over_capacity", "Over Capacity"
        INCOMPLETE = "incomplete", "Incomplete"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_locations",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_locations",
        blank=True,
        null=True,
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_locations",
        blank=True,
        null=True,
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="children",
        blank=True,
        null=True,
    )
    name = models.CharField(max_length=100)
    complete_name = models.CharField(max_length=255, editable=False)
    ancestor_ids = models.JSONField(default=list, blank=True, editable=False)
    usage = models.CharField(max_length=16, choices=Usage.choices, default=Usage.INTERNAL)
    barcode = models.CharField(max_length=100, unique=True, blank=True, null=True)
    capacity_length = models.DecimalField(
        max_digits=16,
        decimal_places=4,
        blank=True,
        null=True,
    )
    capacity_width = models.DecimalField(
        max_digits=16,
        decimal_places=4,
        blank=True,
        null=True,
    )
    capacity_height = models.DecimalField(
        max_digits=16,
        decimal_places=4,
        blank=True,
        null=True,
    )
    dimension_unit = models.CharField(max_length=12, default="m")
    capacity_volume = models.DecimalField(
        max_digits=24,
        decimal_places=12,
        default=0,
        editable=False,
    )
    occupied_volume = models.DecimalField(
        max_digits=24,
        decimal_places=12,
        default=0,
        editable=False,
    )
    available_volume = models.DecimalField(
        max_digits=24,
        decimal_places=12,
        default=0,
        editable=False,
    )
    fulfilment_percent = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0,
        editable=False,
    )
    capacity_status = models.CharField(
        max_length=20,
        choices=CapacityStatus.choices,
        default=CapacityStatus.NOT_CONFIGURED,
        editable=False,
    )
    removal_strategy = models.CharField(
        max_length=8,
        choices=RemovalStrategy.choices,
        default=RemovalStrategy.FIFO,
    )
    is_expired_location = models.BooleanField(default=False)
    is_packing_zone = models.BooleanField(default=False)
    is_delivery_zone = models.BooleanField(default=False)
    sequence = models.PositiveIntegerField(default=0, db_index=True)
    active = models.BooleanField(default=True)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["warehouse__name", "sequence", "complete_name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["warehouse", "parent", "name"],
                name="unique_inventory_location_in_parent",
                nulls_distinct=False,
            ),
            models.CheckConstraint(
                condition=models.Q(capacity_length__gte=0)
                | models.Q(capacity_length__isnull=True),
                name="inventory_location_length_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(capacity_width__gte=0)
                | models.Q(capacity_width__isnull=True),
                name="inventory_location_width_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(capacity_height__gte=0)
                | models.Q(capacity_height__isnull=True),
                name="inventory_location_height_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "branch", "warehouse", "sequence"],
                name="inventory_loc_scope_idx",
            ),
        ]

    def _capacity_values(self):
        return (self.capacity_length, self.capacity_width, self.capacity_height)

    def _refresh_capacity_fields(self):
        dimensions = self._capacity_values()
        configured = [value is not None for value in dimensions]
        if any(configured) and not all(configured):
            self.capacity_volume = ZERO
            self.available_volume = ZERO
            self.fulfilment_percent = ZERO
            self.capacity_status = self.CapacityStatus.INCOMPLETE
            return
        if not all(configured) or any(value <= 0 for value in dimensions):
            self.capacity_volume = ZERO
            self.available_volume = ZERO
            self.fulfilment_percent = ZERO
            self.capacity_status = self.CapacityStatus.NOT_CONFIGURED
            return
        self.capacity_volume = dimensions[0] * dimensions[1] * dimensions[2]
        self.available_volume = max(self.capacity_volume - self.occupied_volume, ZERO)
        self.fulfilment_percent = (
            self.occupied_volume * Decimal("100") / self.capacity_volume
        ).quantize(Decimal("0.01"))
        if self.occupied_volume <= 0:
            self.capacity_status = self.CapacityStatus.EMPTY
        elif self.occupied_volume > self.capacity_volume:
            self.capacity_status = self.CapacityStatus.OVER_CAPACITY
        elif self.occupied_volume == self.capacity_volume:
            self.capacity_status = self.CapacityStatus.FULL
        else:
            self.capacity_status = self.CapacityStatus.AVAILABLE

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id:
            if self.company_id != self.warehouse.company_id:
                errors["company"] = "Location company must match the selected warehouse company."
            if self.branch_id != self.warehouse.branch_id:
                errors["branch"] = "Location branch must match the selected warehouse branch."
        elif self.usage != self.Usage.VIRTUAL:
            errors["warehouse"] = "A non-virtual location must belong to a warehouse."
        elif self.branch_id:
            errors["branch"] = "A warehouse-less virtual location cannot belong to a branch."
        if self.parent_id:
            if (
                self.parent.warehouse_id != self.warehouse_id
                or self.parent.company_id != self.company_id
                or self.parent.branch_id != self.branch_id
            ):
                errors["parent"] = "Parent location must use the same company, branch, and warehouse."
            if self.pk and (
                self.parent_id == self.pk or self.pk in (self.parent.ancestor_ids or [])
            ):
                errors["parent"] = "Cannot create a recursive location hierarchy."
            if len(self.parent.ancestor_ids or []) + 1 > MAX_LOCATION_DEPTH:
                errors["parent"] = f"Location hierarchy supports at most {MAX_LOCATION_DEPTH} levels."
        if self.is_packing_zone and self.is_delivery_zone:
            errors["is_delivery_zone"] = "A location cannot be both a Packing Zone and Delivery Zone."
        for field_name in ("capacity_length", "capacity_width", "capacity_height"):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                errors[field_name] = "Location dimensions cannot be negative."
        if self.pk and self.usage != self.Usage.VIEW and self.children.exists():
            errors["usage"] = "A location with children must remain a View location."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        self.ancestor_ids = (
            [*(self.parent.ancestor_ids or []), self.parent_id]
            if self.parent_id
            else []
        )
        self.complete_name = (
            f"{self.parent.complete_name} / {self.name}" if self.parent_id else self.name
        )
        self._refresh_capacity_fields()
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.complete_name or self.name


class InventoryLotSerial(TimeStampedModel):
    """Lot/serial identity with expiry and dimensional snapshot."""

    class TrackingType(models.TextChoices):
        LOT = "lot", "Lot"
        SERIAL = "serial", "Serial Number"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        OUT = "out", "Out"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_lots",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_lots",
    )
    name = models.CharField(max_length=255, db_index=True)
    barcode = models.CharField(max_length=255, unique=True, blank=True, null=True)
    tracking_type = models.CharField(
        max_length=16,
        choices=TrackingType.choices,
        default=TrackingType.LOT,
        db_index=True,
    )
    expiration_date = models.DateField(blank=True, null=True, db_index=True)
    alert_date = models.DateField(blank=True, null=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    quantity = models.DecimalField(
        max_digits=18,
        decimal_places=3,
        default=0,
        editable=False,
    )
    length = models.DecimalField(max_digits=16, decimal_places=4, blank=True, null=True)
    width = models.DecimalField(max_digits=16, decimal_places=4, blank=True, null=True)
    height = models.DecimalField(max_digits=16, decimal_places=4, blank=True, null=True)
    dimension_unit = models.CharField(max_length=12, default="m")
    unit_volume = models.DecimalField(
        max_digits=24,
        decimal_places=12,
        blank=True,
        null=True,
        editable=False,
    )

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "product", "name"],
                name="unique_inventory_lot_product_company",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "product", "status"],
                name="inventory_lot_scope_idx",
            ),
        ]

    @property
    def is_expired(self):
        return bool(self.expiration_date and self.expiration_date < timezone.localdate())

    @property
    def is_near_expiry(self):
        if not self.expiration_date or self.status != self.Status.ACTIVE:
            return False
        today = timezone.localdate()
        return today <= self.expiration_date <= today + timedelta(days=30)

    def clean(self):
        super().clean()
        errors = {}
        if self.product_id and self.company_id != self.product.company_id:
            errors["product"] = "Lot/serial product must belong to the selected company."
        if self.alert_date and self.expiration_date and self.alert_date > self.expiration_date:
            errors["alert_date"] = "Alert Date cannot be later than Expiration Date."
        dimensions = (self.length, self.width, self.height)
        if any(value is not None for value in dimensions):
            if not all(value is not None and value > 0 for value in dimensions):
                errors["length"] = "Length, width, and height must all be positive when dimensions are used."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        dimensions = (self.length, self.width, self.height)
        self.unit_volume = (
            dimensions[0] * dimensions[1] * dimensions[2]
            if all(value is not None and value > 0 for value in dimensions)
            else None
        )
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} · {self.product}"


class InventoryStockBalance(TimeStampedModel):
    """Real-time stock position per product, location, lot, and ownership pool."""

    class OwnershipType(models.TextChoices):
        COMPANY = "company", "Company Owned"
        VENDOR = "vendor", "Vendor Owned"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_stock_balances",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_stock_balances",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_stock_balances",
        blank=True,
        null=True,
    )
    location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="stock_balances",
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="stock_balances",
        blank=True,
        null=True,
    )
    ownership_type = models.CharField(
        max_length=16,
        choices=OwnershipType.choices,
        default=OwnershipType.COMPANY,
        db_index=True,
    )
    owner_vendor = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="owned_inventory_balances",
        blank=True,
        null=True,
    )
    qty_on_hand = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    qty_reserved = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    qty_available = models.DecimalField(
        max_digits=18,
        decimal_places=3,
        default=0,
        editable=False,
    )
    unit_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    incoming_date = models.DateField(blank=True, null=True, db_index=True)
    last_move = models.ForeignKey(
        StockMove,
        on_delete=models.SET_NULL,
        related_name="latest_inventory_balances",
        blank=True,
        null=True,
    )

    class Meta:
        ordering = ["product__name", "warehouse__name", "location__complete_name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "product",
                    "location",
                    "lot",
                    "ownership_type",
                    "owner_vendor",
                ],
                name="unique_inventory_stock_position",
                nulls_distinct=False,
            ),
            models.CheckConstraint(
                condition=models.Q(qty_reserved__gte=0),
                name="inventory_reserved_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "warehouse", "location"],
                name="inventory_balance_scope_idx",
            ),
            models.Index(
                fields=["company", "product", "warehouse"],
                name="inventory_balance_product_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Stock-balance product must belong to the selected company."
        if self.location_id:
            if self.location.company_id != self.company_id:
                errors["location"] = "Stock-balance location must belong to the selected company."
            if self.location.warehouse_id != self.warehouse_id:
                errors["warehouse"] = "Stock-balance warehouse must match its location warehouse."
            if self.location.usage != InventoryLocation.Usage.INTERNAL:
                errors["location"] = "Stock can only be held in an Internal location."
        if self.lot_id:
            if self.lot.company_id != self.company_id or self.lot.product_id != self.product_id:
                errors["lot"] = "Lot/serial must belong to the same company and product."
            if self.lot.tracking_type == InventoryLotSerial.TrackingType.SERIAL and self.qty_on_hand > 1:
                errors["qty_on_hand"] = "A serial-number stock position cannot exceed one unit."
        if self.qty_reserved < 0:
            errors["qty_reserved"] = "Reserved quantity cannot be negative."
        if self.qty_reserved > self.qty_on_hand:
            errors["qty_reserved"] = "Reserved quantity cannot exceed on-hand quantity."
        if self.ownership_type == self.OwnershipType.VENDOR and not self.owner_vendor_id:
            errors["owner_vendor"] = "Vendor-owned stock requires an owner vendor."
        if self.ownership_type == self.OwnershipType.COMPANY and self.owner_vendor_id:
            errors["owner_vendor"] = "Company-owned stock cannot have an owner vendor."
        if self.owner_vendor_id and self.owner_vendor.company_id != self.company_id:
            errors["owner_vendor"] = "Owner vendor must belong to the selected company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.qty_available = self.qty_on_hand - self.qty_reserved
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.product} · {self.location} · {self.qty_available} available"


class InventoryBalanceEvent(models.Model):
    """Idempotency marker proving one immutable core StockMove reached balances."""

    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_balance_event",
    )
    balance = models.ForeignKey(
        InventoryStockBalance,
        on_delete=models.PROTECT,
        related_name="movement_events",
    )
    direction = models.CharField(max_length=3, choices=StockMove.Direction.choices)
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    processed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["stock_move_id"]
        indexes = [models.Index(fields=["processed_at", "stock_move"], name="inventory_event_time_idx")]

    def __str__(self):
        return f"Stock Move {self.stock_move_id} → Balance {self.balance_id}"


class InventoryMovementDetail(TimeStampedModel):
    """Inventory-owned location/lot provenance for an immutable StockMove."""

    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_movement_detail",
    )
    location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="inventory_movement_details",
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="inventory_movement_details",
        blank=True,
        null=True,
    )
    ownership_type = models.CharField(
        max_length=16,
        choices=InventoryStockBalance.OwnershipType.choices,
        default=InventoryStockBalance.OwnershipType.COMPANY,
    )
    owner_vendor = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="inventory_movement_details",
        blank=True,
        null=True,
    )

    class Meta:
        ordering = ["stock_move_id"]
        indexes = [
            models.Index(
                fields=["location", "lot"],
                name="inv_move_detail_position_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.stock_move_id and self.location_id:
            if self.location.warehouse_id != self.stock_move.warehouse_id:
                errors["location"] = "Movement location must belong to the Stock Move warehouse."
            if self.location.company_id != self.stock_move.company_id:
                errors["location"] = "Movement location must belong to the Stock Move company."
        if self.lot_id and self.stock_move_id:
            if self.lot.product_id != self.stock_move.product_id:
                errors["lot"] = "Movement lot must belong to the Stock Move product."
            if self.lot.company_id != self.stock_move.company_id:
                errors["lot"] = "Movement lot must belong to the Stock Move company."
        if self.ownership_type == InventoryStockBalance.OwnershipType.VENDOR and not self.owner_vendor_id:
            errors["owner_vendor"] = "Vendor-owned movement requires an owner vendor."
        if self.ownership_type == InventoryStockBalance.OwnershipType.COMPANY and self.owner_vendor_id:
            errors["owner_vendor"] = "Company-owned movement cannot have an owner vendor."
        if self.owner_vendor_id and self.stock_move_id and self.owner_vendor.company_id != self.stock_move.company_id:
            errors["owner_vendor"] = "Movement owner vendor must belong to the Stock Move company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.stock_move} · {self.location} · {self.lot or 'No lot'}"


class InventoryReorderRule(TimeStampedModel):
    """Minimum/maximum stock policy for one product and destination warehouse."""

    class Route(models.TextChoices):
        BUY = "buy", "Buy"
        INTERNAL = "internal", "Internal Transfer"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_reorder_rules",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_reorder_rules",
        blank=True,
        null=True,
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_reorder_rules",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_reorder_rules",
    )
    route = models.CharField(max_length=16, choices=Route.choices, default=Route.BUY)
    source_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_source_reorder_rules",
        blank=True,
        null=True,
    )
    vendor = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="inventory_reorder_rules",
        blank=True,
        null=True,
    )
    minimum_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    maximum_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    reorder_quantity = models.DecimalField(
        max_digits=18,
        decimal_places=3,
        default=0,
        help_text="Fixed quantity to replenish; leave zero to replenish up to Maximum Quantity.",
    )
    lead_time_days = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True, db_index=True)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["warehouse__name", "product__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["product", "warehouse"],
                name="unique_inventory_reorder_product_warehouse",
            ),
            models.CheckConstraint(
                condition=models.Q(minimum_quantity__gte=0),
                name="inventory_reorder_min_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(maximum_quantity__gte=0),
                name="inventory_reorder_max_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(reorder_quantity__gte=0),
                name="inventory_reorder_qty_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "branch", "warehouse", "active"],
                name="inventory_reorder_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                errors["warehouse"] = "Reorder-rule warehouse must belong to the selected company."
            if self.warehouse.branch_id != self.branch_id:
                errors["branch"] = "Reorder-rule branch must match the destination warehouse."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Reorder-rule product must belong to the selected company."
        if self.maximum_quantity < self.minimum_quantity:
            errors["maximum_quantity"] = "Maximum Quantity cannot be lower than Minimum Quantity."
        if self.route == self.Route.INTERNAL:
            if not self.source_warehouse_id:
                errors["source_warehouse"] = "Internal Transfer requires a source warehouse."
            elif self.source_warehouse_id == self.warehouse_id:
                errors["source_warehouse"] = "Source warehouse must differ from destination warehouse."
            elif self.source_warehouse.company_id != self.company_id:
                errors["source_warehouse"] = "Source warehouse must belong to the selected company."
        elif self.source_warehouse_id:
            errors["source_warehouse"] = "A source warehouse is only used by the Internal Transfer route."
        if self.vendor_id:
            if self.vendor.company_id != self.company_id:
                errors["vendor"] = "Vendor must belong to the selected company."
            elif self.vendor.contact_type not in {
                Contact.ContactType.VENDOR,
                Contact.ContactType.BOTH,
            }:
                errors["vendor"] = "The selected contact must be a vendor."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.product} · {self.warehouse}"


class InventoryReplenishmentSnapshot(TimeStampedModel):
    """Latest bounded evaluation of a reorder rule, kept read-only for operators."""

    class Status(models.TextChoices):
        DUE = "due", "Replenishment Due"
        HEALTHY = "healthy", "Stock Healthy"
        INACTIVE = "inactive", "Rule Inactive"

    rule = models.OneToOneField(
        InventoryReorderRule,
        on_delete=models.CASCADE,
        related_name="replenishment_snapshot",
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_replenishment_snapshots",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_replenishment_snapshots",
        blank=True,
        null=True,
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_replenishment_snapshots",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_replenishment_snapshots",
    )
    route = models.CharField(max_length=16, choices=InventoryReorderRule.Route.choices)
    source_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_source_replenishment_snapshots",
        blank=True,
        null=True,
    )
    vendor = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="inventory_replenishment_snapshots",
        blank=True,
        null=True,
    )
    purchase_request = models.ForeignKey(
        "gsshop_purchase.PurchaseRequest",
        on_delete=models.SET_NULL,
        related_name="inventory_replenishment_snapshots",
        blank=True,
        null=True,
        editable=False,
    )
    inventory_transfer = models.ForeignKey(
        "gsshop_inventory.InventoryTransfer",
        on_delete=models.SET_NULL,
        related_name="replenishment_source_snapshots",
        blank=True,
        null=True,
        editable=False,
    )
    quantity_available = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    minimum_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    maximum_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    suggested_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    need_by_date = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices, db_index=True)
    evaluated_at = models.DateTimeField(default=timezone.now, db_index=True)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["status", "need_by_date", "warehouse__name", "product__name", "pk"]
        indexes = [
            models.Index(
                fields=["company", "branch", "status", "need_by_date"],
                name="inventory_replenish_scope_idx",
            ),
        ]

    def __str__(self):
        return f"{self.product} · {self.warehouse} · {self.get_status_display()}"


class InventoryTransfer(TimeStampedModel):
    class ApprovalStatus(models.TextChoices):
        APPROVED = "approved", "Approved"
        PENDING = "pending", "Pending Approval"
        REJECTED = "rejected", "Rejected"

    """Inventory-owned warehouse transfer document.

    The immutable StockMove ledger remains the shared stock truth; this
    document owns the operational transfer lifecycle instead of depending on
    the Purchase adapter used by legacy receipts.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        READY = "ready", "Ready"
        IN_TRANSIT = "in_transit", "In Transit"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_transfers",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_transfers",
        blank=True,
        null=True,
    )
    reference = models.CharField(max_length=80)
    source_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="outgoing_inventory_transfers",
    )
    destination_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="incoming_inventory_transfers",
    )
    transfer_date = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    approval_status = models.CharField(
        max_length=16,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.APPROVED,
        db_index=True,
    )
    notes = models.TextField(blank=True)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["-transfer_date", "-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "reference"],
                name="unique_inventory_transfer_reference",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "branch", "status", "transfer_date"],
                name="inv_transfer_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.source_warehouse_id:
            if self.source_warehouse.company_id != self.company_id:
                errors["source_warehouse"] = "Source warehouse must belong to the transfer company."
            if self.branch_id != self.source_warehouse.branch_id:
                errors["branch"] = "Transfer branch must match the source warehouse branch."
        if self.destination_warehouse_id:
            if self.destination_warehouse.company_id != self.company_id:
                errors["destination_warehouse"] = "Destination warehouse must belong to the transfer company."
            if self.source_warehouse_id == self.destination_warehouse_id:
                errors["destination_warehouse"] = "Destination warehouse must differ from source warehouse."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.source_warehouse_id:
            self.company_id = self.source_warehouse.company_id
            self.branch_id = self.source_warehouse.branch_id
        if not self.reference:
            self.reference = f"IT-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only Draft Inventory Transfers can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference


class InventoryTransferLine(TimeStampedModel):
    transfer = models.ForeignKey(
        InventoryTransfer,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_transfer_lines",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    source_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="source_inventory_transfer_lines",
        blank=True,
        null=True,
    )
    destination_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="destination_inventory_transfer_lines",
        blank=True,
        null=True,
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="inventory_transfer_lines",
        blank=True,
        null=True,
    )
    ownership_type = models.CharField(
        max_length=16,
        choices=InventoryStockBalance.OwnershipType.choices,
        default=InventoryStockBalance.OwnershipType.COMPANY,
    )
    owner_vendor = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="inventory_transfer_lines",
        blank=True,
        null=True,
    )
    source_stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_transfer_source_line",
        blank=True,
        null=True,
        editable=False,
    )
    destination_stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_transfer_destination_line",
        blank=True,
        null=True,
        editable=False,
    )

    organization_branch_lookup = "transfer__branch"

    class Meta:
        ordering = ["transfer_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["transfer", "product"],
                name="unique_inventory_transfer_product",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="inventory_transfer_line_quantity_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.transfer_id and self.product_id:
            if self.product.company_id != self.transfer.company_id:
                raise ValidationError({"product": "Transfer product must belong to the transfer company."})
        for field_name in ("source_location", "destination_location"):
            location = getattr(self, field_name)
            if location and location.warehouse_id not in {
                self.transfer.source_warehouse_id,
                self.transfer.destination_warehouse_id,
            }:
                raise ValidationError({field_name: "Transfer location must belong to one of the transfer warehouses."})
        if self.lot_id and self.product_id and self.lot.product_id != self.product_id:
            raise ValidationError({"lot": "Transfer lot must belong to the transfer product."})
        if self.ownership_type == InventoryStockBalance.OwnershipType.VENDOR and not self.owner_vendor_id:
            raise ValidationError({"owner_vendor": "Vendor-owned transfer requires an owner vendor."})
        if self.ownership_type == InventoryStockBalance.OwnershipType.COMPANY and self.owner_vendor_id:
            raise ValidationError({"owner_vendor": "Company-owned transfer cannot have an owner vendor."})
        if self.owner_vendor_id and self.transfer_id and self.owner_vendor.company_id != self.transfer.company_id:
            raise ValidationError({"owner_vendor": "Transfer owner vendor must belong to the transfer company."})
        if self.source_stock_move_id or self.destination_stock_move_id:
            if self.transfer.status != InventoryTransfer.Status.DONE:
                raise ValidationError("Posted stock moves require a completed Inventory Transfer.")

    def __str__(self):
        return f"{self.transfer} - {self.product}"


class InventoryPutawayRule(TimeStampedModel):
    """Deterministic receipt put-away rule owned by Inventory."""

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_putaway_rules",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_putaway_rules",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_putaway_rules",
        blank=True,
        null=True,
    )
    destination_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="inventory_putaway_rules",
    )
    priority = models.PositiveIntegerField(default=100)
    active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["priority", "pk"]
        indexes = [
            models.Index(
                fields=["company", "warehouse", "active", "priority"],
                name="inv_putaway_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Put-away warehouse must belong to the selected company."
        if self.destination_location_id:
            if self.destination_location.warehouse_id != self.warehouse_id:
                errors["destination_location"] = "Put-away location must belong to the selected warehouse."
            if self.destination_location.company_id != self.company_id:
                errors["destination_location"] = "Put-away location must belong to the selected company."
            if self.destination_location.usage != InventoryLocation.Usage.INTERNAL:
                errors["destination_location"] = "Put-away destination must be an Internal location."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Put-away product must belong to the selected company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.warehouse} · {self.product or 'All products'} → {self.destination_location}"


class InventoryRouteRule(TimeStampedModel):
    """Small, explicit route contract for put-away and internal movement policy."""

    class RouteType(models.TextChoices):
        RECEIPT_PUTAWAY = "receipt_putaway", "Receipt Put-away"
        INTERNAL_PULL = "internal_pull", "Internal Pull"
        CROSS_DOCK = "cross_dock", "Cross Dock"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_route_rules",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_route_rules",
    )
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    route_type = models.CharField(max_length=24, choices=RouteType.choices)
    source_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="source_inventory_route_rules",
        blank=True,
        null=True,
    )
    destination_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="destination_inventory_route_rules",
        blank=True,
        null=True,
    )
    intermediate_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="intermediate_inventory_route_rules",
        blank=True,
        null=True,
    )
    sequence = models.PositiveIntegerField(default=100)
    active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["sequence", "code", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "warehouse", "code"],
                name="unique_inventory_route_rule_code",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Route warehouse must belong to the selected company."
        for field_name in ("source_location", "destination_location", "intermediate_location"):
            location = getattr(self, field_name)
            if location and (
                location.warehouse_id != self.warehouse_id
                or location.company_id != self.company_id
            ):
                errors[field_name] = "Route locations must belong to the selected warehouse and company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.code} · {self.name}"


class InventoryValuationSnapshot(TimeStampedModel):
    """Materialized stock value used by Inventory reports and accounting review."""

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_valuation_snapshots",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_valuation_snapshots",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_valuation_snapshots",
    )
    valuation_date = models.DateField(db_index=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    total_value = models.DecimalField(max_digits=24, decimal_places=6, default=0)

    class Meta:
        ordering = ["-valuation_date", "warehouse__name", "product__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "warehouse", "product", "valuation_date"],
                name="unique_inventory_valuation_snapshot",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "valuation_date", "warehouse"],
                name="inv_valuation_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Valuation warehouse must belong to the selected company."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Valuation product must belong to the selected company."
        if self.quantity < 0 or self.unit_cost < 0 or self.total_value < 0:
            errors["total_value"] = "Inventory valuation values cannot be negative."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.valuation_date} · {self.warehouse} · {self.product}"


class InventoryCostLayer(TimeStampedModel):
    """Immutable receipt cost layer with remaining quantity and adjustments."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        REVERSED = "reversed", "Reversed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="inventory_cost_layers")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="inventory_cost_layers")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="inventory_cost_layers")
    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_cost_layer",
        blank=True,
        null=True,
    )
    layer_date = models.DateField(default=timezone.localdate, db_index=True)
    source_type = models.CharField(max_length=40, default="stock_move")
    reference = models.CharField(max_length=100, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    remaining_quantity = models.DecimalField(max_digits=18, decimal_places=3)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    total_cost = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    adjusted_amount = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE, db_index=True)

    class Meta:
        ordering = ["layer_date", "pk"]
        indexes = [
            models.Index(fields=["company", "warehouse", "product", "status"], name="inv_cost_layer_scope_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Cost layer warehouse must belong to the selected company."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Cost layer product must belong to the selected company."
        if self.stock_move_id and (
            self.stock_move.company_id != self.company_id
            or self.stock_move.product_id != self.product_id
            or self.stock_move.warehouse_id != self.warehouse_id
        ):
            errors["stock_move"] = "Cost layer Stock Move must use the same company, product, and warehouse."
        if self.quantity <= ZERO or self.remaining_quantity < ZERO or self.remaining_quantity > self.quantity:
            errors["remaining_quantity"] = "Cost layer quantities are outside the valid range."
        if self.unit_cost < ZERO or self.total_cost < ZERO:
            errors["unit_cost"] = "Cost layer values cannot be negative."
        if errors:
            raise ValidationError(errors)


class InventoryCostLayerConsumption(TimeStampedModel):
    """Immutable FIFO consumption of an inbound cost layer by an outbound move.

    HMX keeps the stock-layer to journal relationship on the stock ledger. GS
    Shop keeps the same provenance explicitly so an outbound valuation can use
    the remaining receipt layers instead of falling back to the product master
    price for every movement.
    """

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_cost_layer_consumptions",
    )
    outbound_stock_move = models.ForeignKey(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_cost_consumptions",
    )
    cost_layer = models.ForeignKey(
        InventoryCostLayer,
        on_delete=models.PROTECT,
        related_name="consumptions",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    amount = models.DecimalField(max_digits=24, decimal_places=6, default=0)

    class Meta:
        ordering = ["outbound_stock_move_id", "cost_layer_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["outbound_stock_move", "cost_layer"],
                name="unique_inventory_cost_layer_consumption",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "outbound_stock_move"],
                name="inv_cost_consume_move_idx",
            ),
            models.Index(
                fields=["company", "cost_layer"],
                name="inv_cost_consume_layer_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        move = self.outbound_stock_move if self.outbound_stock_move_id else None
        layer = self.cost_layer if self.cost_layer_id else None
        if move and move.direction != StockMove.Direction.OUT:
            errors["outbound_stock_move"] = "A cost-layer consumption must reference an outbound Stock Move."
        if move and layer:
            if (
                move.company_id != self.company_id
                or layer.company_id != self.company_id
                or move.product_id != layer.product_id
                or move.warehouse_id != layer.warehouse_id
            ):
                errors["cost_layer"] = "Cost-layer consumption must use the same company, product, and warehouse."
        if self.quantity <= ZERO:
            errors["quantity"] = "Consumed quantity must be positive."
        if self.amount < ZERO:
            errors["amount"] = "Consumed cost cannot be negative."
        if errors:
            raise ValidationError(errors)


class InventoryStockFinanceLedger(TimeStampedModel):
    """Append-only stock/GL provenance adapted from HMX ``stock_fin_ledger``.

    A row is written by the Inventory → Finance adapter for every valuation
    effect. Corrections (including negative-stock COGS settlement) are new
    rows linked to their cause; an existing row is never edited in place.
    """

    class Kind(models.TextChoices):
        IN = "in", "Receipt"
        OUT = "out", "Issue"
        NEG_OUT = "neg_out", "Negative Stock Issue"
        NEG_SETTLE = "neg_settle", "Negative Stock Settlement"
        COGS_REVAL = "cogs_reval", "COGS Revaluation"
        COUNT_REVAL = "count_reval", "Stock Count Revaluation"
        LANDED_COST = "landed_cost", "Landed Cost"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_stock_finance_ledger",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_stock_finance_ledger",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_stock_finance_ledger",
    )
    stock_move = models.ForeignKey(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="inventory_stock_finance_ledger",
    )
    accounting_event = models.ForeignKey(
        "gsshop_finance.AccountingIntegrationEvent",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="inventory_stock_finance_ledger_rows",
    )
    cause = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="settlement_rows",
    )
    account = models.ForeignKey(
        "gsshop_finance.Account",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="inventory_stock_finance_ledger_rows",
    )
    source_key = models.CharField(max_length=180, unique=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    reference = models.CharField(max_length=120, blank=True)
    entry_date = models.DateField(default=timezone.localdate, db_index=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=8, default=0)
    value = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    provisional_value = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["entry_date", "pk"]
        indexes = [
            models.Index(
                fields=["company", "product", "warehouse", "entry_date", "id"],
                name="inv_sfl_scope_date_idx",
            ),
            models.Index(
                fields=["company", "kind", "product", "warehouse"],
                name="inv_sfl_kind_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        for field_name in ("warehouse", "product"):
            record = getattr(self, field_name, None)
            if record and record.company_id != self.company_id:
                errors[field_name] = "Stock-finance ledger dimensions must belong to the same company."
        if self.accounting_event_id and self.accounting_event.company_id != self.company_id:
            errors["accounting_event"] = "Stock-finance ledger event must belong to the same company."
        if self.account_id and self.account.company_id != self.company_id:
            errors["account"] = "Stock-finance ledger account must belong to the same company."
        if self.stock_move_id and (
            self.stock_move.company_id != self.company_id
            or self.stock_move.product_id != self.product_id
            or self.stock_move.warehouse_id != self.warehouse_id
        ):
            errors["stock_move"] = "Stock-finance ledger Stock Move dimensions do not reconcile."
        if self.cause_id and (
            self.cause.company_id != self.company_id
            or self.cause.product_id != self.product_id
            or self.cause.warehouse_id != self.warehouse_id
        ):
            errors["cause"] = "Stock-finance ledger correction cause dimensions do not reconcile."
        if self.kind == self.Kind.NEG_SETTLE and (
            not self.cause_id or self.cause.kind != self.Kind.NEG_OUT
        ):
            errors["cause"] = "Negative-stock settlement rows require a Negative Stock Issue cause."
        if self.kind in {self.Kind.IN, self.Kind.NEG_OUT} and self.quantity <= ZERO:
            errors["quantity"] = "Stock-finance movement rows require a positive quantity."
        if self.quantity < ZERO:
            errors["quantity"] = "Stock-finance ledger quantity cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Stock-finance ledger rows are immutable; append a correction row instead.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Stock-finance ledger rows are immutable and cannot be deleted.")


class InventoryLandedCost(TimeStampedModel):
    """Landed-cost document that allocates additional value to receipt layers."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        REVERSED = "reversed", "Reversed"

    class AllocationMethod(models.TextChoices):
        QUANTITY = "quantity", "By Quantity"
        VALUE = "value", "By Existing Value"
        EQUAL = "equal", "Equal"

    class ApprovalStatus(models.TextChoices):
        APPROVED = "approved", "Approved"
        PENDING = "pending", "Pending Approval"
        REJECTED = "rejected", "Rejected"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="inventory_landed_costs")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="inventory_landed_costs")
    reference = models.CharField(max_length=80)
    cost_date = models.DateField(default=timezone.localdate)
    allocation_method = models.CharField(max_length=16, choices=AllocationMethod.choices, default=AllocationMethod.QUANTITY)
    total_amount = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    approval_status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.APPROVED, db_index=True)
    accounting_event = models.ForeignKey(
        "gsshop_finance.AccountingIntegrationEvent",
        on_delete=models.PROTECT,
        related_name="inventory_landed_costs",
        blank=True,
        null=True,
    )
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="posted_inventory_landed_costs", blank=True, null=True)
    posted_at = models.DateTimeField(blank=True, null=True)
    reversed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reversed_inventory_landed_costs", blank=True, null=True)
    reversed_at = models.DateTimeField(blank=True, null=True)
    reversal_of = models.OneToOneField("self", on_delete=models.PROTECT, related_name="reversal", blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-cost_date", "-pk"]
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="unique_inventory_landed_cost_reference")]
        indexes = [models.Index(fields=["company", "warehouse", "status", "cost_date"], name="inv_landed_cost_scope_idx")]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Landed cost warehouse must belong to the selected company."
        if self.total_amount < ZERO:
            errors["total_amount"] = "Landed cost amount cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = f"LC-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.reference


class InventoryLandedCostLine(TimeStampedModel):
    landed_cost = models.ForeignKey(InventoryLandedCost, on_delete=models.CASCADE, related_name="lines")
    description = models.CharField(max_length=160)
    amount = models.DecimalField(max_digits=24, decimal_places=6)
    expense_account = models.ForeignKey(
        "gsshop_finance.Account",
        on_delete=models.PROTECT,
        related_name="inventory_landed_cost_lines",
        blank=True,
        null=True,
    )
    sequence = models.PositiveIntegerField(default=10)

    class Meta:
        ordering = ["sequence", "pk"]

    def clean(self):
        super().clean()
        if self.amount <= ZERO:
            raise ValidationError({"amount": "Landed cost line amount must be positive."})
        if self.expense_account_id and self.expense_account.company_id != self.landed_cost.company_id:
            raise ValidationError({"expense_account": "Expense account must belong to the landed-cost company."})


class InventoryLandedCostAllocation(TimeStampedModel):
    landed_cost = models.ForeignKey(InventoryLandedCost, on_delete=models.CASCADE, related_name="allocations")
    stock_move = models.ForeignKey(StockMove, on_delete=models.PROTECT, related_name="inventory_landed_cost_allocations")
    cost_layer = models.ForeignKey(InventoryCostLayer, on_delete=models.PROTECT, related_name="landed_cost_allocations", blank=True, null=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    allocated_amount = models.DecimalField(max_digits=24, decimal_places=6, default=0)

    class Meta:
        ordering = ["landed_cost_id", "stock_move_id", "pk"]
        constraints = [models.UniqueConstraint(fields=["landed_cost", "stock_move"], name="unique_inventory_landed_cost_allocation")]

    def clean(self):
        super().clean()
        if self.quantity <= ZERO or self.allocated_amount < ZERO:
            raise ValidationError("Landed cost allocation quantity/value is invalid.")
        if self.stock_move.company_id != self.landed_cost.company_id or self.stock_move.warehouse_id != self.landed_cost.warehouse_id:
            raise ValidationError("Landed cost allocation Stock Move must belong to the landed-cost warehouse/company.")
        if self.stock_move.direction != StockMove.Direction.IN:
            raise ValidationError("Landed cost can only allocate inbound Stock Moves.")


class InventoryValuationReconciliation(TimeStampedModel):
    class Status(models.TextChoices):
        MATCHED = "matched", "Matched"
        VARIANCE = "variance", "Variance"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="inventory_reconciliations")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="inventory_reconciliations")
    reconciliation_date = models.DateField(db_index=True)
    inventory_value = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    accounting_value = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    variance = models.DecimalField(max_digits=24, decimal_places=6, default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.MATCHED, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-reconciliation_date", "warehouse__code", "pk"]
        constraints = [models.UniqueConstraint(fields=["company", "warehouse", "reconciliation_date"], name="unique_inventory_reconciliation")]


class InventoryRouteExecution(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    class ApprovalStatus(models.TextChoices):
        APPROVED = "approved", "Approved"
        PENDING = "pending", "Pending Approval"
        REJECTED = "rejected", "Rejected"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="inventory_route_executions")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="inventory_route_executions", blank=True, null=True)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="inventory_route_executions")
    route_rule = models.ForeignKey(InventoryRouteRule, on_delete=models.PROTECT, related_name="executions")
    reference = models.CharField(max_length=80)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="inventory_route_executions")
    lot = models.ForeignKey(InventoryLotSerial, on_delete=models.PROTECT, related_name="inventory_route_executions", blank=True, null=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    approval_status = models.CharField(max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.APPROVED, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_inventory_route_executions")
    completed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="completed_inventory_route_executions", blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="unique_inventory_route_execution_reference")]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Route execution warehouse must belong to the selected company."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Route execution product must belong to the selected company."
        if self.route_rule_id and (self.route_rule.company_id != self.company_id or self.route_rule.warehouse_id != self.warehouse_id):
            errors["route_rule"] = "Route rule must belong to the execution company and warehouse."
        if self.lot_id and (self.lot.company_id != self.company_id or self.lot.product_id != self.product_id):
            errors["lot"] = "Route execution lot must match the product/company."
        if self.quantity <= ZERO:
            errors["quantity"] = "Route execution quantity must be positive."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = f"ROUTE-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        self.full_clean()
        return super().save(*args, **kwargs)


class InventoryRouteStep(TimeStampedModel):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    execution = models.ForeignKey(InventoryRouteExecution, on_delete=models.CASCADE, related_name="steps")
    sequence = models.PositiveIntegerField(default=10)
    step_type = models.CharField(max_length=24)
    source_location = models.ForeignKey(InventoryLocation, on_delete=models.PROTECT, related_name="route_step_sources")
    destination_location = models.ForeignKey(InventoryLocation, on_delete=models.PROTECT, related_name="route_step_destinations")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    source_stock_move = models.OneToOneField(StockMove, on_delete=models.PROTECT, related_name="inventory_route_step_source", blank=True, null=True)
    destination_stock_move = models.OneToOneField(StockMove, on_delete=models.PROTECT, related_name="inventory_route_step_destination", blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["execution_id", "sequence", "pk"]
        constraints = [models.UniqueConstraint(fields=["execution", "sequence"], name="unique_inventory_route_step_sequence")]

    def clean(self):
        super().clean()
        if self.source_location_id and self.destination_location_id:
            if self.source_location.warehouse_id != self.execution.warehouse_id or self.destination_location.warehouse_id != self.execution.warehouse_id:
                raise ValidationError("Route step locations must belong to the execution warehouse.")
            if self.source_location_id == self.destination_location_id:
                raise ValidationError("Route step source and destination must differ.")


class InventoryVendorReceipt(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        REVERSED = "reversed", "Reversed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="inventory_vendor_receipts")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="inventory_vendor_receipts")
    vendor = models.ForeignKey(Contact, on_delete=models.PROTECT, related_name="inventory_vendor_receipts")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="inventory_vendor_receipts")
    location = models.ForeignKey(InventoryLocation, on_delete=models.PROTECT, related_name="inventory_vendor_receipts")
    lot = models.ForeignKey(InventoryLotSerial, on_delete=models.PROTECT, related_name="inventory_vendor_receipts", blank=True, null=True)
    reference = models.CharField(max_length=80)
    receipt_date = models.DateField(default=timezone.localdate)
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    stock_move = models.OneToOneField(StockMove, on_delete=models.PROTECT, related_name="inventory_vendor_receipt", blank=True, null=True)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="posted_inventory_vendor_receipts", blank=True, null=True)
    posted_at = models.DateTimeField(blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-receipt_date", "-pk"]
        constraints = [models.UniqueConstraint(fields=["company", "reference"], name="unique_inventory_vendor_receipt_reference")]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Vendor receipt warehouse must belong to the selected company."
        if self.vendor_id and self.vendor.company_id != self.company_id:
            errors["vendor"] = "Vendor receipt vendor must belong to the selected company."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Vendor receipt product must belong to the selected company."
        if self.location_id and (self.location.warehouse_id != self.warehouse_id or self.location.usage != InventoryLocation.Usage.INTERNAL):
            errors["location"] = "Vendor receipt location must be an Internal location in the selected warehouse."
        if self.lot_id and (self.lot.company_id != self.company_id or self.lot.product_id != self.product_id):
            errors["lot"] = "Vendor receipt lot must match the product/company."
        if self.quantity <= ZERO:
            errors["quantity"] = "Vendor receipt quantity must be positive."
        if self.unit_cost < ZERO:
            errors["unit_cost"] = "Vendor receipt unit cost cannot be negative."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = f"VREC-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        self.full_clean()
        return super().save(*args, **kwargs)


class InventoryStockCount(TimeStampedModel):
    """Physical-count document with a frozen warehouse snapshot."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        VALIDATED = "validated", "Validated"
        CANCELLED = "cancelled", "Cancelled"

    class ProductScope(models.TextChoices):
        ALL = "all_product", "All Products"
        SELECTED = "product", "Specific Products"

    class CountedDefault(models.TextChoices):
        ZERO = "zero", "Default To Zero"
        SYSTEM = "system_qty", "Based on System Quantity"

    class AccountingStatus(models.TextChoices):
        NOT_REQUIRED = "not_required", "No Cost Revaluation"
        PENDING_APPROVAL = "pending_approval", "Cost Revaluation Pending Approval"
        APPROVED = "approved", "Cost Revaluation Approved"
        POSTED = "posted", "Cost Revaluation Posted"
        REVERSED = "reversed", "Cost Revaluation Reversed"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_stock_counts",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_stock_counts",
        blank=True,
        null=True,
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_stock_counts",
    )
    name = models.CharField(max_length=80)
    locations = models.ManyToManyField(
        InventoryLocation,
        related_name="stock_counts",
        blank=True,
    )
    inventoried_product = models.CharField(
        max_length=20,
        choices=ProductScope.choices,
        default=ProductScope.ALL,
    )
    products = models.ManyToManyField(
        Product,
        related_name="inventory_stock_counts",
        blank=True,
    )
    include_zero_stock_product = models.BooleanField(default=False)
    counted_qty_default = models.CharField(
        max_length=20,
        choices=CountedDefault.choices,
        default=CountedDefault.SYSTEM,
    )
    inv_gain_account = models.ForeignKey(
        "gsshop_finance.Account",
        on_delete=models.PROTECT,
        related_name="inventory_stock_count_gain_accounts",
        blank=True,
        null=True,
    )
    inv_loss_account = models.ForeignKey(
        "gsshop_finance.Account",
        on_delete=models.PROTECT,
        related_name="inventory_stock_count_loss_accounts",
        blank=True,
        null=True,
    )
    inv_revaluation_gain_account = models.ForeignKey(
        "gsshop_finance.Account",
        on_delete=models.PROTECT,
        related_name="inventory_stock_count_revaluation_gain_accounts",
        blank=True,
        null=True,
    )
    inv_revaluation_loss_account = models.ForeignKey(
        "gsshop_finance.Account",
        on_delete=models.PROTECT,
        related_name="inventory_stock_count_revaluation_loss_accounts",
        blank=True,
        null=True,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    notes = models.TextField(blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="confirmed_inventory_stock_counts",
        blank=True,
        null=True,
        editable=False,
    )
    confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="completed_inventory_stock_counts",
        blank=True,
        null=True,
        editable=False,
    )
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    validated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="validated_inventory_stock_counts",
        blank=True,
        null=True,
        editable=False,
    )
    validated_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cancelled_inventory_stock_counts",
        blank=True,
        null=True,
        editable=False,
    )
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)
    accounting_status = models.CharField(
        max_length=20,
        choices=AccountingStatus.choices,
        default=AccountingStatus.NOT_REQUIRED,
        db_index=True,
    )
    accounting_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="approved_inventory_stock_count_accounting",
        blank=True,
        null=True,
        editable=False,
    )
    accounting_approved_at = models.DateTimeField(blank=True, null=True, editable=False)
    accounting_reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reversed_inventory_stock_count_accounting",
        blank=True,
        null=True,
        editable=False,
    )
    accounting_reversed_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_inventory_stock_count_name",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "branch", "warehouse", "status"],
                name="inventory_count_scope_idx",
            ),
            models.Index(
                fields=["company", "warehouse", "accounting_status"],
                name="inventory_count_acct_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                errors["warehouse"] = "Stock Count warehouse must belong to the selected company."
            if self.warehouse.branch_id != self.branch_id:
                errors["branch"] = "Stock Count branch must match its warehouse branch."
        for field_name in (
            "inv_gain_account",
            "inv_loss_account",
            "inv_revaluation_gain_account",
            "inv_revaluation_loss_account",
        ):
            account = getattr(self, field_name, None)
            if account and account.company_id != self.company_id:
                errors[field_name] = "Stock Count account must belong to the selected company."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        if not self.name:
            self.name = f"SC-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        self.full_clean(exclude={"locations", "products"})
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only Draft Stock Counts can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.name


class InventoryStockCountLine(TimeStampedModel):
    class LineSource(models.TextChoices):
        BALANCE = "balance", "Balance"
        NO_STOCK = "no_stock", "No Stock"
        MANUAL = "manual", "Manual"

    stock_count = models.ForeignKey(
        InventoryStockCount,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_stock_count_lines",
    )
    location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="stock_count_lines",
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="stock_count_lines",
        blank=True,
        null=True,
    )
    system_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    counted_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    final_unit_cost = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        blank=True,
        null=True,
    )
    difference_qty = models.DecimalField(
        max_digits=18,
        decimal_places=3,
        default=0,
        editable=False,
    )
    line_source = models.CharField(
        max_length=16,
        choices=LineSource.choices,
        default=LineSource.BALANCE,
        editable=False,
    )
    adjustment_stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_stock_count_line",
        blank=True,
        null=True,
        editable=False,
    )

    organization_branch_lookup = "stock_count__branch"

    class Meta:
        ordering = ["product__name", "location__complete_name", "lot__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["stock_count", "product", "location", "lot"],
                name="unique_inventory_stock_count_position",
                nulls_distinct=False,
            ),
            models.CheckConstraint(
                condition=models.Q(counted_qty__gte=0),
                name="inventory_counted_qty_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["stock_count", "product", "location"],
                name="inventory_count_line_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        stock_count = self.stock_count if self.stock_count_id else None
        stock_count_status = (
            InventoryStockCount.objects.filter(pk=self.stock_count_id)
            .values_list("status", flat=True)
            .first()
            if self.stock_count_id
            else None
        )
        if stock_count and stock_count_status != InventoryStockCount.Status.IN_PROGRESS:
            errors["stock_count"] = (
                "Counting lines can only be edited while the Stock Count is In Progress."
            )
        if self.product_id and self.stock_count_id:
            if self.product.company_id != self.stock_count.company_id:
                errors["product"] = "Counting-line product must belong to the Stock Count company."
        if self.location_id and self.stock_count_id:
            if self.location.warehouse_id != self.stock_count.warehouse_id:
                errors["location"] = "Counting-line location must belong to the Stock Count warehouse."
            if self.location.usage != InventoryLocation.Usage.INTERNAL:
                errors["location"] = "Counting lines require an Internal location."
        if self.lot_id:
            if self.lot.product_id != self.product_id or self.lot.company_id != self.stock_count.company_id:
                errors["lot"] = "Lot/serial must belong to the same company and product."
            if (
                self.lot.tracking_type == InventoryLotSerial.TrackingType.SERIAL
                and self.counted_qty > 1
            ):
                errors["counted_qty"] = "A serial-number count cannot exceed one unit."
        if self.counted_qty < 0:
            errors["counted_qty"] = "Counted quantity cannot be negative."
        if self.unit_cost < 0:
            errors["unit_cost"] = "Stock Count unit cost cannot be negative."
        if self.final_unit_cost is not None and self.final_unit_cost < 0:
            errors["final_unit_cost"] = "Final Stock Count unit cost cannot be negative."
        if stock_count and self.location_id and self.product_id:
            freeze_scope = (
                InventoryStockFreeze.objects.filter(stock_count_id=stock_count.pk)
                .values("location_ids", "product_ids")
                .first()
            )
            if not freeze_scope:
                errors["stock_count"] = "The Stock Count warehouse freeze is missing."
            else:
                location_ids = set(freeze_scope["location_ids"] or [])
                if location_ids and not (
                    self.location_id in location_ids
                    or bool(location_ids & set(self.location.ancestor_ids or []))
                ):
                    errors["location"] = "Counting-line location is outside the Stock Count scope."
                product_ids = set(freeze_scope["product_ids"] or [])
                if product_ids and self.product_id not in product_ids:
                    errors["product"] = "Counting-line product is outside the Stock Count scope."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            persisted = type(self).objects.filter(pk=self.pk).values(
                "stock_count_id",
                "product_id",
                "location_id",
                "lot_id",
                "system_qty",
                "unit_cost",
                "line_source",
            ).first()
            immutable_fields = (
                "stock_count_id",
                "product_id",
                "location_id",
                "lot_id",
                "system_qty",
                "unit_cost",
                "line_source",
            )
            if persisted and any(
                persisted[field_name] != getattr(self, field_name)
                for field_name in immutable_fields
            ):
                raise ValidationError(
                    "Counting-line snapshot identity and System Qty are immutable."
                )
        self.difference_qty = self.counted_qty - self.system_qty
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        stock_count_status = InventoryStockCount.objects.filter(
            pk=self.stock_count_id
        ).values_list("status", flat=True).first()
        if stock_count_status != InventoryStockCount.Status.IN_PROGRESS:
            raise ValidationError(
                "Counting lines can only be deleted while the Stock Count is In Progress."
            )
        if self.adjustment_stock_move_id:
            raise ValidationError("A posted counting line cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.stock_count} · {self.product} · {self.location}"


class InventoryStockFreeze(models.Model):
    """Conservative warehouse lock while one Stock Count is being processed."""

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_stock_freezes",
    )
    warehouse = models.OneToOneField(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_stock_freeze",
    )
    stock_count = models.OneToOneField(
        InventoryStockCount,
        on_delete=models.CASCADE,
        related_name="freeze",
    )
    location_ids = models.JSONField(default=list, blank=True)
    product_ids = models.JSONField(default=list, blank=True)
    frozen_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["warehouse_id"]

    def __str__(self):
        return f"{self.warehouse} locked by {self.stock_count}"


class InventoryReservation(TimeStampedModel):
    """Outbound stock reservation with immutable balance allocations."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RESERVED = "reserved", "Reserved"
        PARTIAL = "partially_reserved", "Partially Reserved"
        RELEASED = "released", "Released"
        CONSUMED = "consumed", "Consumed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_reservations",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_reservations",
        blank=True,
        null=True,
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_reservations",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_reservations",
    )
    location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="inventory_reservations",
        blank=True,
        null=True,
        help_text="Leave blank to allocate across active internal locations by priority.",
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="inventory_reservations",
        blank=True,
        null=True,
    )
    ownership_type = models.CharField(
        max_length=16,
        choices=InventoryStockBalance.OwnershipType.choices,
        default=InventoryStockBalance.OwnershipType.COMPANY,
    )
    owner_vendor = models.ForeignKey(
        Contact,
        on_delete=models.PROTECT,
        related_name="inventory_reservations",
        blank=True,
        null=True,
    )
    reference = models.CharField(max_length=80)
    requested_quantity = models.DecimalField(max_digits=18, decimal_places=3)
    reserved_quantity = models.DecimalField(
        max_digits=18,
        decimal_places=3,
        default=0,
        editable=False,
    )
    allow_partial = models.BooleanField(default=False)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    notes = models.TextField(blank=True)
    reserved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reserved_inventory_reservations",
        blank=True,
        null=True,
        editable=False,
    )
    reserved_at = models.DateTimeField(blank=True, null=True, editable=False)
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="released_inventory_reservations",
        blank=True,
        null=True,
        editable=False,
    )
    released_at = models.DateTimeField(blank=True, null=True, editable=False)
    consumed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="consumed_inventory_reservations",
        blank=True,
        null=True,
        editable=False,
    )
    consumed_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cancelled_inventory_reservations",
        blank=True,
        null=True,
        editable=False,
    )
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "reference"],
                name="unique_inventory_reservation_reference",
            ),
            models.CheckConstraint(
                condition=models.Q(requested_quantity__gt=0),
                name="inventory_reservation_requested_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(reserved_quantity__gte=0),
                name="inventory_reservation_reserved_nonnegative",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "branch", "warehouse", "status"],
                name="inv_reservation_scope_idx",
            ),
            models.Index(
                fields=["company", "product", "status"],
                name="inv_reservation_product_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                errors["warehouse"] = "Reservation warehouse must belong to the selected company."
            if self.warehouse.branch_id != self.branch_id:
                errors["branch"] = "Reservation branch must match its warehouse branch."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Reservation product must belong to the selected company."
        elif self.product_id and self.product.product_type != Product.ProductType.STOCKABLE:
            errors["product"] = "Only stockable products can be reserved."
        if self.location_id:
            if self.location.warehouse_id != self.warehouse_id:
                errors["location"] = "Reservation location must belong to the selected warehouse."
            if self.location.usage != InventoryLocation.Usage.INTERNAL:
                errors["location"] = "Reservations require an Internal location."
            if (
                self.status == self.Status.DRAFT
                and (not self.location.active or self.location.is_expired_location)
            ):
                errors["location"] = "Reservations require an active, non-expired location."
        if self.lot_id:
            if self.lot.company_id != self.company_id or self.lot.product_id != self.product_id:
                errors["lot"] = "Reservation lot/serial must match the selected company and product."
            if (
                self.status == self.Status.DRAFT
                and (
                    self.lot.status != InventoryLotSerial.Status.ACTIVE
                    or self.lot.is_expired
                )
            ):
                errors["lot"] = "Reservations require an active, non-expired lot/serial."
            if (
                self.lot.tracking_type == InventoryLotSerial.TrackingType.SERIAL
                and self.requested_quantity > 1
            ):
                errors["requested_quantity"] = "A serial-number reservation cannot exceed one unit."
        if self.ownership_type == InventoryStockBalance.OwnershipType.VENDOR and not self.owner_vendor_id:
            errors["owner_vendor"] = "Vendor-owned reservation requires an owner vendor."
        if self.ownership_type == InventoryStockBalance.OwnershipType.COMPANY and self.owner_vendor_id:
            errors["owner_vendor"] = "Company-owned reservation cannot have an owner vendor."
        if self.owner_vendor_id and self.owner_vendor.company_id != self.company_id:
            errors["owner_vendor"] = "Reservation owner vendor must belong to the reservation company."
        if self.requested_quantity is not None and self.requested_quantity <= ZERO:
            errors["requested_quantity"] = "Requested quantity must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        if not self.reference:
            self.reference = f"RSV-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        if self.pk:
            persisted = type(self).objects.filter(pk=self.pk).values(
                "company_id",
                "branch_id",
                "warehouse_id",
                "product_id",
                "location_id",
                "lot_id",
                "ownership_type",
                "owner_vendor_id",
                "reference",
                "requested_quantity",
                "allow_partial",
            ).first()
            immutable_fields = (
                "company_id",
                "branch_id",
                "warehouse_id",
                "product_id",
                "location_id",
                "lot_id",
                "ownership_type",
                "owner_vendor_id",
                "reference",
                "requested_quantity",
                "allow_partial",
            )
            if persisted and self.status != self.Status.DRAFT and any(
                persisted[field_name] != getattr(self, field_name)
                for field_name in immutable_fields
            ):
                raise ValidationError("Reserved request scope and quantity are immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only Draft Reservations can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference


class InventoryReservationAllocation(models.Model):
    reservation = models.ForeignKey(
        InventoryReservation,
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    balance = models.ForeignKey(
        InventoryStockBalance,
        on_delete=models.PROTECT,
        related_name="reservation_allocations",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="inventory_reservation_allocation",
        blank=True,
        null=True,
    )
    allocated_at = models.DateTimeField(default=timezone.now)

    organization_branch_lookup = "reservation__branch"

    class Meta:
        ordering = ["reservation_id", "balance_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["reservation", "balance"],
                name="unique_inventory_reservation_balance",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="inventory_reservation_allocation_positive",
            ),
        ]

    def delete(self, *args, **kwargs):
        raise ValidationError("Reservation allocations are immutable.")

    def __str__(self):
        return f"{self.reservation} · {self.balance} · {self.quantity}"


class InventoryPicking(TimeStampedModel):
    """Outbound picking adapted from the HMX Transfer/Demand workflow."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Waiting Availability"
        PARTIAL = "partially_available", "Partially Available"
        READY = "ready", "Ready"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_pickings",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_pickings",
        blank=True,
        null=True,
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_pickings",
    )
    reference = models.CharField(max_length=80)
    scheduled_date = models.DateField(default=timezone.localdate, db_index=True)
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="responsible_inventory_pickings",
        blank=True,
        null=True,
    )
    destination_name = models.CharField(max_length=160, blank=True)
    destination_address = models.TextField(blank=True)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    backorder_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="backorders",
        blank=True,
        null=True,
        editable=False,
    )
    notes = models.TextField(blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="confirmed_inventory_pickings",
        blank=True,
        null=True,
        editable=False,
    )
    confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)
    availability_checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="availability_checked_inventory_pickings",
        blank=True,
        null=True,
        editable=False,
    )
    availability_checked_at = models.DateTimeField(
        blank=True,
        null=True,
        editable=False,
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="completed_inventory_pickings",
        blank=True,
        null=True,
        editable=False,
    )
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cancelled_inventory_pickings",
        blank=True,
        null=True,
        editable=False,
    )
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["-scheduled_date", "-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "reference"],
                name="unique_inventory_picking_reference",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "branch", "warehouse", "status"],
                name="inv_picking_scope_idx",
            ),
            models.Index(
                fields=["company", "scheduled_date", "status"],
                name="inv_picking_schedule_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                errors["warehouse"] = "Picking warehouse must belong to the selected company."
            if self.warehouse.branch_id != self.branch_id:
                errors["branch"] = "Picking branch must match its warehouse branch."
        if self.backorder_of_id and (
            self.backorder_of.company_id != self.company_id
            or self.backorder_of.warehouse_id != self.warehouse_id
        ):
            errors["backorder_of"] = "Backorder must keep the original company and warehouse."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        if not self.reference:
            self.reference = f"PICK-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        if self.pk:
            persisted = type(self).objects.filter(pk=self.pk).values(
                "company_id",
                "branch_id",
                "warehouse_id",
                "reference",
                "backorder_of_id",
                "status",
            ).first()
            immutable_fields = (
                "company_id",
                "branch_id",
                "warehouse_id",
                "reference",
                "backorder_of_id",
            )
            if persisted and persisted["status"] != self.Status.DRAFT and any(
                persisted[field_name] != getattr(self, field_name)
                for field_name in immutable_fields
            ):
                raise ValidationError("Confirmed Picking scope is immutable.")
        self.full_clean()
        result = super().save(*args, **kwargs)
        if creating:
            InventoryProofOfDelivery.objects.get_or_create(picking=self)
        return result

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only Draft Pickings can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference


class InventoryPickingLine(TimeStampedModel):
    picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_picking_lines",
    )
    location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="inventory_picking_lines",
        blank=True,
        null=True,
        help_text="Optional exact source location; blank uses location priority.",
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="inventory_picking_lines",
        blank=True,
        null=True,
    )
    requested_quantity = models.DecimalField(max_digits=18, decimal_places=3)
    reserved_quantity = models.DecimalField(
        max_digits=18,
        decimal_places=3,
        default=0,
        editable=False,
    )
    done_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    current_reservation = models.ForeignKey(
        InventoryReservation,
        on_delete=models.PROTECT,
        related_name="current_picking_lines",
        blank=True,
        null=True,
        editable=False,
    )

    organization_branch_lookup = "picking__branch"

    class Meta:
        ordering = ["picking_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["picking", "product", "location", "lot"],
                name="unique_inventory_picking_position",
                nulls_distinct=False,
            ),
            models.CheckConstraint(
                condition=models.Q(requested_quantity__gt=0),
                name="inventory_picking_requested_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(reserved_quantity__gte=0),
                name="inventory_picking_reserved_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(done_quantity__gte=0),
                name="inventory_picking_done_nonnegative",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.product_id:
            if self.product.company_id != self.picking.company_id:
                errors["product"] = "Picking product must belong to the Picking company."
            elif self.product.product_type != Product.ProductType.STOCKABLE:
                errors["product"] = "Only stockable products can be picked."
        if self.location_id:
            if self.location.warehouse_id != self.picking.warehouse_id:
                errors["location"] = "Source location must belong to the Picking warehouse."
            if self.location.usage != InventoryLocation.Usage.INTERNAL:
                errors["location"] = "Picking requires an Internal source location."
        if self.lot_id and (
            self.lot.company_id != self.picking.company_id
            or self.lot.product_id != self.product_id
        ):
            errors["lot"] = "Lot/serial must match the Picking company and product."
        if self.requested_quantity is not None and self.requested_quantity <= ZERO:
            errors["requested_quantity"] = "Requested quantity must be greater than zero."
        if self.done_quantity is not None and self.done_quantity < ZERO:
            errors["done_quantity"] = "Done quantity cannot be negative."
        if self.done_quantity is not None and self.done_quantity > self.reserved_quantity:
            errors["done_quantity"] = "Done quantity cannot exceed reserved quantity."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            persisted = type(self).objects.filter(pk=self.pk).values(
                "picking_id",
                "product_id",
                "location_id",
                "lot_id",
                "requested_quantity",
                "reserved_quantity",
                "current_reservation_id",
            ).first()
            immutable_fields = (
                "picking_id",
                "product_id",
                "location_id",
                "lot_id",
                "requested_quantity",
                "current_reservation_id",
            )
            picking_status = InventoryPicking.objects.filter(
                pk=self.picking_id
            ).values_list("status", flat=True).first()
            if persisted and (
                persisted["reserved_quantity"] != self.reserved_quantity
                or persisted["current_reservation_id"] != self.current_reservation_id
            ):
                raise ValidationError("Picking reservation fields are system managed.")
            if (
                persisted
                and picking_status != InventoryPicking.Status.DRAFT
                and any(
                    persisted[field_name] != getattr(self, field_name)
                    for field_name in immutable_fields
                )
            ):
                raise ValidationError("Confirmed Picking line demand is immutable.")
        else:
            picking_status = self.picking.status
        if picking_status not in {
            InventoryPicking.Status.DRAFT,
            InventoryPicking.Status.CONFIRMED,
            InventoryPicking.Status.PARTIAL,
            InventoryPicking.Status.READY,
        }:
            raise ValidationError("Picking lines cannot be edited in this status.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        status = InventoryPicking.objects.filter(pk=self.picking_id).values_list(
            "status", flat=True
        ).first()
        if status != InventoryPicking.Status.DRAFT:
            raise ValidationError("Only Draft Picking lines can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.picking} · {self.product} · {self.requested_quantity}"


class InventoryPickingBatch(TimeStampedModel):
    """HMX-style multi-document Picking/Packing work queue owner."""

    class ApprovalStatus(models.TextChoices):
        APPROVED = "approved", "Approved"
        PENDING = "pending", "Pending Approval"
        REJECTED = "rejected", "Rejected"

    class BatchType(models.TextChoices):
        PICKING = "picking", "Batch Picking"
        PACKING = "packing", "Batch Packing"
        DELIVERY = "delivery", "Batch Delivery"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Confirmed"
        READY = "ready", "Ready"
        VALIDATING = "validating", "Validating"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_picking_batches",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_picking_batches",
        blank=True,
        null=True,
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_picking_batches",
    )
    reference = models.CharField(max_length=80)
    batch_type = models.CharField(
        max_length=12,
        choices=BatchType.choices,
        default=BatchType.PICKING,
        db_index=True,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    approval_status = models.CharField(
        max_length=16,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.APPROVED,
        db_index=True,
    )
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="responsible_inventory_picking_batches",
        blank=True,
        null=True,
    )
    pickings = models.ManyToManyField(
        InventoryPicking,
        related_name="inventory_picking_batches",
        blank=True,
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="confirmed_inventory_picking_batches",
        blank=True,
        null=True,
        editable=False,
    )
    confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="completed_inventory_picking_batches",
        blank=True,
        null=True,
        editable=False,
    )
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cancelled_inventory_picking_batches",
        blank=True,
        null=True,
        editable=False,
    )
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["-created_at", "reference", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "reference"],
                name="unique_inventory_picking_batch_reference",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "branch", "warehouse", "status"],
                name="inv_pick_batch_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                errors["warehouse"] = "Picking Batch warehouse must belong to the selected company."
            if self.warehouse.branch_id != self.branch_id:
                errors["branch"] = "Picking Batch branch must match its warehouse branch."
        if self.batch_type not in self.BatchType.values:
            errors["batch_type"] = "Invalid Picking Batch type."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        if not self.reference:
            self.reference = f"BATCH-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        if self.pk:
            persisted = type(self).objects.filter(pk=self.pk).values(
                "company_id", "branch_id", "warehouse_id", "reference", "batch_type", "status",
            ).first()
            immutable_fields = ("company_id", "branch_id", "warehouse_id", "reference", "batch_type")
            if persisted and persisted["status"] != self.Status.DRAFT and any(
                persisted[field_name] != getattr(self, field_name) for field_name in immutable_fields
            ):
                raise ValidationError("Confirmed Picking Batch scope is immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only Draft Picking Batches can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference


class InventoryPickingValidationJob(TimeStampedModel):
    """Idempotent Celery job and audit state for Batch Operation Validate."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    batch = models.ForeignKey(
        InventoryPickingBatch,
        on_delete=models.PROTECT,
        related_name="validation_jobs",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="inventory_picking_validation_jobs",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.QUEUED,
        db_index=True,
    )
    client_request_id = models.CharField(max_length=128, blank=True, db_index=True)
    celery_task_id = models.CharField(max_length=64, blank=True, unique=True)
    wizard_options = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    attempt_count = models.PositiveIntegerField(default=0)
    requested_at = models.DateTimeField(default=timezone.now, editable=False)
    started_at = models.DateTimeField(blank=True, null=True, editable=False)
    finished_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "batch__branch"

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["batch", "status", "created_at"], name="inv_pick_validation_job_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "client_request_id"],
                condition=~models.Q(client_request_id=""),
                name="unique_inventory_pick_validation_request",
            ),
        ]

    def clean(self):
        super().clean()

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "batch_id", "requested_by_id", "client_request_id", "wizard_options",
            ).first()
            if previous and any(
                previous[field] != getattr(self, field)
                for field in ("batch_id", "requested_by_id", "client_request_id", "wizard_options")
            ):
                raise ValidationError("Validation job identity and wizard options are immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.batch.reference} · {self.get_status_display()}"


class InventoryProductBarcode(TimeStampedModel):
    """Additional product barcode/UoM contract used by mobile Picking scans."""

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_product_barcodes",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_product_barcodes",
    )
    barcode = models.CharField(max_length=255, db_index=True)
    unit = models.CharField(max_length=24, blank=True)
    quantity_factor = models.DecimalField(max_digits=18, decimal_places=6, default=1)
    active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["company_id", "barcode", "pk"]
        indexes = [
            models.Index(fields=["company", "barcode", "active"], name="inv_product_barcode_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        self.barcode = (self.barcode or "").strip()
        self.unit = (self.unit or "").strip() or (self.product.unit if self.product_id else "Unit")
        if not self.barcode:
            errors["barcode"] = "Product barcode is required."
        if self.product_id and self.product.company_id != self.company_id:
            errors["product"] = "Product barcode must belong to the selected company."
        if self.quantity_factor <= ZERO:
            errors["quantity_factor"] = "Product barcode quantity factor must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.barcode} · {self.product} · {self.quantity_factor} {self.unit}"


class InventoryPickingScanMove(TimeStampedModel):
    """Unposted move staged by a mobile Picking scan.

    HMX creates an unposted Stock Move at scan time and lets Done Qty follow
    those moves. GS Shop's core StockMove is an immutable posted ledger row, so
    this model is the equivalent staging layer; Validate later posts the
    reservation ledger and closes the staged move.
    """

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="scan_moves",
    )
    batch = models.ForeignKey(
        InventoryPickingBatch,
        on_delete=models.PROTECT,
        related_name="scan_moves",
        blank=True,
        null=True,
    )
    picking_line = models.ForeignKey(
        InventoryPickingLine,
        on_delete=models.PROTECT,
        related_name="scan_moves",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_picking_scan_moves",
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="inventory_picking_scan_moves",
        blank=True,
        null=True,
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    uom = models.CharField(max_length=24)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    stock_move = models.ForeignKey(
        StockMove,
        on_delete=models.SET_NULL,
        related_name="inventory_picking_scan_moves",
        blank=True,
        null=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="inventory_picking_scan_moves",
    )

    organization_branch_lookup = "picking__branch"

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["picking_line", "status", "lot"], name="inv_pick_scan_move_line_idx"),
            models.Index(fields=["batch", "status", "created_at"], name="inv_pick_scan_move_batch_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=ZERO),
                name="inventory_picking_scan_move_positive",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.picking_line_id and self.picking_id and self.picking_line.picking_id != self.picking_id:
            errors["picking_line"] = "Scan move line must belong to the selected Picking."
        if self.product_id and self.picking_line_id and self.picking_line.product_id != self.product_id:
            errors["product"] = "Scan move product must match the selected Picking line."
        if self.lot_id and self.lot.product_id != self.product_id:
            errors["lot"] = "Scan move lot must match the scanned product."
        if self.batch_id and self.picking_id and (
            self.batch.company_id != self.picking.company_id
            or self.batch.warehouse_id != self.picking.warehouse_id
        ):
            errors["batch"] = "Scan move Batch must use the same company and warehouse as the Picking."
        if not (self.uom or "").strip():
            errors["uom"] = "Scan move unit snapshot is required."
        if self.quantity is not None and self.quantity <= ZERO:
            errors["quantity"] = "Scan move quantity must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "picking_id", "batch_id", "picking_line_id", "product_id", "lot_id", "uom", "created_by_id",
                "status", "quantity",
            ).first()
            if previous:
                immutable_fields = (
                    "picking_id", "batch_id", "picking_line_id", "product_id", "lot_id", "uom", "created_by_id",
                )
                if any(previous[field] != getattr(self, field) for field in immutable_fields):
                    raise ValidationError("Picking scan move identity is immutable.")
                if previous["status"] != self.Status.OPEN and (
                    previous["status"] != self.status or previous["quantity"] != self.quantity
                ):
                    raise ValidationError("Posted or cancelled scan moves are immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.OPEN:
            raise ValidationError("Posted or cancelled scan moves cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.picking} · {self.product} · {self.quantity}"


class InventoryPickingScanEvent(TimeStampedModel):
    """Immutable accepted Picking scan with HMX-style idempotency and Undo audit."""

    picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="scan_events",
    )
    batch = models.ForeignKey(
        InventoryPickingBatch,
        on_delete=models.PROTECT,
        related_name="scan_events",
        blank=True,
        null=True,
    )
    picking_line = models.ForeignKey(
        InventoryPickingLine,
        on_delete=models.PROTECT,
        related_name="scan_events",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_picking_scan_events",
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="inventory_picking_scan_events",
    )
    scan_move = models.ForeignKey(
        InventoryPickingScanMove,
        on_delete=models.SET_NULL,
        related_name="scan_events",
        blank=True,
        null=True,
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="inventory_picking_scan_events",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    uom = models.CharField(max_length=24)
    client_request_id = models.CharField(max_length=128, db_index=True)
    scanned_at = models.DateTimeField(default=timezone.now, editable=False)
    is_undone = models.BooleanField(default=False, db_index=True)
    undone_at = models.DateTimeField(blank=True, null=True, editable=False)
    undone_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        editable=False,
        related_name="undone_inventory_picking_scan_events",
    )
    undo_reason = models.CharField(max_length=255, blank=True, editable=False)
    undo_request_id = models.CharField(max_length=128, blank=True, editable=False, db_index=True)

    class Meta:
        ordering = ["-scanned_at", "-pk"]
        indexes = [
            models.Index(fields=["picking", "is_undone", "scanned_at"], name="inv_pick_scan_event_idx"),
            models.Index(fields=["operator", "client_request_id"], name="inv_pick_scan_request_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["operator", "client_request_id"],
                condition=models.Q(is_undone=False),
                name="unique_inventory_pick_scan_request",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.picking_line_id and self.picking_id and self.picking_line.picking_id != self.picking_id:
            errors["picking_line"] = "Scan line must belong to the selected Picking."
        if self.product_id and self.picking_line_id and self.picking_line.product_id != self.product_id:
            errors["product"] = "Scan product must match the selected Picking line."
        if (
            self.lot_id
            and self.picking_line_id
            and self.picking_line.lot_id
            and self.picking_line.lot_id != self.lot_id
        ):
            errors["lot"] = "Scan lot must match the selected Picking line."
        if self.batch_id and self.picking_id:
            if (
                self.batch.company_id != self.picking.company_id
                or self.batch.warehouse_id != self.picking.warehouse_id
            ):
                errors["batch"] = "Scan Batch must use the same company and warehouse as the Picking."
        if self.scan_move_id:
            if (
                self.scan_move.picking_id != self.picking_id
                or self.scan_move.picking_line_id != self.picking_line_id
                or self.scan_move.product_id != self.product_id
                or self.scan_move.lot_id != self.lot_id
                or self.scan_move.batch_id != self.batch_id
            ):
                errors["scan_move"] = "Scan move must belong to the same Picking scan scope."
        if not (self.uom or "").strip():
            errors["uom"] = "Scan unit snapshot is required."
        if not (self.client_request_id or "").strip():
            errors["client_request_id"] = "Client scan request ID is required."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "picking_id", "batch_id", "picking_line_id", "product_id", "lot_id", "scan_move_id", "operator_id",
                "quantity", "uom", "client_request_id", "scanned_at",
                "is_undone", "undone_at", "undone_by_id", "undo_reason", "undo_request_id",
            ).first()
            if previous:
                immutable_fields = (
                    "picking_id", "batch_id", "picking_line_id", "product_id", "lot_id", "scan_move_id", "operator_id",
                    "quantity", "uom", "client_request_id", "scanned_at",
                )
                if any(previous[field] != getattr(self, field) for field in immutable_fields):
                    raise ValidationError("Picking scan history is immutable; use Undo for corrections.")
                reversal_fields = (
                    "is_undone", "undone_at", "undone_by_id", "undo_reason", "undo_request_id",
                )
                if (
                    any(previous[field] != getattr(self, field) for field in reversal_fields)
                    and not _PICKING_SCAN_UNDO_WRITE.get()
                ):
                    raise ValidationError("Picking scan history can only be changed through Undo.")
        if self.quantity <= ZERO:
            raise ValidationError("Scanned quantity must be greater than zero.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Picking scan history cannot be deleted.")

    def __str__(self):
        return f"{self.picking} · {self.product} · {self.quantity}"


class InventoryShipmentChain(TimeStampedModel):
    """Explicit Pick → Pack → Delivery demand chain.

    HMX keeps shipment-chain links between the demand on each transfer.  The
    local Picking model is the equivalent demand owner, so this header keeps
    the three terminal documents together and the line model below persists
    each source-demand → target-demand allocation.
    """

    class ChainVersion(models.TextChoices):
        V1 = "v1", "Two-step chain"
        V2 = "v2", "Three-step chain"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        READY = "ready", "Ready"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_shipment_chains",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="inventory_shipment_chains",
        blank=True,
        null=True,
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="inventory_shipment_chains",
    )
    reference = models.CharField(max_length=80)
    chain_version = models.CharField(
        max_length=4,
        choices=ChainVersion.choices,
        default=ChainVersion.V2,
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    source_picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="source_inventory_shipment_chains",
    )
    packing_picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="packing_inventory_shipment_chains",
    )
    delivery_picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="delivery_inventory_shipment_chains",
        blank=True,
        null=True,
    )
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="responsible_inventory_shipment_chains",
        blank=True,
        null=True,
    )
    started_at = models.DateTimeField(blank=True, null=True, editable=False)
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["-created_at", "reference", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "reference"],
                name="unique_inventory_shipment_chain_reference",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "warehouse", "status"],
                name="inv_ship_chain_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        stages = [self.source_picking, self.packing_picking]
        if self.delivery_picking_id:
            stages.append(self.delivery_picking)
        if len({stage.pk for stage in stages if stage and stage.pk}) != len(stages):
            errors["source_picking"] = "Shipment chain stages must use distinct Pickings."
        for field_name, picking in (
            ("source_picking", self.source_picking),
            ("packing_picking", self.packing_picking),
            ("delivery_picking", self.delivery_picking),
        ):
            if picking and (
                picking.company_id != self.company_id
                or picking.warehouse_id != self.warehouse_id
            ):
                errors[field_name] = "Shipment chain Pickings must share company and warehouse."
        if self.chain_version == self.ChainVersion.V2 and not self.delivery_picking_id:
            errors["delivery_picking"] = "A three-step chain requires a Delivery Picking."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        if not self.reference:
            self.reference = f"SHIP-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "company_id", "branch_id", "warehouse_id", "reference",
                "chain_version", "source_picking_id", "packing_picking_id", "delivery_picking_id",
                "status",
            ).first()
            if previous and previous["status"] != self.Status.DRAFT:
                immutable = (
                    "company_id", "branch_id", "warehouse_id", "reference", "chain_version",
                    "source_picking_id", "packing_picking_id", "delivery_picking_id",
                )
                if any(previous[field] != getattr(self, field) for field in immutable):
                    raise ValidationError("A non-Draft shipment chain is immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.Status.DRAFT:
            raise ValidationError("Only Draft shipment chains can be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.reference


class InventoryShipmentChainLine(TimeStampedModel):
    """Immutable-after-release source/target demand allocation."""

    chain = models.ForeignKey(
        InventoryShipmentChain,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    sequence = models.PositiveSmallIntegerField(default=1)
    source_picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="source_inventory_shipment_chain_lines",
    )
    source_line = models.ForeignKey(
        InventoryPickingLine,
        on_delete=models.PROTECT,
        related_name="source_inventory_shipment_chain_lines",
    )
    target_picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="target_inventory_shipment_chain_lines",
    )
    target_line = models.ForeignKey(
        InventoryPickingLine,
        on_delete=models.PROTECT,
        related_name="target_inventory_shipment_chain_lines",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_shipment_chain_lines",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    source_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="inventory_shipment_chain_lines",
        blank=True,
        null=True,
    )

    class Meta:
        ordering = ["chain_id", "sequence", "pk"]
        indexes = [
            models.Index(fields=["chain", "sequence"], name="inv_ship_chain_line_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=ZERO), name="inventory_ship_chain_qty_positive"),
            models.UniqueConstraint(
                fields=["chain", "sequence", "source_line", "target_line"],
                name="unique_inventory_ship_chain_demand_pair",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.source_line_id and self.source_line.picking_id != self.source_picking_id:
            errors["source_line"] = "Source demand must belong to source Picking."
        if self.target_line_id and self.target_line.picking_id != self.target_picking_id:
            errors["target_line"] = "Target demand must belong to target Picking."
        if self.product_id and (
            self.source_line.product_id != self.product_id
            or self.target_line.product_id != self.product_id
        ):
            errors["product"] = "Source, target, and chain product must match."
        if self.source_picking_id and self.target_picking_id and (
            self.source_picking.company_id != self.target_picking.company_id
            or self.source_picking.warehouse_id != self.target_picking.warehouse_id
        ):
            errors["target_picking"] = "Chain demand Pickings must share company and warehouse."
        if self.quantity is not None and self.quantity <= ZERO:
            errors["quantity"] = "Chain quantity must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "chain_id", "sequence", "source_picking_id", "source_line_id",
                "target_picking_id", "target_line_id", "product_id", "quantity", "source_location_id",
            ).first()
            if previous and any(
                previous[field] != getattr(self, field)
                for field in (
                    "chain_id", "sequence", "source_picking_id", "source_line_id",
                    "target_picking_id", "target_line_id", "product_id", "quantity", "source_location_id",
                )
            ) and InventoryShipmentChain.objects.filter(
                pk=self.chain_id,
                status__in=(InventoryShipmentChain.Status.READY, InventoryShipmentChain.Status.IN_PROGRESS,
                            InventoryShipmentChain.Status.DONE, InventoryShipmentChain.Status.CANCELLED),
            ).exists():
                raise ValidationError("Released shipment-chain lines are immutable.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if InventoryShipmentChain.objects.filter(
            pk=self.chain_id,
            status__in=(InventoryShipmentChain.Status.READY, InventoryShipmentChain.Status.IN_PROGRESS,
                        InventoryShipmentChain.Status.DONE, InventoryShipmentChain.Status.CANCELLED),
        ).exists():
            raise ValidationError("Released shipment-chain lines cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.chain} · {self.product} · {self.quantity}"


class InventoryPackageType(TimeStampedModel):
    """Company package master adapted from HMX ``stock_package_type``."""

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_package_types",
    )
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    reusable = models.BooleanField(default=False)
    auto_generated = models.BooleanField(default=True)
    strict_compatibility = models.BooleanField(
        default=False,
        help_text="Reserved for product-category compatibility once Product categories are enabled.",
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["company_id", "name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                name="unique_inventory_package_type_code",
            ),
            models.UniqueConstraint(
                fields=["company", "name"],
                name="unique_inventory_package_type_name",
            ),
        ]

    def clean(self):
        super().clean()
        self.code = (self.code or "").strip().upper()
        self.name = (self.name or "").strip()
        errors = {}
        if not self.code:
            errors["code"] = "Package Type code is required."
        if not self.name:
            errors["name"] = "Package Type name is required."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.packages.exists():
            raise ValidationError("Package Types already used by Packages cannot be deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.code} - {self.name}"


class InventoryPackage(TimeStampedModel):
    """Physical package and its protected HMX-compatible lifecycle."""

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        IN_USE = "in_use", "In Use"
        IN_TRANSIT = "in_transit", "In Transit"
        AWAITING_RETURN = "awaiting_return", "Awaiting Return"
        ARCHIVED = "archived", "Archived"

    class HolderType(models.TextChoices):
        WAREHOUSE = "warehouse", "Warehouse"
        CUSTOMER = "customer", "Customer"
        VENDOR = "vendor", "Vendor"
        TRANSIT = "transit", "Transit"

    class ArchiveSource(models.TextChoices):
        MANUAL = "manual", "Manual"
        AUTOMATIC = "automatic", "Automatic"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="inventory_packages",
    )
    package_type = models.ForeignKey(
        InventoryPackageType,
        on_delete=models.PROTECT,
        related_name="packages",
    )
    code = models.CharField(max_length=80)
    barcode = models.CharField(max_length=120, blank=True, null=True, unique=True)
    pack_date = models.DateField(default=timezone.localdate)
    reusable = models.BooleanField(default=False)
    return_expected = models.BooleanField(default=False)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.AVAILABLE,
        db_index=True,
        editable=False,
    )
    active = models.BooleanField(default=True, db_index=True, editable=False)
    archive_source = models.CharField(
        max_length=16,
        choices=ArchiveSource.choices,
        blank=True,
        editable=False,
    )
    archive_reason = models.TextField(blank=True, editable=False)
    current_holder_type = models.CharField(
        max_length=16,
        choices=HolderType.choices,
        default=HolderType.WAREHOUSE,
        editable=False,
    )
    owner_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="owned_inventory_packages",
    )
    current_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="current_inventory_packages",
        blank=True,
        null=True,
        editable=False,
    )
    current_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="current_inventory_packages",
        blank=True,
        null=True,
        editable=False,
    )
    current_picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="assigned_packages",
        blank=True,
        null=True,
        editable=False,
    )

    organization_branch_lookup = "owner_warehouse__branch"

    class Meta:
        ordering = ["company_id", "code", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"],
                name="unique_inventory_package_code",
            ),
            models.CheckConstraint(
                condition=models.Q(return_expected=False) | models.Q(reusable=True),
                name="inventory_package_return_requires_reusable",
            ),
        ]
        indexes = [
            models.Index(
                fields=["company", "owner_warehouse", "status", "active"],
                name="inv_package_scope_idx",
            ),
        ]

    def clean(self):
        super().clean()
        self.code = (self.code or "").strip().upper()
        self.barcode = (self.barcode or "").strip() or None
        errors = {}
        if not self.code:
            errors["code"] = "Package code is required."
        if self.package_type_id and self.package_type.company_id != self.company_id:
            errors["package_type"] = "Package Type must belong to the Package company."
        if self.owner_warehouse_id and self.owner_warehouse.company_id != self.company_id:
            errors["owner_warehouse"] = "Owner Warehouse must belong to the Package company."
        if self.current_warehouse_id and self.current_warehouse.company_id != self.company_id:
            errors["current_warehouse"] = "Current Warehouse must belong to the Package company."
        if self.current_location_id and self.current_location.company_id != self.company_id:
            errors["current_location"] = "Current Location must belong to the Package company."
        if self.current_picking_id and self.current_picking.company_id != self.company_id:
            errors["current_picking"] = "Current Picking must belong to the Package company."
        if self.return_expected and not self.reusable:
            errors["return_expected"] = "Return Expected is only valid for reusable Packages."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.package_type_id:
                self.reusable = self.package_type.reusable
                if not self.code and self.package_type.auto_generated:
                    self.code = f"PKG-{timezone.localdate():%Y%m%d}-{uuid4().hex[:8].upper()}"
            if self.owner_warehouse_id and not self.current_warehouse_id:
                self.current_warehouse_id = self.owner_warehouse_id
        elif not getattr(self, "_allow_lifecycle_transition", False):
            persisted = type(self).objects.filter(pk=self.pk).values(
                "status",
                "active",
                "archive_source",
                "archive_reason",
                "current_holder_type",
                "current_warehouse_id",
                "current_location_id",
                "current_picking_id",
            ).first()
            protected = (
                "status",
                "active",
                "archive_source",
                "archive_reason",
                "current_holder_type",
                "current_warehouse_id",
                "current_location_id",
                "current_picking_id",
            )
            if persisted and any(
                persisted[field_name] != getattr(self, field_name)
                for field_name in protected
            ):
                raise ValidationError("Package lifecycle fields are system managed.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.allocations.exists() or self.movement_history.exists():
            raise ValidationError("A Package with transaction history must be archived, not deleted.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.code


class InventoryPackageAllocation(TimeStampedModel):
    """A bounded split of one ready Picking line into a physical Package."""

    picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="package_allocations",
    )
    picking_line = models.ForeignKey(
        InventoryPickingLine,
        on_delete=models.PROTECT,
        related_name="package_allocations",
    )
    package = models.ForeignKey(
        InventoryPackage,
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)

    organization_branch_lookup = "picking__branch"

    class Meta:
        ordering = ["picking_id", "picking_line_id", "package_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["picking_line", "package"],
                name="unique_inventory_package_allocation",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="inventory_package_allocation_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=["picking", "package"],
                name="inv_pack_alloc_pick_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.picking_id and self.picking.status != InventoryPicking.Status.READY:
            errors["picking"] = "Package allocation is only available for a Ready Picking."
        if self.picking_line_id and self.picking_line.picking_id != self.picking_id:
            errors["picking_line"] = "Picking Line must belong to the selected Picking."
        if self.package_id:
            if self.package.company_id != self.picking.company_id:
                errors["package"] = "Package company must match the Picking company."
            if not self.package.active or self.package.status not in {
                InventoryPackage.Status.AVAILABLE,
                InventoryPackage.Status.IN_USE,
            }:
                errors["package"] = "Only active Available Packages can be packed."
            if (
                self.package.status == InventoryPackage.Status.IN_USE
                and self.package.current_picking_id != self.picking_id
            ):
                errors["package"] = "Package is already assigned to another Picking."
        if self.quantity is not None and self.quantity <= ZERO:
            errors["quantity"] = "Packed quantity must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.picking.status != InventoryPicking.Status.READY:
            raise ValidationError("Package allocations are immutable after Picking validation.")
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.picking} · {self.package} · {self.quantity}"


class InventoryPackageMovementHistory(models.Model):
    """Append-only package lifecycle and content movement history."""

    class HistoryType(models.TextChoices):
        PACKAGE = "package_movement", "Package Movement"
        CONTENT = "content_movement", "Item Movement"

    package = models.ForeignKey(
        InventoryPackage,
        on_delete=models.PROTECT,
        related_name="movement_history",
    )
    history_type = models.CharField(
        max_length=24,
        choices=HistoryType.choices,
        default=HistoryType.PACKAGE,
    )
    movement = models.CharField(max_length=40)
    source_status = models.CharField(max_length=24, choices=InventoryPackage.Status.choices, blank=True)
    destination_status = models.CharField(max_length=24, choices=InventoryPackage.Status.choices, blank=True)
    source_holder_type = models.CharField(max_length=16, choices=InventoryPackage.HolderType.choices, blank=True)
    destination_holder_type = models.CharField(max_length=16, choices=InventoryPackage.HolderType.choices, blank=True)
    source_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="source_inventory_package_history",
        blank=True,
        null=True,
    )
    destination_warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="destination_inventory_package_history",
        blank=True,
        null=True,
    )
    source_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="source_inventory_package_history",
        blank=True,
        null=True,
    )
    destination_location = models.ForeignKey(
        InventoryLocation,
        on_delete=models.PROTECT,
        related_name="destination_inventory_package_history",
        blank=True,
        null=True,
    )
    picking = models.ForeignKey(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="package_movement_history",
        blank=True,
        null=True,
    )
    picking_line = models.ForeignKey(
        InventoryPickingLine,
        on_delete=models.PROTECT,
        related_name="package_movement_history",
        blank=True,
        null=True,
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="inventory_package_movement_history",
        blank=True,
        null=True,
    )
    lot = models.ForeignKey(
        InventoryLotSerial,
        on_delete=models.PROTECT,
        related_name="inventory_package_movement_history",
        blank=True,
        null=True,
    )
    quantity_in = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    quantity_out = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="inventory_package_movement_history",
    )
    moved_at = models.DateTimeField(default=timezone.now, db_index=True)
    notes = models.TextField(blank=True)

    organization_branch_lookup = "package__owner_warehouse__branch"

    class Meta:
        ordering = ["-moved_at", "-pk"]
        indexes = [
            models.Index(
                fields=["package", "moved_at"],
                name="inv_pack_history_idx",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Package movement history is append-only.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Package movement history is append-only.")

    def __str__(self):
        return f"{self.package} · {self.movement} · {self.moved_at:%Y-%m-%d %H:%M}"


class InventoryProofOfDelivery(TimeStampedModel):
    """Mobile-friendly sender/receiver evidence for one outbound Picking."""

    class Status(models.TextChoices):
        PENDING_BOTH = "pending_both", "Pending Both"
        PENDING_SENDER = "pending_sender", "Pending Sender"
        PENDING_RECEIVER = "pending_receiver", "Pending Receiver"
        COMPLETED = "completed", "Completed"

    document_validators = [
        FileExtensionValidator(POD_DOCUMENT_EXTENSIONS),
        validate_pod_file_size,
    ]
    image_validators = [
        FileExtensionValidator(POD_IMAGE_EXTENSIONS),
        validate_pod_file_size,
    ]

    picking = models.OneToOneField(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="proof_of_delivery",
    )
    carrier_name = models.CharField(max_length=120, blank=True)
    tracking_reference = models.CharField(max_length=120, blank=True)
    dispatched_at = models.DateTimeField(blank=True, null=True, editable=False)
    delivered_at = models.DateTimeField(blank=True, null=True, editable=False)
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING_BOTH,
        editable=False,
        db_index=True,
    )
    sender_name = models.CharField(max_length=255, blank=True)
    sender_signature = models.ImageField(
        upload_to="inventory/pod/signatures/",
        validators=image_validators,
        blank=True,
    )
    sender_signed_at = models.DateTimeField(blank=True, null=True, editable=False)
    receiver_name = models.CharField(max_length=255, blank=True)
    receiver_signature = models.ImageField(
        upload_to="inventory/pod/signatures/",
        validators=image_validators,
        blank=True,
    )
    receiver_signed_at = models.DateTimeField(blank=True, null=True, editable=False)
    notes = models.TextField(blank=True)
    evidence_document = models.FileField(
        upload_to="inventory/pod/documents/",
        validators=document_validators,
        blank=True,
    )
    evidence_photo = models.ImageField(
        upload_to="inventory/pod/photos/",
        validators=image_validators,
        blank=True,
    )
    evidence_caption = models.CharField(max_length=255, blank=True)
    evidence_uploaded_at = models.DateTimeField(blank=True, null=True, editable=False)
    sender_evidence_document = models.FileField(
        upload_to="inventory/pod/sender/documents/",
        validators=document_validators,
        blank=True,
    )
    sender_evidence_photo = models.ImageField(
        upload_to="inventory/pod/sender/photos/",
        validators=image_validators,
        blank=True,
    )
    sender_evidence_caption = models.CharField(max_length=255, blank=True)
    sender_evidence_uploaded_at = models.DateTimeField(blank=True, null=True, editable=False)
    receiver_evidence_document = models.FileField(
        upload_to="inventory/pod/receiver/documents/",
        validators=document_validators,
        blank=True,
    )
    receiver_evidence_photo = models.ImageField(
        upload_to="inventory/pod/receiver/photos/",
        validators=image_validators,
        blank=True,
    )
    receiver_evidence_caption = models.CharField(max_length=255, blank=True)
    receiver_evidence_uploaded_at = models.DateTimeField(blank=True, null=True, editable=False)

    organization_branch_lookup = "picking__branch"

    class Meta:
        ordering = ["-picking__scheduled_date", "-pk"]

    @staticmethod
    def _file_name(value):
        return getattr(value, "name", "") or ""

    def _persisted_values(self):
        if not self.pk:
            return None
        return type(self).objects.filter(pk=self.pk).values(
            "sender_signature",
            "receiver_signature",
            "evidence_document",
            "evidence_photo",
            "sender_evidence_document",
            "sender_evidence_photo",
            "receiver_evidence_document",
            "receiver_evidence_photo",
        ).first()

    def clean(self):
        super().clean()
        persisted = self._persisted_values()
        sender_changed = bool(self.sender_name or self.sender_signature)
        receiver_changed = bool(self.receiver_name or self.receiver_signature)
        evidence_changed = any(
            (
                self.notes,
                self.evidence_document,
                self.evidence_photo,
                self.evidence_caption,
                self.sender_evidence_document,
                self.sender_evidence_photo,
                self.sender_evidence_caption,
                self.receiver_evidence_document,
                self.receiver_evidence_photo,
                self.receiver_evidence_caption,
            )
        )
        if persisted:
            if persisted["sender_signature"] and persisted["sender_signature"] != self._file_name(self.sender_signature):
                raise ValidationError({"sender_signature": "Sender signature cannot be modified after capture."})
            if persisted["receiver_signature"] and persisted["receiver_signature"] != self._file_name(self.receiver_signature):
                raise ValidationError({"receiver_signature": "Receiver signature cannot be modified after capture."})
        state = self.picking.status
        errors = {}
        if sender_changed and state not in {
            InventoryPicking.Status.CONFIRMED,
            InventoryPicking.Status.READY,
            InventoryPicking.Status.DONE,
        }:
            errors["sender_signature"] = "Sender signature requires a Waiting, Ready, or Done Picking."
        if receiver_changed and state != InventoryPicking.Status.DONE:
            errors["receiver_signature"] = "Receiver signature can only be captured after Picking validation."
        if evidence_changed and state not in {
            InventoryPicking.Status.READY,
            InventoryPicking.Status.DONE,
        }:
            errors["notes"] = "POD notes and evidence require a Ready or Done Picking."
        if (self.carrier_name or self.tracking_reference) and state not in {
            InventoryPicking.Status.READY,
            InventoryPicking.Status.DONE,
        }:
            errors["carrier_name"] = "Carrier details require a Ready or Done Picking."
        if self.dispatched_at and state not in {
            InventoryPicking.Status.READY,
            InventoryPicking.Status.DONE,
        }:
            errors["dispatched_at"] = "A shipment can only be dispatched from a Ready or Done Picking."
        if self.delivered_at and state != InventoryPicking.Status.DONE:
            errors["delivered_at"] = "Delivery time requires a Done Picking."
        if state == InventoryPicking.Status.CANCELLED and (sender_changed or receiver_changed or evidence_changed):
            errors["notes"] = "Cancelled Pickings cannot be updated through POD."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        persisted = self._persisted_values()
        now = timezone.now()
        if self.sender_signature and not (persisted and persisted["sender_signature"]):
            self.sender_signed_at = now
        if self.receiver_signature and not (persisted and persisted["receiver_signature"]):
            self.receiver_signed_at = now
        evidence_groups = (
            ("evidence_document", "evidence_photo", "evidence_uploaded_at"),
            ("sender_evidence_document", "sender_evidence_photo", "sender_evidence_uploaded_at"),
            ("receiver_evidence_document", "receiver_evidence_photo", "receiver_evidence_uploaded_at"),
        )
        for document_field, photo_field, timestamp_field in evidence_groups:
            changed = not persisted or any(
                persisted[field_name] != self._file_name(getattr(self, field_name))
                for field_name in (document_field, photo_field)
            )
            if changed:
                setattr(
                    self,
                    timestamp_field,
                    now if getattr(self, document_field) or getattr(self, photo_field) else None,
                )
        has_sender = bool(self.sender_signature)
        has_receiver = bool(self.receiver_signature)
        if has_sender and has_receiver:
            self.status = self.Status.COMPLETED
        elif has_sender:
            self.status = self.Status.PENDING_RECEIVER
        elif has_receiver:
            self.status = self.Status.PENDING_SENDER
        else:
            self.status = self.Status.PENDING_BOTH
        if self.sender_signature and not self.dispatched_at:
            self.dispatched_at = now
        if self.receiver_signature and not self.delivered_at:
            self.delivered_at = now
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Proof of Delivery records are part of the Picking audit trail.")

    def __str__(self):
        return f"POD · {self.picking} · {self.get_status_display()}"
