"""GS Manufacturing domain models.

The models intentionally keep the historical ``gsshop_operations`` app
label so existing tables, content types, and migration history remain
stable while the implementation is owned by this add-on.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from core.models import Company, Contact, Employee, Product, StockMove, TimeStampedModel, Warehouse



class BillOfMaterial(TimeStampedModel):
    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        DEVELOPMENT = "development", "Development"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        ACTIVE = "active", "Active"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    class OperationExecutionMode(models.TextChoices):
        SEQUENTIAL = "sequential", "Sequential"
        PARALLEL = "parallel", "Parallel"
        ADAPTIVE = "adaptive", "Adaptive"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="bills_of_material")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=160, blank=True)
    version = models.CharField(max_length=40, default="1.0")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="boms")
    output_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=1)
    active = models.BooleanField(default=True)
    state = models.CharField(max_length=24, choices=State.choices, default=State.DRAFT, db_index=True)
    is_active_version = models.BooleanField(default=False, db_index=True)
    source_bom = models.ForeignKey("self", on_delete=models.SET_NULL, blank=True, null=True, related_name="revisions")
    effective_from = models.DateField(blank=True, null=True)
    effective_to = models.DateField(blank=True, null=True)
    operation_execution_mode = models.CharField(
        max_length=16,
        choices=OperationExecutionMode.choices,
        default=OperationExecutionMode.SEQUENTIAL,
    )
    yield_percent = models.DecimalField(max_digits=7, decimal_places=3, default=100)
    forecast_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_bom_code_per_company"),
            models.CheckConstraint(condition=models.Q(yield_percent__gt=0, yield_percent__lte=100), name="bom_yield_valid"),
        ]

    def __str__(self):
        return f"{self.code} - {self.product.name}"

    def clean(self):
        super().clean()
        if self.product_id and self.product.company_id != self.company_id:
            raise ValidationError({"product": "BOM output product must belong to the BOM company."})
        if self.output_quantity <= 0:
            raise ValidationError({"output_quantity": "BOM output quantity must be greater than zero."})
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError({"effective_to": "BOM effective end cannot be before its start."})


class ManufacturingWorkCenter(TimeStampedModel):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        RUNNING = "running", "Running"
        BLOCKED = "blocked", "Blocked"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_work_centers")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=160)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.AVAILABLE)
    capacity = models.DecimalField(max_digits=12, decimal_places=3, default=1)
    hourly_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_mfg_workcenter_code_per_company"),
            models.CheckConstraint(condition=models.Q(capacity__gt=0), name="mfg_workcenter_capacity_positive"),
            models.CheckConstraint(condition=models.Q(hourly_cost__gte=0), name="mfg_workcenter_cost_nonnegative"),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"


class ManufacturingOperation(TimeStampedModel):
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.CASCADE, related_name="operations")
    name = models.CharField(max_length=160)
    sequence = models.PositiveIntegerField(default=10)
    work_center = models.ForeignKey(
        ManufacturingWorkCenter,
        on_delete=models.PROTECT,
        related_name="manufacturing_operations",
        blank=True,
        null=True,
    )
    duration_minutes = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    setup_minutes = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["bom_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["bom", "sequence"], name="unique_mfg_operation_sequence"),
            models.CheckConstraint(condition=models.Q(duration_minutes__gte=0), name="mfg_operation_duration_nonnegative"),
            models.CheckConstraint(condition=models.Q(setup_minutes__gte=0), name="mfg_operation_setup_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if self.work_center_id and self.work_center.company_id != self.bom.company_id:
            raise ValidationError({"work_center": "Work center must belong to the BOM company."})

    def __str__(self):
        return f"{self.bom.code} / {self.sequence} - {self.name}"


class BillOfMaterialLine(TimeStampedModel):
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.CASCADE, related_name="components")
    component = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="used_in_boms")
    operation = models.ForeignKey(
        ManufacturingOperation,
        on_delete=models.SET_NULL,
        related_name="materials",
        blank=True,
        null=True,
    )
    parent = models.ForeignKey("self", on_delete=models.CASCADE, related_name="children", blank=True, null=True)
    alternative_group = models.CharField(max_length=64, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, blank=True, null=True)

    class Meta:
        app_label = "gsshop_operations"

    def __str__(self):
        return f"{self.bom.code} · {self.component.sku}"

    def clean(self):
        super().clean()
        errors = {}
        if self.component_id and self.component.company_id != self.bom.company_id:
            errors["component"] = "BOM component must belong to the BOM company."
        if self.operation_id and self.operation.bom_id != self.bom_id:
            errors["operation"] = "BOM operation must belong to the same BOM."
        if self.parent_id and self.parent.bom_id != self.bom_id:
            errors["parent"] = "BOM parent line must belong to the same BOM."
        if self.parent_id and self.parent_id == self.pk:
            errors["parent"] = "A BOM line cannot be its own parent."
        if self.warehouse_id and self.warehouse.company_id != self.bom.company_id:
            errors["warehouse"] = "Component warehouse must belong to the BOM company."
        if self.quantity <= 0:
            errors["quantity"] = "Component quantity must be greater than zero."
        if self.component_id and self.component_id == self.bom.product_id:
            errors["component"] = "A BOM cannot consume its own output product."
        if errors:
            raise ValidationError(errors)


class ManufacturingByproduct(TimeStampedModel):
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.CASCADE, related_name="byproducts")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_byproducts")
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    produced_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_byproduct",
        editable=False,
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, blank=True, null=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["bom_id", "pk"]
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_byproduct_quantity_positive")]

    def clean(self):
        super().clean()
        if self.product_id and self.product.company_id != self.bom.company_id:
            raise ValidationError({"product": "Byproduct must belong to the BOM company."})
        if self.warehouse_id and self.warehouse.company_id != self.bom.company_id:
            raise ValidationError({"warehouse": "Byproduct warehouse must belong to the BOM company."})


class ManufacturingOutput(TimeStampedModel):
    """Immutable output trace for every production posting, including partial runs."""

    class Kind(models.TextChoices):
        PRIMARY = "primary", "Primary Output"
        BYPRODUCT = "byproduct", "Byproduct"

    manufacturing_order = models.ForeignKey(
        "ManufacturingOrder",
        on_delete=models.PROTECT,
        related_name="output_history",
    )
    byproduct = models.ForeignKey(
        ManufacturingByproduct,
        on_delete=models.PROTECT,
        related_name="output_history",
        blank=True,
        null=True,
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_outputs")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="manufacturing_outputs")
    lot = models.ForeignKey(
        "gsshop_inventory.InventoryLotSerial",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_outputs",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.PRIMARY, db_index=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="manufacturing_output_history",
    )
    produced_at = models.DateTimeField(default=timezone.now, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="manufacturing_outputs",
    )

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["manufacturing_order_id", "produced_at", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_output_quantity_positive"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.product_id and self.product.company_id != self.manufacturing_order.company_id:
            errors["product"] = "Output product must belong to the manufacturing company."
        if self.warehouse_id and self.warehouse.company_id != self.manufacturing_order.company_id:
            errors["warehouse"] = "Output warehouse must belong to the manufacturing company."
        if self.kind == self.Kind.BYPRODUCT and not self.byproduct_id:
            errors["byproduct"] = "Byproduct output history requires a BOM byproduct."
        if self.kind == self.Kind.PRIMARY and self.byproduct_id:
            errors["byproduct"] = "Primary output history cannot reference a byproduct."
        if errors:
            raise ValidationError(errors)


class ManufacturingOrder(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        CONFIRMED = "confirmed", "Confirmed"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        IN_PROGRESS = "in_progress", "In Progress"
        PARTIAL = "partial", "Partially Done"
        DONE = "done", "Done"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_orders")
    number = models.CharField(max_length=40)
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.PROTECT, related_name="manufacturing_orders")
    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=1)
    actual_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    material_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="manufacturing_orders")
    planned_start = models.DateTimeField()
    planned_end = models.DateTimeField()
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT)
    priority = models.CharField(max_length=16, choices=[("low", "Low"), ("normal", "Normal"), ("high", "High")], default="normal")
    scheduling_status = models.CharField(max_length=24, blank=True, default="draft")
    bom_version = models.CharField(max_length=40, blank=True, editable=False)
    bom_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    produced_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    rejected_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    yield_percent = models.DecimalField(max_digits=7, decimal_places=3, default=100)
    notes = models.TextField(blank=True)
    responsible = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="manufacturing_orders")
    confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)
    started_at = models.DateTimeField(blank=True, null=True, editable=False)
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    closed_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancelled_at = models.DateTimeField(blank=True, null=True, editable=False)
    cancel_reason = models.TextField(blank=True)
    output_stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_output_order",
        editable=False,
    )
    output_lot = models.ForeignKey(
        "gsshop_inventory.InventoryLotSerial",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_output_orders",
    )

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-planned_start"]
        constraints = [models.UniqueConstraint(fields=["company", "number"], name="unique_manufacturing_number_per_company")]

    def __str__(self):
        return self.number

    def clean(self):
        super().clean()
        errors = {}
        if self.bom_id and self.bom.company_id != self.company_id:
            errors["bom"] = "BOM must belong to the manufacturing order company."
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Warehouse must belong to the manufacturing order company."
        if self.quantity <= 0:
            errors["quantity"] = "Manufacturing quantity must be greater than zero."
        if self.actual_quantity < 0:
            errors["actual_quantity"] = "Actual quantity cannot be negative."
        if self.produced_quantity < 0 or self.rejected_quantity < 0:
            errors["produced_quantity"] = "Produced and rejected quantities cannot be negative."
        if self.produced_quantity + self.rejected_quantity > self.quantity:
            errors["produced_quantity"] = "Produced plus rejected quantity cannot exceed planned quantity."
        if self.planned_end < self.planned_start:
            errors["planned_end"] = "Planned end must be on or after planned start."
        if errors:
            raise ValidationError(errors)


class ManufacturingOrderMaterial(TimeStampedModel):
    """Immutable-at-production component snapshot for one Manufacturing Order."""

    manufacturing_order = models.ForeignKey(
        ManufacturingOrder,
        on_delete=models.CASCADE,
        related_name="materials",
    )
    bom_line = models.ForeignKey(
        BillOfMaterialLine,
        on_delete=models.PROTECT,
        related_name="manufacturing_materials",
    )
    component = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="manufacturing_order_materials",
    )
    required_quantity = models.DecimalField(max_digits=18, decimal_places=3)
    consumed_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    reserved_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    reservation_status = models.CharField(max_length=24, default="waiting", db_index=True)
    reservation = models.OneToOneField(
        "gsshop_inventory.InventoryReservation",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_material",
        editable=False,
    )
    lot = models.ForeignKey(
        "gsshop_inventory.InventoryLotSerial",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_materials",
    )
    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_material",
        editable=False,
    )

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["manufacturing_order_id", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["manufacturing_order", "bom_line"],
                name="unique_manufacturing_material_bom_line",
            ),
            models.CheckConstraint(
                condition=models.Q(required_quantity__gt=0),
                name="manufacturing_material_required_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(consumed_quantity__gte=0),
                name="manufacturing_material_consumed_nonnegative",
            ),
        ]

    def __str__(self):
        return f"{self.manufacturing_order.number} · {self.component.sku}"


class ManufacturingMaterialConsumption(TimeStampedModel):
    material = models.ForeignKey(ManufacturingOrderMaterial, on_delete=models.PROTECT, related_name="consumption_history")
    reservation = models.ForeignKey(
        "gsshop_inventory.InventoryReservation",
        on_delete=models.PROTECT,
        related_name="manufacturing_consumptions",
    )
    stock_move = models.ForeignKey(StockMove, on_delete=models.PROTECT, related_name="manufacturing_consumptions")
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    consumed_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["material_id", "consumed_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["reservation", "stock_move"], name="unique_mfg_consumption_move"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_consumption_quantity_positive"),
        ]


class ManufacturingScrap(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_scrap")
    manufacturing_order = models.ForeignKey(ManufacturingOrder, on_delete=models.PROTECT, related_name="scrap_lines")
    job_order = models.ForeignKey("ManufacturingJobOrder", on_delete=models.PROTECT, related_name="scrap_lines", blank=True, null=True)
    material = models.ForeignKey(ManufacturingOrderMaterial, on_delete=models.PROTECT, related_name="scrap_lines", blank=True, null=True)
    quality_inspection = models.ForeignKey(
        "QualityInspection",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="manufacturing_scrap_records",
    )
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_scrap")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="manufacturing_scrap")
    lot = models.ForeignKey(
        "gsshop_inventory.InventoryLotSerial",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_scrap",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    reason = models.CharField(max_length=160)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    stock_move = models.OneToOneField(StockMove, on_delete=models.PROTECT, blank=True, null=True, related_name="manufacturing_scrap", editable=False)
    reversal_stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_scrap_reversal",
        editable=False,
    )
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="posted_manufacturing_scrap")
    posted_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-created_at", "-pk"]
        constraints = [models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_scrap_quantity_positive")]

    def clean(self):
        super().clean()
        if self.product_id and self.product.company_id != self.company_id:
            raise ValidationError({"product": "Scrap product must belong to the manufacturing company."})
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            raise ValidationError({"warehouse": "Scrap warehouse must belong to the manufacturing company."})
        if self.quality_inspection_id and (
            self.quality_inspection.company_id != self.company_id
            or self.quality_inspection.product_id != self.product_id
        ):
            raise ValidationError({"quality_inspection": "Quality inspection must match the scrap company and product."})


class ManufacturingUnbuildOrder(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Confirmed"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        REVERSED = "reversed", "Reversed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_unbuild_orders")
    number = models.CharField(max_length=40)
    source_manufacturing_order = models.ForeignKey(ManufacturingOrder, on_delete=models.PROTECT, related_name="unbuild_orders", blank=True, null=True)
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.PROTECT, related_name="unbuild_orders")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_unbuild_orders")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="manufacturing_unbuild_orders")
    quality_inspection = models.ForeignKey(
        "QualityInspection",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="manufacturing_unbuild_orders",
    )
    lot = models.ForeignKey(
        "gsshop_inventory.InventoryLotSerial",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_unbuild_orders",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    actual_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    responsible = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="responsible_manufacturing_unbuild_orders")
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    reversed_at = models.DateTimeField(blank=True, null=True, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="unique_mfg_unbuild_number_per_company"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_unbuild_quantity_positive"),
        ]


class ManufacturingUnbuildMove(TimeStampedModel):
    """Immutable stock evidence for an unbuild recovery or finished-good reversal."""

    class Kind(models.TextChoices):
        FINISHED_REVERSAL = "finished_reversal", "Finished Product Reversal"
        COMPONENT_RECOVERY = "component_recovery", "Component Recovery"

    unbuild_order = models.ForeignKey(
        ManufacturingUnbuildOrder,
        on_delete=models.PROTECT,
        related_name="stock_evidence",
    )
    kind = models.CharField(max_length=24, choices=Kind.choices)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_unbuild_moves")
    lot = models.ForeignKey(
        "gsshop_inventory.InventoryLotSerial",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_unbuild_moves",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        related_name="manufacturing_unbuild_move",
    )
    reversal_of = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="reversal_moves",
    )

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["unbuild_order_id", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_unbuild_move_quantity_positive"),
        ]


class ManufacturingReworkOrder(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_rework_orders")
    number = models.CharField(max_length=40)
    source_manufacturing_order = models.ForeignKey(ManufacturingOrder, on_delete=models.PROTECT, related_name="rework_orders")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="manufacturing_rework_orders")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_rework_orders")
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    actual_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    input_stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_rework_input",
        editable=False,
    )
    output_stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_rework_output",
        editable=False,
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    reason = models.TextField()
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="unique_mfg_rework_number_per_company"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_rework_quantity_positive"),
        ]


class ManufacturingReworkMaterial(TimeStampedModel):
    """Material consumed by a rework order, kept separate from the source MO snapshot."""

    rework_order = models.ForeignKey(
        ManufacturingReworkOrder,
        on_delete=models.CASCADE,
        related_name="materials",
    )
    component = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_rework_materials")
    required_quantity = models.DecimalField(max_digits=18, decimal_places=3)
    consumed_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    unit_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    reservation = models.OneToOneField(
        "gsshop_inventory.InventoryReservation",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_rework_material",
        editable=False,
    )
    stock_move = models.OneToOneField(
        StockMove,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_rework_material",
        editable=False,
    )

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["rework_order_id", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["rework_order", "component"], name="unique_mfg_rework_material"),
            models.CheckConstraint(condition=models.Q(required_quantity__gt=0), name="mfg_rework_material_required_positive"),
        ]


class ManufacturingJobOrder(TimeStampedModel):
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        READY = "ready", "Ready"
        IN_PROGRESS = "in_progress", "In Progress"
        PAUSED = "paused", "Paused"
        PARTIAL = "partial", "Partially Done"
        DONE = "done", "Done"
        BLOCKED = "blocked", "Blocked"
        CANCELLED = "cancelled", "Cancelled"

    manufacturing_order = models.ForeignKey(ManufacturingOrder, on_delete=models.CASCADE, related_name="job_orders")
    operation = models.ForeignKey(ManufacturingOperation, on_delete=models.PROTECT, related_name="job_orders")
    name = models.CharField(max_length=80)
    sequence = models.PositiveIntegerField(default=10)
    work_center = models.ForeignKey(ManufacturingWorkCenter, on_delete=models.PROTECT, related_name="job_orders", blank=True, null=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PLANNED, db_index=True)
    planned_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    produced_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    rejected_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    duration_minutes = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    actual_duration_minutes = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="manufacturing_job_orders")
    started_at = models.DateTimeField(blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["manufacturing_order_id", "sequence", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["manufacturing_order", "sequence"], name="unique_mfg_job_order_sequence"),
            models.CheckConstraint(condition=models.Q(planned_quantity__gte=0), name="mfg_job_planned_nonnegative"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.operation_id and self.operation.bom_id != self.manufacturing_order.bom_id:
            errors["operation"] = "Job Order operation must belong to the Manufacturing Order BOM."
        if self.work_center_id and self.work_center.company_id != self.manufacturing_order.company_id:
            errors["work_center"] = "Job Order work center must belong to the Manufacturing Order company."
        if self.produced_quantity < 0 or self.rejected_quantity < 0:
            errors["produced_quantity"] = "Produced and rejected quantities cannot be negative."
        if self.produced_quantity + self.rejected_quantity > self.planned_quantity:
            errors["produced_quantity"] = "Produced plus rejected quantity cannot exceed planned quantity."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class ManufacturingRecord(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING_APPROVAL = "waiting_approval", "Waiting for Approval"
        CONFIRMED = "confirmed", "Confirmed"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    job_order = models.ForeignKey(ManufacturingJobOrder, on_delete=models.CASCADE, related_name="records")
    name = models.CharField(max_length=80)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.DRAFT, db_index=True)
    processed_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    rejected_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    quality_checks = models.JSONField(default=list, blank=True)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="manufacturing_records")
    confirmed_at = models.DateTimeField(blank=True, null=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["job_order", "name"], name="unique_mfg_record_name_per_job_order"),
            models.CheckConstraint(condition=models.Q(processed_quantity__gte=0), name="mfg_record_processed_nonnegative"),
            models.CheckConstraint(condition=models.Q(rejected_quantity__gte=0), name="mfg_record_rejected_nonnegative"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.processed_quantity < 0 or self.rejected_quantity < 0:
            errors["processed_quantity"] = "Processed and rejected quantities cannot be negative."
        if self.job_order_id and self.processed_quantity + self.rejected_quantity > self.job_order.planned_quantity:
            errors["processed_quantity"] = "Processed plus rejected quantity cannot exceed the Job Order quantity."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.name


class ManufacturingWorkCenterGroup(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_work_center_groups")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=160)
    work_centers = models.ManyToManyField(ManufacturingWorkCenter, related_name="groups", blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["code"]
        constraints = [models.UniqueConstraint(fields=["company", "code"], name="unique_mfg_workcenter_group_code")]

    def __str__(self):
        return f"{self.code} - {self.name}"


class ManufacturingLabor(TimeStampedModel):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_labor")
    employee = models.ForeignKey(Employee, on_delete=models.SET_NULL, blank=True, null=True, related_name="manufacturing_labor_profiles")
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=160)
    work_center = models.ForeignKey(ManufacturingWorkCenter, on_delete=models.PROTECT, blank=True, null=True, related_name="labor_profiles")
    hourly_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["company", "code"], name="unique_mfg_labor_code"),
            models.CheckConstraint(condition=models.Q(hourly_cost__gte=0), name="mfg_labor_cost_nonnegative"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.employee_id and self.employee.company_id != self.company_id:
            errors["employee"] = "Manufacturing labor employee must belong to the same company."
        if self.work_center_id and self.work_center.company_id != self.company_id:
            errors["work_center"] = "Manufacturing labor work center must belong to the same company."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.code} - {self.name}"


class ManufacturingWorkCenterSchedule(TimeStampedModel):
    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        CONFIRMED = "confirmed", "Confirmed"
        IN_PROGRESS = "in_progress", "In Progress"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_work_center_schedules")
    work_center = models.ForeignKey(ManufacturingWorkCenter, on_delete=models.PROTECT, related_name="schedules")
    job_order = models.ForeignKey("ManufacturingJobOrder", on_delete=models.PROTECT, related_name="work_center_schedules", blank=True, null=True)
    planned_start = models.DateTimeField()
    planned_end = models.DateTimeField()
    actual_start = models.DateTimeField(blank=True, null=True)
    actual_end = models.DateTimeField(blank=True, null=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PLANNED, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["planned_start", "pk"]

    def clean(self):
        super().clean()
        errors = {}
        if self.work_center_id and self.work_center.company_id != self.company_id:
            errors["work_center"] = "Schedule work center must belong to the selected company."
        if self.job_order_id and self.job_order.manufacturing_order.company_id != self.company_id:
            errors["job_order"] = "Schedule Job Order must belong to the selected company."
        if self.planned_end < self.planned_start:
            errors["planned_end"] = "Schedule end must be on or after its start."
        if errors:
            raise ValidationError(errors)


class ManufacturingPlan(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        RUNNING = "running", "Running"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_plans")
    number = models.CharField(max_length=40)
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="manufacturing_plans")
    horizon_start = models.DateField()
    horizon_end = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    generated_at = models.DateTimeField(blank=True, null=True, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-horizon_start", "-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["company", "number"], name="unique_mfg_plan_number")]

    def clean(self):
        super().clean()
        errors = {}
        if self.warehouse_id and self.warehouse.company_id != self.company_id:
            errors["warehouse"] = "Manufacturing Plan warehouse must belong to the selected company."
        if self.horizon_end < self.horizon_start:
            errors["horizon_end"] = "Manufacturing Plan horizon end must be on or after its start."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.number


class ManufacturingPlanLine(TimeStampedModel):
    class Status(models.TextChoices):
        COVERED = "covered", "Covered"
        SHORTAGE = "shortage", "Shortage"
        PLANNED = "planned", "Planned"

    plan = models.ForeignKey(ManufacturingPlan, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_plan_lines")
    bom = models.ForeignKey(BillOfMaterial, on_delete=models.PROTECT, blank=True, null=True, related_name="manufacturing_plan_lines")
    due_date = models.DateField()
    demand_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    demand_source = models.CharField(max_length=16, choices=[("manual", "Manual"), ("sales", "Sales")], default="manual")
    source_reference = models.CharField(max_length=80, blank=True)
    on_hand_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    scheduled_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    shortage_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    suggested_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    manufacturing_order = models.ForeignKey(ManufacturingOrder, on_delete=models.SET_NULL, blank=True, null=True, related_name="planning_lines")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PLANNED, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["due_date", "product__name", "pk"]
        constraints = [models.CheckConstraint(condition=models.Q(demand_quantity__gte=0), name="mfg_plan_demand_nonnegative")]

    def clean(self):
        super().clean()
        errors = {}
        if self.product_id and self.product.company_id != self.plan.company_id:
            errors["product"] = "Planning product must belong to the selected company."
        if self.bom_id and (self.bom.company_id != self.plan.company_id or self.bom.product_id != self.product_id):
            errors["bom"] = "Planning BOM must match the plan company and product."
        if errors:
            raise ValidationError(errors)


class ManufacturingMasterSchedule(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        CLOSED = "closed", "Closed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_master_schedules")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="manufacturing_master_schedules")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="manufacturing_master_schedules")
    schedule_date = models.DateField()
    planned_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    produced_quantity = models.DecimalField(max_digits=18, decimal_places=3, default=0, editable=False)
    manufacturing_order = models.ForeignKey(
        ManufacturingOrder,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="master_schedule_lines",
        editable=False,
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["schedule_date", "product__name", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "product", "warehouse", "schedule_date"], name="unique_mfg_master_schedule_day"),
            models.CheckConstraint(condition=models.Q(planned_quantity__gte=0), name="mfg_master_schedule_nonnegative"),
        ]


class ManufacturingCostActualization(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        REVERSED = "reversed", "Reversed"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_cost_actualizations")
    number = models.CharField(max_length=40)
    manufacturing_order = models.OneToOneField(ManufacturingOrder, on_delete=models.PROTECT, related_name="cost_actualization")
    material_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    labor_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    overhead_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_cost = models.DecimalField(max_digits=18, decimal_places=2, default=0, editable=False)
    journal_entry = models.OneToOneField(
        "gsshop_finance.JournalEntry",
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name="manufacturing_cost_actualization",
        editable=False,
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, blank=True, null=True, related_name="posted_manufacturing_cost_actualizations")
    posted_at = models.DateTimeField(blank=True, null=True, editable=False)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="unique_mfg_cost_actualization_number"),
            models.CheckConstraint(condition=models.Q(overhead_cost__gte=0), name="mfg_actualization_overhead_nonnegative"),
        ]

    def clean(self):
        super().clean()
        if self.manufacturing_order_id and self.manufacturing_order.company_id != self.company_id:
            raise ValidationError({"manufacturing_order": "Cost Actualization MO must belong to the selected company."})


class ManufacturingJobOrderSplit(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="manufacturing_job_order_splits")
    number = models.CharField(max_length=40)
    source_job_order = models.ForeignKey(ManufacturingJobOrder, on_delete=models.PROTECT, related_name="splits")
    resulting_job_order = models.ForeignKey(ManufacturingJobOrder, on_delete=models.PROTECT, blank=True, null=True, related_name="split_from_documents")
    quantity = models.DecimalField(max_digits=18, decimal_places=3)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        app_label = "gsshop_operations"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="unique_mfg_job_split_number"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="mfg_job_split_quantity_positive"),
        ]

    def clean(self):
        super().clean()
        if self.source_job_order_id and self.source_job_order.manufacturing_order.company_id != self.company_id:
            raise ValidationError({"source_job_order": "Split Job Order must belong to the selected company."})



