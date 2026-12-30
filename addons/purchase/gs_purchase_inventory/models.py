from django.conf import settings
from django.db import models

from core.models import PurchaseOrder, PurchaseOrderLine, TimeStampedModel
from modules.purchase.models import PurchaseQuotation, PurchaseQuotationLine, PurchaseRequest, PurchaseRequestLine


STOCK_CHECK_STATUS = (
    ("pending", "Pending Stock Check"),
    ("proceed", "Proceed"),
    ("review_required", "Review Required"),
    ("potential_overstock", "Potential Overstock"),
    ("failed", "Stock Check Failed"),
)


class PurchaseInventorySetting(TimeStampedModel):
    """Purchase-owned settings extending the HMX Purchase Inventory contract."""

    class FailurePolicy(models.TextChoices):
        BLOCK = "block", "Block Approval"
        EXCEPTION = "exception", "Allow With Exception"

    company = models.OneToOneField(
        "core.Company",
        on_delete=models.PROTECT,
        related_name="purchase_inventory_setting",
    )
    is_pr_stock_check_required = models.BooleanField(default=True)
    is_pr_stock_reason_required = models.BooleanField(default=True)
    pr_stock_check_failure_policy = models.CharField(
        max_length=16,
        choices=FailurePolicy.choices,
        default=FailurePolicy.BLOCK,
    )
    pr_overstock_threshold = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    is_po_stock_check_required = models.BooleanField(default=True)

    def __str__(self):
        return f"Purchase inventory settings · {self.company}"


class PurchaseRequestStockCheck(TimeStampedModel):
    """Immutable header for one PR stock-check run."""

    request = models.ForeignKey(
        PurchaseRequest,
        on_delete=models.PROTECT,
        related_name="purchase_inventory_stock_checks",
    )
    status = models.CharField(max_length=32, choices=STOCK_CHECK_STATUS, default="pending")
    checked_at = models.DateTimeField()
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="purchase_request_stock_checks",
        blank=True,
        null=True,
    )
    error_message = models.TextField(blank=True)
    is_final = models.BooleanField(default=False)

    class Meta:
        ordering = ["-checked_at", "-pk"]
        indexes = [
            models.Index(fields=["request", "-checked_at"], name="gs_pr_stock_check_recent"),
        ]

    @property
    def is_current(self):
        lines = list(self.request.lines.select_related("product", "destination_warehouse").all())
        snapshots = {row.request_line_id: row for row in self.lines.all()}
        eligible = [
            line
            for line in lines
            if line.product_id and line.product.product_type == "stockable"
        ]
        if len(eligible) != len(snapshots):
            return False
        return all(
            (snapshot := snapshots.get(line.pk)) is not None
            and snapshot.product_id == line.product_id
            and snapshot.warehouse_id == (line.destination_warehouse_id or self.request.destination_warehouse_id)
            and snapshot.requested_qty == line.quantity
            for line in eligible
        )

class PurchaseRequestStockCheckLine(TimeStampedModel):
    """Immutable PR line snapshot, mirroring purchaserequeststocksnapshot."""

    stock_check = models.ForeignKey(
        PurchaseRequestStockCheck,
        on_delete=models.PROTECT,
        related_name="lines",
    )
    request_line = models.ForeignKey(PurchaseRequestLine, on_delete=models.PROTECT)
    product = models.ForeignKey("core.Product", on_delete=models.PROTECT)
    warehouse = models.ForeignKey("core.Warehouse", on_delete=models.PROTECT)
    requested_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    on_hand = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    reserved = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    available = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    incoming = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    shortage = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    potential_excess = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    recommendation = models.CharField(max_length=32, choices=STOCK_CHECK_STATUS, default="pending")
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ["pk"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Purchase Request stock-check snapshots are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Purchase Request stock-check snapshots are immutable.")


class PurchaseOrderStockCheck(TimeStampedModel):
    """Header for the latest or historical PO stock-availability check."""

    order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.PROTECT,
        related_name="purchase_inventory_stock_checks",
    )
    checked_at = models.DateTimeField()
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="purchase_order_stock_checks",
        blank=True,
        null=True,
    )
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ["-checked_at", "-pk"]
        indexes = [
            models.Index(fields=["order", "-checked_at"], name="gs_po_stock_check_recent"),
        ]

    @property
    def is_current(self):
        lines = list(self.order.lines.select_related("product", "warehouse").all())
        snapshots = {row.order_line_id: row for row in self.lines.all()}
        if len(lines) != len(snapshots):
            return False
        return all(
            (snapshot := snapshots.get(line.pk)) is not None
            and snapshot.product_id == line.product_id
            and snapshot.warehouse_id == (line.warehouse_id or self.order.warehouse_id)
            and snapshot.requested_qty == line.quantity
            for line in lines
        )

class PurchaseOrderStockCheckLine(TimeStampedModel):
    """Immutable PO line availability result."""

    class AvailabilityStatus(models.TextChoices):
        PENDING = "pending", "Pending Stock Check"
        NOT_APPLICABLE = "not_applicable", "Not Applicable"
        NO_STOCK_DATA = "no_stock_data", "No Stock Data"
        PARTIALLY_AVAILABLE = "partially_available", "Partially Available"
        FULLY_AVAILABLE = "fully_available", "Fully Available"
        ERROR = "error", "Stock Check Failed"

    stock_check = models.ForeignKey(PurchaseOrderStockCheck, on_delete=models.PROTECT, related_name="lines")
    order_line = models.ForeignKey(PurchaseOrderLine, on_delete=models.PROTECT)
    product = models.ForeignKey("core.Product", on_delete=models.PROTECT)
    warehouse = models.ForeignKey("core.Warehouse", on_delete=models.PROTECT, blank=True, null=True)
    requested_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    on_hand = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    reserved = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    available = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    incoming = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    shortage = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    recommended_qty = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    availability_status = models.CharField(
        max_length=32,
        choices=AvailabilityStatus.choices,
        default=AvailabilityStatus.PENDING,
    )
    error_message = models.TextField(blank=True)
    overpurchase_warning = models.BooleanField(default=False)

    class Meta:
        ordering = ["pk"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Purchase Order stock-check results are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Purchase Order stock-check results are immutable.")


class PurchaseQuotationStockCheck(TimeStampedModel):
    """Header for RFQ stock availability, which is the local RFQ equivalent of HMX's PO model."""

    quotation = models.ForeignKey(
        PurchaseQuotation,
        on_delete=models.PROTECT,
        related_name="purchase_inventory_stock_checks",
    )
    checked_at = models.DateTimeField()
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="purchase_quotation_stock_checks",
        blank=True,
        null=True,
    )
    error_message = models.TextField(blank=True)

    class Meta:
        ordering = ["-checked_at", "-pk"]
        indexes = [
            models.Index(fields=["quotation", "-checked_at"], name="gs_rfq_stock_check_recent"),
        ]

    @property
    def is_current(self):
        lines = list(self.quotation.lines.select_related("product").all())
        snapshots = {row.quotation_line_id: row for row in self.lines.all()}
        if len(lines) != len(snapshots):
            return False
        return all(
            (snapshot := snapshots.get(line.pk)) is not None
            and snapshot.product_id == line.product_id
            and snapshot.warehouse_id == self.quotation.warehouse_id
            and snapshot.requested_qty == line.quantity
            for line in lines
        )


class PurchaseQuotationStockCheckLine(TimeStampedModel):
    """Immutable RFQ line availability result."""

    class AvailabilityStatus(models.TextChoices):
        PENDING = "pending", "Pending Stock Check"
        NOT_APPLICABLE = "not_applicable", "Not Applicable"
        NO_STOCK_DATA = "no_stock_data", "No Stock Data"
        PARTIALLY_AVAILABLE = "partially_available", "Partially Available"
        FULLY_AVAILABLE = "fully_available", "Fully Available"
        ERROR = "error", "Stock Check Failed"

    stock_check = models.ForeignKey(
        PurchaseQuotationStockCheck,
        on_delete=models.PROTECT,
        related_name="lines",
    )
    quotation_line = models.ForeignKey(PurchaseQuotationLine, on_delete=models.PROTECT)
    product = models.ForeignKey("core.Product", on_delete=models.PROTECT, blank=True, null=True)
    warehouse = models.ForeignKey("core.Warehouse", on_delete=models.PROTECT, blank=True, null=True)
    requested_qty = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    on_hand = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    reserved = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    available = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    incoming = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    shortage = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    recommended_qty = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    availability_status = models.CharField(
        max_length=32,
        choices=AvailabilityStatus.choices,
        default=AvailabilityStatus.PENDING,
    )
    error_message = models.TextField(blank=True)
    overpurchase_warning = models.BooleanField(default=False)

    class Meta:
        ordering = ["pk"]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Purchase Quotation stock-check results are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Purchase Quotation stock-check results are immutable.")
