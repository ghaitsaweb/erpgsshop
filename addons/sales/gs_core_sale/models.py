from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.models import Company, Invoice, SaleOrder, TimeStampedModel, Warehouse
from modules.organization.models import Branch
from modules.inventory.models import InventoryPicking


class DirectSale(TimeStampedModel):
    """The module-owned execution envelope for an HMX-style Direct Sale.

    The commercial document remains the canonical ``core.SaleOrder``. This
    record owns the direct-sale-specific warehouse, fulfillment and invoice
    lifecycle so the standard quotation/order workflow stays reusable.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Confirmed"
        WAITING_STOCK = "waiting_stock", "Waiting Stock"
        INVOICE_POSTED = "invoice_posted", "Invoice Posted"
        DONE = "done", "Done"
        PAYMENT_PENDING = "payment_pending", "Payment Pending"
        CANCELLED = "cancelled", "Cancelled"
        FAILED = "failed", "Failed"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="direct_sales",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="direct_sales",
        blank=True,
        null=True,
    )
    sale_order = models.OneToOneField(
        SaleOrder,
        on_delete=models.PROTECT,
        related_name="direct_sale",
    )
    warehouse = models.ForeignKey(
        Warehouse,
        on_delete=models.PROTECT,
        related_name="direct_sales",
    )
    picking = models.OneToOneField(
        InventoryPicking,
        on_delete=models.PROTECT,
        related_name="direct_sale",
        blank=True,
        null=True,
    )
    invoice = models.OneToOneField(
        Invoice,
        on_delete=models.PROTECT,
        related_name="direct_sale",
        blank=True,
        null=True,
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    auto_done_do = models.BooleanField(
        default=True,
        help_text="Automatically reserve, validate, and complete the delivery when stock is available.",
    )
    confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)
    completed_at = models.DateTimeField(blank=True, null=True, editable=False)
    failure_message = models.TextField(blank=True, editable=False)

    organization_branch_lookup = "branch"

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["company", "branch", "status"], name="gs_ds_scope_status_idx"),
            models.Index(fields=["warehouse", "status"], name="gs_ds_warehouse_status_idx"),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.sale_order_id and self.sale_order.company_id != self.company_id:
            errors["sale_order"] = "Direct Sale and Sales Order must belong to the same company."
        if self.warehouse_id:
            if self.warehouse.company_id != self.company_id:
                errors["warehouse"] = "Warehouse must belong to the Direct Sale company."
            if self.warehouse.branch_id != self.branch_id:
                errors["branch"] = "Direct Sale branch must match its warehouse branch."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.warehouse_id:
            self.company_id = self.warehouse.company_id
            self.branch_id = self.warehouse.branch_id
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.sale_order.number} · Direct Sale"
