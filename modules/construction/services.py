"""Transactional Construction document services.

The functions in this module keep queries independent of recordset size where
possible and centralise the cross-module effects used by document workflows.
"""

from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal
import hashlib
from io import StringIO
import json
import mimetypes
from pathlib import Path
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q, Sum
from django.utils import timezone

from core.models import Invoice, InvoiceLine, Product, StockMove, Warehouse
from modules.finance.models import JournalEntry, JournalLine
from modules.inventory.services import apply_stock_moves_to_balances
from modules.purchase.models import PurchaseRequest, PurchaseRequestLine
from modules.operations.models import ConstructionProject

from .models import (
    ConstructionAccountingPosting,
    ApprovalStatus,
    ConstructionBOQ,
    ConstructionBOQCostLine,
    ConstructionBOQImportLog,
    ConstructionBOQItem,
    ConstructionBOQTemplate,
    ConstructionBudgetChangeRequest,
    ConstructionContract,
    ConstructionContractDPLine,
    ConstructionCostSheet,
    ConstructionCostSheetAttachment,
    ConstructionCostSheetItem,
    ConstructionCostSheetResource,
    ConstructionGenerateJobOrderReceipt,
    ConstructionInventoryTransfer,
    ConstructionInventoryTransferLine,
    ConstructionJobOrder,
    ConstructionLabourCostRate,
    ConstructionUPA,
    ConstructionUPAAttachment,
    ConstructionUPALine,
    ConstructionMaterialDemand,
    ConstructionMaterialDemandLine,
    ConstructionOpeningBalance,
    ConstructionOpeningBalanceImport,
    ConstructionProgressiveClaim,
    ConstructionProgressiveClaimCumulative,
    ConstructionProgressiveClaimLine,
    ConstructionProgressLog,
    ConstructionProjectAccountSnapshotLine,
    ConstructionProjectAccountSettings,
    ConstructionQuantitySurvey,
    ConstructionQuantitySurveyJOSource,
    ConstructionQuantitySurveyJOSourceEvidence,
    ConstructionQuantitySurveyJOSourceReview,
    ConstructionQuantitySurveyLine,
    ConstructionResourceActualization,
    ConstructionResourceActualizationLine,
    ConstructionTimesheet,
    construction_upa_generator_write_scope,
    construction_upa_lifecycle_write_scope,
    construction_qs_source_review_write_scope,
)


ZERO = Decimal("0")
HUNDRED = Decimal("100")
ORM_CHUNK_SIZE = 500
MAX_QS_REVIEW_EVIDENCE_BYTES = 5 * 1024 * 1024
MAX_CONSTRUCTION_PROGRESS_EVIDENCE_BYTES = 5 * 1024 * 1024
CONSTRUCTION_LABOUR_UOM = "Hour"
CONSTRUCTION_PROGRESS_EVIDENCE_EXTENSIONS = {".pdf", ".xlsx", ".jpg", ".jpeg", ".png"}
CONSTRUCTION_ATTACHMENT_INDEX_PAGE_SIZE = 24
CONSTRUCTION_ATTACHMENT_IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".svg", ".tif", ".tiff", ".ico", ".heic",
}
CONSTRUCTION_ATTACHMENT_SPREADSHEET_EXTENSIONS = {".xls", ".xlsx"}
CONSTRUCTION_ATTACHMENT_DOCUMENT_EXTENSIONS = {".doc", ".docx", ".ppt", ".pptx", ".txt"}


def _apply_labour_line_contract(line):
    """Apply HMX's detailed labour planning contract to a resource line.

    Legacy/manual labour rows remain readable. Once any planning field is
    supplied, all planning inputs become mandatory and quantity is derived
    from days × manpower × hours/day, capped at a 24-hour shift.
    """
    if getattr(line, "cost_category", None) != "labour" or getattr(line, "input_type", None) in {"manual", "lump_sum"}:
        return False
    unit_changed = getattr(line, "unit", "") != CONSTRUCTION_LABOUR_UOM
    line.unit = CONSTRUCTION_LABOUR_UOM
    effective_days = int(getattr(line, "effective_days", 0) or 0)
    planned_manpower = int(getattr(line, "planned_manpower", 0) or 0)
    hours_per_day = Decimal(getattr(line, "labour_hours_per_day", 0) or 0)
    planning_present = effective_days or hours_per_day or getattr(line, "shift_master_id", None) or getattr(line, "pm_type", None)
    if not planning_present:
        return unit_changed
    errors = {}
    if effective_days <= 0:
        errors["effective_days"] = "Effective Days must be greater than zero for detailed labour planning."
    if planned_manpower < 1:
        errors["planned_manpower"] = "Planned Manpower must be at least one."
    if hours_per_day <= 0:
        errors["labour_hours_per_day"] = "Labour Hours per Day must be greater than zero."
    if hours_per_day > 24:
        errors["labour_hours_per_day"] = "Labour Hours per Day cannot exceed 24."
    if errors:
        raise ValidationError(errors)
    line.quantity = Decimal(effective_days) * Decimal(planned_manpower) * hours_per_day
    return True


def _adjust(base, adjustment_type, value, *, add=True):
    value = value or ZERO
    adjustment = base * value / HUNDRED if adjustment_type == "percent" else value
    return base + adjustment if add else base - adjustment


@transaction.atomic
def recalculate_boq(boq_id):
    boq = ConstructionBOQ.objects.select_for_update().get(pk=boq_id)
    items = list(
        ConstructionBOQItem.objects.filter(boq_id=boq_id)
        .order_by("sequence", "id")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    cost_lines = list(
        ConstructionBOQCostLine.objects.filter(boq_item__boq_id=boq_id)
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )

    costs_by_item = defaultdict(Decimal)
    changed_cost_lines = []
    for line in cost_lines:
        planning_changed = _apply_labour_line_contract(line)
        amount = (line.quantity or ZERO) * (line.unit_rate or ZERO)
        revenue = _adjust(amount, line.markup_type, line.markup_value, add=True)
        revenue = _adjust(revenue, line.discount_type, line.discount_value, add=False)
        revenue_with_tax = revenue + (revenue * (line.tax_percent or ZERO) / HUNDRED)
        costs_by_item[line.boq_item_id] += amount
        if planning_changed or line.amount != amount or line.revenue_including_tax != revenue_with_tax:
            line.amount = amount
            line.revenue_including_tax = revenue_with_tax
            changed_cost_lines.append(line)
    if changed_cost_lines:
        ConstructionBOQCostLine.objects.bulk_update(
            changed_cost_lines,
            ["quantity", "unit", "amount", "revenue_including_tax", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )

    changed_items = []
    total_cost = total_revenue = ZERO
    for item in items:
        base = (item.quantity or ZERO) * (item.unit_price or ZERO)
        cost = costs_by_item[item.pk] or ((item.quantity or ZERO) * (item.budget_cost or ZERO))
        revenue = _adjust(base, item.commercial_markup_type, item.commercial_markup_value, add=True)
        revenue = _adjust(revenue, item.commercial_discount_type, item.commercial_discount_value, add=False)
        revenue_with_tax = revenue + (revenue * (item.commercial_tax_percent or ZERO) / HUNDRED)
        item_cost = cost
        if item.budget_cost != item_cost or item.commercial_revenue != revenue_with_tax:
            item.budget_cost = item_cost
            item.commercial_revenue = revenue_with_tax
            changed_items.append(item)
        total_cost += item_cost
        total_revenue += revenue
    if changed_items:
        ConstructionBOQItem.objects.bulk_update(
            changed_items,
            ["budget_cost", "commercial_revenue", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )

    total_revenue = _adjust(total_revenue, boq.global_markup_type, boq.global_markup_value, add=True)
    total_revenue = _adjust(total_revenue, boq.global_discount_type, boq.global_discount_value, add=False)
    tax = total_revenue * (boq.global_tax_percent or ZERO) / HUNDRED
    boq.total_cost = total_cost
    boq.total_revenue_before_tax = total_revenue
    boq.total_tax_amount = tax
    boq.total_revenue_including_tax = total_revenue + tax
    boq.total_margin = total_revenue - total_cost
    boq.save(update_fields=[
        "total_cost", "total_revenue_before_tax", "total_tax_amount",
        "total_revenue_including_tax", "total_margin", "updated_at",
    ])
    return boq


@transaction.atomic
def apply_boq_template(boq_id, template_id, user=None):
    boq = ConstructionBOQ.objects.select_for_update().get(pk=boq_id)
    template = ConstructionBOQTemplate.objects.get(pk=template_id, company_id=boq.project.company_id)
    template_items = list(
        template.items.select_related("product_group", "product")
        .order_by("sequence", "id")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    template_costs = list(
        ConstructionBOQCostLine.objects.none()
    )
    from .models import ConstructionBOQTemplateCostLine
    template_costs = list(
        ConstructionBOQTemplateCostLine.objects.filter(template_item__template=template)
        .order_by("sequence", "id")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )

    item_map = {}
    created_items = []
    for source in template_items:
        item = ConstructionBOQItem(
            boq=boq,
            sequence=source.sequence,
            wbs_code=source.code,
            level=source.level,
            is_leaf_node=source.is_leaf_node,
            is_direct_amount=source.is_direct_amount,
            direct_amount_info=source.direct_amount_info,
            product_group=source.product_group,
            product=source.product,
            description=source.name or source.description,
            unit=source.unit,
            quantity=source.quantity,
            unit_price=source.unit_cost,
            budget_cost=source.unit_cost,
        )
        created_items.append(item)
    ConstructionBOQItem.objects.bulk_create(created_items, batch_size=ORM_CHUNK_SIZE)
    for source, created in zip(template_items, created_items):
        item_map[source.pk] = created
    hierarchy_updates = []
    for source in template_items:
        if source.parent_item_id:
            created = item_map[source.pk]
            created.parent_item = item_map[source.parent_item_id]
            hierarchy_updates.append(created)
    if hierarchy_updates:
        ConstructionBOQItem.objects.bulk_update(hierarchy_updates, ["parent_item"], batch_size=ORM_CHUNK_SIZE)

    ConstructionBOQCostLine.objects.bulk_create([
        ConstructionBOQCostLine(
            boq_item=item_map[source.template_item_id], sequence=source.sequence,
            input_type=source.input_type, cost_category=source.cost_category,
            product_id=source.product_id, job_position_id=source.job_position_id,
            vendor_id=source.vendor_id, work_package_id=source.work_package_id,
            description=source.description, ownership=source.ownership,
            pm_type=source.pm_type, shift_master_id=source.shift_master_id,
            effective_days=source.effective_days, planned_manpower=source.planned_manpower,
            labour_hours_per_day=source.labour_hours_per_day,
            quantity=source.quantity, unit=source.unit, unit_rate=source.unit_rate,
            amount=source.amount, notes=source.notes,
        )
        for source in template_costs
    ], batch_size=ORM_CHUNK_SIZE)
    boq.template = template
    boq.template_loaded_at = timezone.now()
    boq.template_loaded_by = user
    boq.save(update_fields=["template", "template_loaded_at", "template_loaded_by", "updated_at"])
    return recalculate_boq(boq.pk)


@transaction.atomic
def amend_construction_boq(boq_id, user=None, reason=""):
    """Create the next Draft BOQ revision with the complete WBS/resource copy.

    This is the modular equivalent of HMX's BOQAmendmentWizard. The source
    revision is superseded before the copy is made, and hierarchy references
    are remapped in one bounded pass so the active-revision invariant is never
    temporarily violated.
    """
    source = ConstructionBOQ.objects.select_for_update().get(pk=boq_id)
    if source.status in {ConstructionBOQ.Status.SUPERSEDED, ConstructionBOQ.Status.CANCELLED}:
        raise ValidationError("Only an active BOQ revision can be amended.")

    existing = (
        ConstructionBOQ.objects.select_for_update()
        .filter(project_id=source.project_id)
        .exclude(pk=source.pk)
        .exclude(status__in=[ConstructionBOQ.Status.SUPERSEDED, ConstructionBOQ.Status.CANCELLED])
        .order_by("-revision", "-pk")
        .first()
    )
    if existing:
        if source.status != ConstructionBOQ.Status.SUPERSEDED:
            source.status = ConstructionBOQ.Status.SUPERSEDED
            source.save(update_fields=["status", "updated_at"])
        return existing

    source.status = ConstructionBOQ.Status.SUPERSEDED
    history = list(source.revision_history or [])
    history.append({
        "action": "amended",
        "reason": (reason or "").strip(),
        "actor_id": getattr(user, "pk", None),
        "at": timezone.now().isoformat(),
    })
    source.revision_history = history
    source.save(update_fields=["status", "revision_history", "updated_at"])

    new_boq = ConstructionBOQ.objects.create(
        project=source.project,
        contract=source.contract,
        number=source.number,
        title=source.title,
        revision=source.revision + 1,
        boq_date=timezone.localdate(),
        status=ConstructionBOQ.Status.DRAFT,
        notes=source.notes,
        use_quantity_surveying=source.use_quantity_surveying,
        template=source.template,
        internal_notes=source.internal_notes,
        global_markup_type=source.global_markup_type,
        global_markup_value=source.global_markup_value,
        global_discount_type=source.global_discount_type,
        global_discount_value=source.global_discount_value,
        global_tax_percent=source.global_tax_percent,
        revision_history=[{"source_boq_id": source.pk, "reason": (reason or "").strip()}],
    )

    source_items = list(
        ConstructionBOQItem.objects.filter(boq_id=source.pk)
        .select_related("work_package", "product_group", "product")
        .order_by("level", "sequence", "pk")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    item_map = {}
    new_items = []
    for item in source_items:
        new_items.append(ConstructionBOQItem(
            boq=new_boq,
            sequence=item.sequence,
            wbs_code=item.wbs_code,
            level=item.level,
            is_leaf_node=item.is_leaf_node,
            is_direct_amount=item.is_direct_amount,
            direct_amount_info=item.direct_amount_info,
            work_package=item.work_package,
            product_group=item.product_group,
            product=item.product,
            description=item.description,
            unit=item.unit,
            quantity=item.quantity,
            unit_price=item.unit_price,
            budget_cost=item.budget_cost,
            actual_quantity=0,
            physical_progress=0,
            commercial_markup_type=item.commercial_markup_type,
            commercial_markup_value=item.commercial_markup_value,
            commercial_discount_type=item.commercial_discount_type,
            commercial_discount_value=item.commercial_discount_value,
            commercial_tax_percent=item.commercial_tax_percent,
        ))
    if new_items:
        ConstructionBOQItem.objects.bulk_create(new_items, batch_size=ORM_CHUNK_SIZE)
        item_map = {source_item.pk: new_item for source_item, new_item in zip(source_items, new_items)}
        hierarchy_updates = []
        for source_item, new_item in zip(source_items, new_items):
            if source_item.parent_item_id:
                new_item.parent_item_id = item_map[source_item.parent_item_id].pk
                hierarchy_updates.append(new_item)
        if hierarchy_updates:
            ConstructionBOQItem.objects.bulk_update(
                hierarchy_updates, ["parent_item", "updated_at"], batch_size=ORM_CHUNK_SIZE
            )

    source_costs = list(
        ConstructionBOQCostLine.objects.filter(boq_item__boq_id=source.pk)
        .select_related("product", "job_position", "vendor", "work_package", "shift_master")
        .order_by("boq_item_id", "sequence", "pk")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    if source_costs:
        ConstructionBOQCostLine.objects.bulk_create([
            ConstructionBOQCostLine(
                boq_item=item_map[line.boq_item_id],
                sequence=line.sequence,
                input_type=line.input_type,
                cost_category=line.cost_category,
                product=line.product,
                job_position=line.job_position,
                vendor=line.vendor,
                work_package=line.work_package,
                description=line.description,
                ownership=line.ownership,
                pm_type=line.pm_type,
                shift_master=line.shift_master,
                effective_days=line.effective_days,
                planned_manpower=line.planned_manpower,
                labour_hours_per_day=line.labour_hours_per_day,
                quantity=line.quantity,
                unit=line.unit,
                unit_rate=line.unit_rate,
                markup_type=line.markup_type,
                markup_value=line.markup_value,
                discount_type=line.discount_type,
                discount_value=line.discount_value,
                tax_percent=line.tax_percent,
                notes=line.notes,
            )
            for line in source_costs
        ], batch_size=ORM_CHUNK_SIZE)
    return recalculate_boq(new_boq.pk)


@transaction.atomic
def save_construction_contract_dp_schedule(contract, formset, user=None):
    """Save a DP schedule with HMX's 100% cap and invoice amount preview rules."""
    forms = [form for form in formset.forms if form.has_changed() or form.instance.pk]
    portions = []
    for form in forms:
        if not form.is_valid():
            continue
        instance = form.instance
        if form.cleaned_data.get("DELETE"):
            if instance.pk and instance.invoice_id:
                raise ValidationError("Generated DP schedules cannot be deleted.")
            continue
        if instance.pk and instance.invoice_id and form.has_changed():
            raise ValidationError("Generated DP schedules cannot be edited.")
        portion = Decimal(str(form.cleaned_data.get("portion_percent") or ZERO))
        if portion <= ZERO or portion > HUNDRED:
            raise ValidationError("DP Portion must be greater than 0 and not exceed 100%.")
        portions.append(portion)
    if sum(portions, ZERO) > HUNDRED:
        raise ValidationError("DP schedule cannot exceed 100%.")

    for form in formset.forms:
        if not form.has_changed() or form.cleaned_data.get("DELETE"):
            if form.cleaned_data.get("DELETE") and form.instance.pk:
                form.instance.delete()
            continue
        line = form.save(commit=False)
        line.contract = contract
        line.invoice_amount = (
            (contract.down_payment_amount or ZERO) * line.portion_percent / HUNDRED
        ).quantize(Decimal("0.01"))
        line.save()
    return contract


@transaction.atomic
def recalculate_cost_sheet(cost_sheet_id):
    cost_sheet = ConstructionCostSheet.objects.select_for_update().get(pk=cost_sheet_id)
    items = list(
        ConstructionCostSheetItem.objects.filter(cost_sheet_id=cost_sheet_id)
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    resources = list(
        ConstructionCostSheetResource.objects.filter(cost_sheet_item__cost_sheet_id=cost_sheet_id)
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    resource_costs = defaultdict(Decimal)
    changed_resources = []
    for resource in resources:
        planning_changed = _apply_labour_line_contract(resource)
        if planning_changed:
            resource.revised_cost = resource.total_cost
            changed_resources.append(resource)
        resource_costs[resource.cost_sheet_item_id] += resource.revised_cost or resource.total_cost
    if changed_resources:
        ConstructionCostSheetResource.objects.bulk_update(
            changed_resources,
            ["quantity", "unit", "revised_cost", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )

    changed = []
    revenue = cost = utilised = ZERO
    for item in items:
        revised_revenue = item.quantity * item.unit_cost + item.revenue_adjustment
        revised_cost = resource_costs[item.pk] or (item.quantity * item.unit_cost + item.budget_cost_adjustment)
        if item.revised_revenue != revised_revenue or item.revised_cost != revised_cost:
            item.revised_revenue = revised_revenue
            item.revised_cost = revised_cost
            changed.append(item)
        revenue += revised_revenue
        cost += revised_cost
        utilised += item.utilised_budget
    if changed:
        ConstructionCostSheetItem.objects.bulk_update(
            changed,
            ["revised_revenue", "revised_cost", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )
    cost_sheet.revised_revenue = revenue
    cost_sheet.revised_cost = cost
    cost_sheet.utilised_amount = utilised
    cost_sheet.estimated_margin = revenue - cost
    cost_sheet.margin_percent = (cost_sheet.estimated_margin / revenue * HUNDRED) if revenue else ZERO
    cost_sheet.save(update_fields=[
        "revised_revenue", "revised_cost", "utilised_amount", "estimated_margin", "margin_percent", "updated_at",
    ])
    return cost_sheet


def preview_construction_job_order_generation(cost_sheet_id):
    """Return the bounded HMX-style selectable JO generation preview."""
    cost_sheet = ConstructionCostSheet.objects.select_related("project", "project_manager").get(pk=cost_sheet_id)
    if cost_sheet.status != "in_progress":
        return []
    raw_items = list(
        ConstructionCostSheetItem.objects.filter(
            cost_sheet_id=cost_sheet.pk,
            is_leaf_node=True,
            quantity__gt=ZERO,
        ).select_related("boq_item__work_package").order_by("sequence", "id")
    )
    parent_ids = {item.parent_item_id for item in raw_items if item.parent_item_id}
    items = [item for item in raw_items if item.pk not in parent_ids]
    allocated_by_item = defaultdict(Decimal)
    allocated_by_boq = defaultdict(Decimal)
    for item_id, boq_id, status, quantity in ConstructionJobOrder.objects.filter(
        project_id=cost_sheet.project_id,
        cost_sheet_item_id__in=[item.pk for item in items],
    ).values_list("cost_sheet_item_id", "boq_item_id", "status", "planned_quantity"):
        if status == "cancelled":
            continue
        allocated_by_item[item_id] += quantity or ZERO
        if boq_id:
            allocated_by_boq[boq_id] += quantity or ZERO
    resources_by_item = defaultdict(list)
    for resource in ConstructionCostSheetResource.objects.filter(
        cost_sheet_item_id__in=[item.pk for item in items]
    ).select_related("vendor", "work_package"):
        if resource.cost_category == "subcontract":
            resources_by_item[resource.cost_sheet_item_id].append(resource)
    allocated_resource_ids = set(
        ConstructionJobOrder.objects.filter(
            cost_sheet_resource_id__in=[resource.pk for resources in resources_by_item.values() for resource in resources],
        ).exclude(status="cancelled").values_list("cost_sheet_resource_id", flat=True)
    )
    rows = []
    for item in items:
        remaining = item.quantity - allocated_by_item[item.pk]
        if item.boq_item_id:
            remaining = min(remaining, item.boq_item.quantity - allocated_by_boq[item.boq_item_id])
        remaining = max(remaining, ZERO)
        resources = resources_by_item.get(item.pk, [])
        reason = ""
        eligible = True
        execution_type = "internal"
        resource = None
        if len(resources) > 1:
            eligible, reason = False, "Set one unambiguous subcontract resource."
            execution_type = "subcontract"
        elif resources:
            execution_type = "subcontract"
            resource = resources[0]
            if resource.pk in allocated_resource_ids:
                eligible, reason = False, "This subcontract resource is already linked to an active Job Order."
            elif not resource.vendor_id or not resource.work_package_id:
                eligible, reason = False, "Subcontract resource needs a Vendor and Work Package."
        if remaining <= ZERO:
            eligible, reason = False, "No remaining quantity."
        rows.append({
            "item_id": item.pk,
            "wbs_code": item.wbs_code,
            "description": item.description,
            "execution_type": execution_type,
            "remaining_quantity": remaining,
            "eligible": eligible,
            "reason": reason,
        })
    return rows


@transaction.atomic
def generate_job_orders_from_cost_sheet(cost_sheet_id, user=None, selected_rows=None):
    """Create draft Job Orders from the server-validated Cost Sheet preview.

    This is the backend equivalent of HMX's Generate Job Orders wizard: only
    leaf rows with remaining quantity are eligible, active allocations are
    counted across the project, subcontract resources are resolved server-side,
    and a persistent batch receipt makes retries idempotent.
    """
    cost_sheet = (
        ConstructionCostSheet.objects.select_for_update()
        .select_related("project__company", "project_manager")
        .get(pk=cost_sheet_id)
    )
    if cost_sheet.status != "in_progress":
        raise ValidationError("Generate Job Orders only from an In Progress Cost Sheet.")

    raw_items = list(
        ConstructionCostSheetItem.objects.filter(
            cost_sheet_id=cost_sheet.pk,
            is_leaf_node=True,
            quantity__gt=ZERO,
        )
        .select_related("boq_item__work_package")
        .order_by("sequence", "id")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    parent_ids = {item.parent_item_id for item in raw_items if item.parent_item_id}
    items = [item for item in raw_items if item.pk not in parent_ids]
    selection = None
    if selected_rows is not None:
        selection = {}
        for row in selected_rows:
            try:
                item_id = int(row.get("item_id") or row.get("item"))
                quantity = Decimal(str(row.get("quantity") or ZERO))
            except (TypeError, ValueError, ArithmeticError) as exc:
                raise ValidationError("Selected Job Order rows are invalid.") from exc
            if item_id in selection:
                raise ValidationError("Each Cost Sheet item can only be selected once.")
            selection[item_id] = quantity
        if not selection:
            raise ValidationError("Select at least one eligible WBS item.")
        unknown = set(selection) - {item.pk for item in items}
        if unknown:
            raise ValidationError("Selected Cost Sheet item is not a leaf item on this Cost Sheet.")
        items = [item for item in items if item.pk in selection]
    if not items:
        raise ValidationError("Cost Sheet must contain at least one positive leaf item.")

    allocated_by_item = defaultdict(Decimal)
    allocated_by_boq = defaultdict(Decimal)
    allocated_resource_ids = set()
    used_numbers = set()
    for item_id, resource_id, boq_id, number, status, planned_quantity in (
        ConstructionJobOrder.objects.filter(project_id=cost_sheet.project_id)
        .values_list(
            "cost_sheet_item_id",
            "cost_sheet_resource_id",
            "boq_item_id",
            "number",
            "status",
            "planned_quantity",
        )
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    ):
        if number:
            used_numbers.add(number)
        if status == "cancelled":
            continue
        planned_quantity = planned_quantity or ZERO
        if item_id:
            allocated_by_item[item_id] += planned_quantity
        if boq_id:
            allocated_by_boq[boq_id] += planned_quantity
        if resource_id:
            allocated_resource_ids.add(resource_id)

    resources_by_item = defaultdict(list)
    for resource in (
        ConstructionCostSheetResource.objects.filter(cost_sheet_item_id__in=[item.pk for item in items])
        .select_related("vendor", "work_package")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    ):
        resources_by_item[resource.cost_sheet_item_id].append(resource)

    responsible = cost_sheet.project_manager or user
    if responsible is None:
        raise ValidationError("Supervisor / PIC is required to generate Job Orders.")
    candidates = []
    for item in items:
        boq_item = item.boq_item
        remaining = item.quantity - allocated_by_item[item.pk]
        if boq_item:
            remaining = min(remaining, boq_item.quantity - allocated_by_boq[boq_item.pk])
        remaining = max(remaining, ZERO)
        requested_quantity = selection.get(item.pk, remaining) if selection is not None else remaining
        if requested_quantity <= ZERO or requested_quantity > remaining:
            raise ValidationError(
                f"Job Order quantity for '{item.description}' must be greater than zero and no more than {remaining}."
            )
        if remaining <= ZERO:
            continue

        subcontract_resources = [
            resource
            for resource in resources_by_item.get(item.pk, [])
            if resource.cost_category == "subcontract"
        ]
        if len(subcontract_resources) > 1:
            raise ValidationError(
                f"Cost Sheet item '{item.description}' must have one unambiguous subcontract resource."
            )
        resource = subcontract_resources[0] if subcontract_resources else None
        if resource and resource.pk in allocated_resource_ids:
            continue
        if resource and (not resource.vendor_id or not resource.work_package_id):
            raise ValidationError(
                f"Subcontract resource for '{item.description}' needs a Vendor and Work Package."
            )
        remaining = requested_quantity
        payload = {
            "item": item.pk,
            "quantity": str(remaining),
            "resource": resource.pk if resource else None,
            "responsible": responsible.pk,
        }
        candidates.append((item, boq_item, resource, remaining, payload))
    if not candidates:
        return cost_sheet

    payload_digest = hashlib.sha256(
        json.dumps([candidate[-1] for candidate in candidates], sort_keys=True).encode("utf-8")
    ).hexdigest()
    batch_key = f"cost-sheet:{cost_sheet.pk}:{payload_digest}"
    if ConstructionGenerateJobOrderReceipt.objects.filter(batch_key=batch_key).exists():
        return cost_sheet

    creates = []
    for item, boq_item, resource, remaining, _payload in candidates:
        base_number = f"JO-{cost_sheet.pk}-{item.pk}"
        number = base_number[:40]
        revision = 1
        while number in used_numbers:
            revision += 1
            suffix = f"-R{revision}"
            number = f"{base_number[:40 - len(suffix)]}{suffix}"
        used_numbers.add(number)
        source_type = "cost_sheet_resource" if resource else "cost_sheet_item"
        creates.append(
            ConstructionJobOrder(
                project_id=cost_sheet.project_id,
                work_package_id=(resource.work_package_id if resource else (boq_item.work_package_id if boq_item else None)),
                cost_sheet_id=cost_sheet.pk,
                cost_sheet_item_id=item.pk,
                cost_sheet_resource_id=resource.pk if resource else None,
                boq_item_id=item.boq_item_id,
                source_type=source_type,
                execution_type="subcontract" if resource else "internal",
                subcontractor_id=resource.vendor_id if resource else None,
                number=number,
                title=item.description,
                responsible=responsible,
                planned_start=item.planned_start or cost_sheet.sheet_date,
                planned_end=item.planned_end,
                planned_quantity=remaining,
                unit=resource.unit if resource else (boq_item.unit if boq_item else "Unit"),
                is_billable=True,
                commercial_progress_eligible=True,
            )
        )
    ConstructionJobOrder.objects.bulk_create(creates, batch_size=ORM_CHUNK_SIZE)
    created_ids = [job.pk for job in creates if job.pk]
    if len(created_ids) != len(creates):
        created_ids = list(
            ConstructionJobOrder.objects.filter(
                project_id=cost_sheet.project_id,
                number__in=[job.number for job in creates],
            ).values_list("pk", flat=True)
        )
    ConstructionGenerateJobOrderReceipt.objects.create(
        batch_key=batch_key,
        payload_digest=payload_digest,
        company=cost_sheet.project.company,
        cost_sheet=cost_sheet,
        project=cost_sheet.project,
        actor=user,
        created_job_order_ids=created_ids,
    )
    return cost_sheet


def generate_job_orders_action(instance, user, selected_item_ids=None, quantity_rows=None):
    selected_ids = {str(value) for value in (selected_item_ids or []) if str(value).strip()}
    quantities = {}
    for raw in quantity_rows or []:
        try:
            item_id, quantity = str(raw).split(":", 1)
        except ValueError as exc:
            raise ValidationError("Selected Job Order quantities are invalid.") from exc
        quantities[item_id] = quantity
    selected_rows = [
        {"item_id": item_id, "quantity": quantities.get(item_id, "0")}
        for item_id in sorted(selected_ids, key=lambda value: int(value))
    ]
    return generate_job_orders_from_cost_sheet(instance.pk, user, selected_rows=selected_rows)


@transaction.atomic
def recalculate_budget_change(request_id):
    request = ConstructionBudgetChangeRequest.objects.select_for_update().get(pk=request_id)
    impacts = [line.variance for line in request.lines.only("previous_amount", "proposed_amount")]
    increase = sum((value for value in impacts if value > 0), ZERO)
    decrease = -sum((value for value in impacts if value < 0), ZERO)
    request.total_increase = increase
    request.total_decrease = decrease
    request.amount = increase - decrease
    request.revised_total_cost = request.current_total_cost + request.amount
    request.margin_impact = -request.amount
    request.save(update_fields=["total_increase", "total_decrease", "amount", "revised_total_cost", "margin_impact", "updated_at"])
    return request


@transaction.atomic
def recalculate_claim(claim_id):
    claim = ConstructionProgressiveClaim.objects.select_for_update().get(pk=claim_id)
    lines = list(
        ConstructionProgressiveClaimLine.objects.filter(claim_id=claim_id)
        .select_related("boq_item")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    changed = []
    gross = ZERO
    cumulative_rows = []
    for line in lines:
        qty = line.certified_quantity or line.current_quantity
        amount = qty * line.unit_price
        progress = ((line.previous_quantity + qty) / line.contract_quantity * HUNDRED) if line.contract_quantity else ZERO
        if line.amount != amount or line.progress_percent != progress:
            line.amount = amount
            line.progress_percent = progress
            changed.append(line)
        gross += amount
        cumulative_rows.append(ConstructionProgressiveClaimCumulative(
            claim=claim, sequence=line.sequence, boq_item=line.boq_item,
            previous_quantity=line.previous_quantity, this_period_quantity=qty,
            cumulative_quantity=line.previous_quantity + qty, contract_quantity=line.contract_quantity,
            progress_percent=progress, cumulative_amount=(line.previous_quantity + qty) * line.unit_price,
            display_status=claim.status, is_current_claim=True,
        ))
    if changed:
        ConstructionProgressiveClaimLine.objects.bulk_update(
            changed,
            ["amount", "progress_percent", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )
    ConstructionProgressiveClaimCumulative.objects.filter(claim_id=claim_id, is_current_claim=True).update(
        is_current_claim=False, updated_at=timezone.now()
    )
    ConstructionProgressiveClaimCumulative.objects.bulk_create(cumulative_rows, batch_size=ORM_CHUNK_SIZE)
    claim.gross_amount = gross
    claim.certified_amount = gross
    claim.save(update_fields=["gross_amount", "certified_amount", "updated_at"])
    return claim


@transaction.atomic
def refresh_quantity_survey(survey_id):
    survey = ConstructionQuantitySurvey.objects.select_for_update().get(pk=survey_id)
    sources = list(
        ConstructionQuantitySurveyJOSource.objects.filter(survey_line__survey_id=survey_id)
        .select_related("survey_line", "progress_log")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    totals = defaultdict(Decimal)
    for source in sources:
        totals[source.survey_line_id] += source.approved_quantity
    lines = list(
        ConstructionQuantitySurveyLine.objects.filter(survey_id=survey_id)
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    changed = []
    for line in lines:
        approved = totals[line.pk] if line.pk in totals else line.accepted_quantity
        amount = approved * line.unit_rate
        progress = ((line.previous_quantity + approved) / line.contract_quantity * HUNDRED) if line.contract_quantity else ZERO
        if line.accepted_quantity != approved or line.amount != amount or line.progress_percent != progress:
            line.accepted_quantity = approved
            line.amount = amount
            line.progress_percent = progress
            changed.append(line)
    if changed:
        ConstructionQuantitySurveyLine.objects.bulk_update(
            changed,
            ["accepted_quantity", "amount", "progress_percent", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )
    return survey


@transaction.atomic
def snapshot_project_accounts(project_id):
    settings = ConstructionProjectAccountSettings.objects.select_related(
        "project", "revenue_account", "cost_account", "work_in_progress_account", "retention_account"
    ).get(project_id=project_id, active=True)
    category_accounts = {
        "owner_revenue": settings.revenue_account,
        "construction_cost": settings.cost_account,
        "work_in_progress": settings.work_in_progress_account,
        "retention": settings.retention_account,
    }
    category_accounts.update({line.resource_category: line.account for line in settings.cip_lines.select_related("account")})
    existing = {
        row.resource_category: row
        for row in ConstructionProjectAccountSnapshotLine.objects.filter(project_id=project_id).iterator(
            chunk_size=ORM_CHUNK_SIZE
        )
    }
    creates, updates = [], []
    for category, account in category_accounts.items():
        values = {
            "account": account,
            "account_display": str(account),
            "account_type_label": account.get_account_type_display(),
        }
        row = existing.get(category)
        if row is None:
            creates.append(ConstructionProjectAccountSnapshotLine(
                project=settings.project, resource_category=category, **values,
            ))
        else:
            for field, value in values.items():
                setattr(row, field, value)
            updates.append(row)
    if creates:
        ConstructionProjectAccountSnapshotLine.objects.bulk_create(creates, batch_size=ORM_CHUNK_SIZE)
    if updates:
        ConstructionProjectAccountSnapshotLine.objects.bulk_update(
            updates,
            ["account", "account_display", "account_type_label", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )
    return creates + updates


def procurement_budget_decision(resource, requested_quantity, unit_rate):
    requested = requested_quantity * unit_rate
    existing_exposure = (
        resource.utilised_budget
        + resource.procurement_reserved_amount
        + resource.procurement_committed_amount
    )
    available = max(resource.revised_cost - existing_exposure, ZERO)
    exposure = existing_exposure + requested - resource.revised_cost
    ratio = ((existing_exposure + requested) / resource.revised_cost * HUNDRED) if resource.revised_cost else HUNDRED
    policy = resource.cost_sheet_item.cost_sheet
    if policy.procurement_validation_level == "block" and (exposure > 0 or ratio > policy.procurement_block_threshold):
        decision = "block"
    elif policy.procurement_validation_level in {"warning", "block"} and ratio >= policy.procurement_warning_threshold:
        decision = "warn"
    else:
        decision = "allow"
    snapshot = {
        "requested": str(requested),
        "existing_exposure": str(existing_exposure),
        "available": str(available),
        "exposure": str(exposure),
        "ratio": str(ratio),
    }
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return decision, snapshot, digest


def _construction_transfer_available_quantity(product):
    """Return the stock quantity usable by a site-transfer preparation.

    The current StockMove ledger exposes the product balance at product level;
    the posting service still rechecks the source balance while completing the
    transfer.  Capping here makes the preparation flow useful for partial
    availability and leaves the unprepared quantity as a backorder.
    """
    return max(Decimal(str(product.current_stock or 0)), ZERO)


@transaction.atomic
def create_construction_inventory_transfer_from_demand(demand_id, source_warehouse, user=None):
    """Prepare a site transfer for the currently available part of a demand.

    Repeated calls are idempotent by demand-line quantity.  Quantities already
    delivered by Purchase or already present on a non-cancelled transfer are
    excluded, so the same demand can safely be retried after a replenishment.
    """

    demand = (
        ConstructionMaterialDemand.objects.select_for_update()
        .select_related("project__company", "warehouse")
        .get(pk=demand_id)
    )
    if demand.status != ApprovalStatus.APPROVED:
        raise ValidationError("Only an approved material demand can create an inventory transfer.")
    source_id = getattr(source_warehouse, "pk", source_warehouse)
    try:
        source = Warehouse.objects.select_for_update().get(pk=source_id)
    except (Warehouse.DoesNotExist, TypeError, ValueError):
        raise ValidationError("Choose a valid source warehouse.")
    if source.company_id != demand.project.company_id:
        raise ValidationError("The source warehouse must belong to the project company.")
    if source.pk == demand.warehouse_id:
        raise ValidationError("Source and destination warehouses must differ.")

    demand_lines = list(
        demand.lines.select_for_update(of=("self",))
        .select_related("product", "cost_sheet_resource")
        .order_by("pk")[: ORM_CHUNK_SIZE + 1]
    )
    if len(demand_lines) > ORM_CHUNK_SIZE:
        raise ValidationError(f"Material demand exceeds the operational limit of {ORM_CHUNK_SIZE} lines.")
    if not demand_lines:
        raise ValidationError("Add at least one material demand line before preparing a transfer.")

    moved_by_line = {
        row["material_demand_line_id"]: row["total"] or ZERO
        for row in (
            ConstructionInventoryTransferLine.objects.filter(
                material_demand_line_id__in=[line.pk for line in demand_lines]
            )
            .exclude(transfer__status=ConstructionInventoryTransfer.Status.CANCELLED)
            .values("material_demand_line_id")
            .annotate(total=Sum("quantity"))
        )
    }
    products = {
        product.pk: product
        for product in Product.objects.select_for_update().filter(
            pk__in=[line.product_id for line in demand_lines]
        )
    }
    remaining_stock = {
        product_id: _construction_transfer_available_quantity(product)
        for product_id, product in products.items()
    }
    transfer_lines = []
    for demand_line in demand_lines:
        product = products[demand_line.product_id]
        if product.product_type not in {Product.ProductType.STOCKABLE, Product.ProductType.CONSUMABLE}:
            raise ValidationError(f"{product} is not a stockable or consumable material.")
        remaining_demand = max(
            demand_line.requested_quantity
            - demand_line.delivered_quantity
            - moved_by_line.get(demand_line.pk, ZERO),
            ZERO,
        )
        quantity = min(remaining_demand, remaining_stock[product.pk])
        if quantity <= ZERO:
            continue
        remaining_stock[product.pk] -= quantity
        transfer_lines.append((demand_line, quantity))
    if not transfer_lines:
        raise ValidationError("There is no available quantity to transfer; the remaining demand is a backorder.")

    transfer = ConstructionInventoryTransfer.objects.create(
        project=demand.project,
        number=f"CST-IT-{demand.pk}-{uuid4().hex[:8].upper()}",
        source_warehouse=source,
        destination_warehouse=demand.warehouse,
        transfer_date=timezone.localdate(),
        status=ConstructionInventoryTransfer.Status.DRAFT,
        notes=f"Prepared from material demand {demand.number}.",
    )
    ConstructionInventoryTransferLine.objects.bulk_create(
        [
            ConstructionInventoryTransferLine(
                transfer=transfer,
                material_demand_line=demand_line,
                cost_sheet_resource=demand_line.cost_sheet_resource,
                product=demand_line.product,
                quantity=quantity,
                notes=f"Material demand {demand.number}",
            )
            for demand_line, quantity in transfer_lines
        ],
        batch_size=ORM_CHUNK_SIZE,
    )
    transfer._created_transfer_line_count = len(transfer_lines)
    return transfer


@transaction.atomic
def create_construction_inventory_transfer_from_demand_action(instance, user, source_warehouse_id=None):
    transfer = create_construction_inventory_transfer_from_demand(
        instance.pk,
        source_warehouse_id,
        user,
    )
    instance._created_inventory_transfer_id = transfer.pk
    instance._created_inventory_transfer_line_count = getattr(transfer, "_created_transfer_line_count", 0)
    return instance


@transaction.atomic
def create_construction_inventory_transfer_backorder(transfer_id, user=None):
    """Prepare the next available portion of a completed demand transfer."""

    transfer = (
        ConstructionInventoryTransfer.objects.select_for_update()
        .select_related("project", "source_warehouse", "destination_warehouse")
        .get(pk=transfer_id)
    )
    if transfer.status != ConstructionInventoryTransfer.Status.DONE:
        raise ValidationError("A backorder can only be prepared from a completed transfer.")
    demand_ids = set(
        transfer.lines.filter(material_demand_line__isnull=False).values_list(
            "material_demand_line__demand_id", flat=True
        )
    )
    if len(demand_ids) != 1:
        raise ValidationError("Backorder preparation requires transfer lines from one material demand.")
    return create_construction_inventory_transfer_from_demand(
        demand_ids.pop(), transfer.source_warehouse_id, user
    )


@transaction.atomic
def create_construction_inventory_transfer_backorder_action(instance, user):
    transfer = create_construction_inventory_transfer_backorder(instance.pk, user)
    instance._created_inventory_transfer_id = transfer.pk
    instance._created_inventory_transfer_line_count = getattr(transfer, "_created_transfer_line_count", 0)
    return instance


def construction_material_demand_context(instance, user=None):
    """Supply the source-warehouse picker for the material-demand action."""

    if not instance:
        return {"construction_transfer_warehouses": []}
    return {
        "construction_transfer_warehouses": Warehouse.objects.filter(
            company_id=instance.project.company_id
        ).exclude(pk=instance.warehouse_id).order_by("name", "pk")
    }


@transaction.atomic
def recalculate_subcontract_progress(subcontract_id):
    """Keep the subcontract header progress equal to its latest progress log."""

    subcontract = ConstructionSubcontractJobOrder.objects.select_for_update().get(pk=subcontract_id)
    latest = subcontract.progress_lines.order_by("-progress_date", "-pk").first()
    progress = latest.progress_percent if latest else ZERO
    if subcontract.progress != progress:
        subcontract.progress = progress
        subcontract.save(update_fields=["progress", "updated_at"])
    return subcontract


@transaction.atomic
def post_inventory_transfer(transfer_id, user):
    transfer = ConstructionInventoryTransfer.objects.select_for_update().select_related(
        "project", "source_warehouse", "destination_warehouse"
    ).get(pk=transfer_id)
    if transfer.status != ConstructionInventoryTransfer.Status.IN_TRANSIT:
        raise ValidationError("Only an in-transit construction transfer can be completed.")
    lines = list(transfer.lines.select_related("product"))
    if not lines:
        raise ValidationError("Add at least one transfer line before completing the transfer.")
    quantities_by_product = defaultdict(Decimal)
    for line in lines:
        quantities_by_product[line.product_id] += line.quantity
    locked_products = {
        product.pk: product
        for product in Product.objects.select_for_update().filter(pk__in=quantities_by_product)
    }
    insufficient = [
        f"{locked_products[product_id].sku}: {locked_products[product_id].current_stock} available"
        for product_id, quantity in quantities_by_product.items()
        if locked_products[product_id].current_stock < quantity
    ]
    if insufficient:
        raise ValidationError("Insufficient stock for transfer: " + ", ".join(insufficient))
    moves = []
    for line in lines:
        moves.extend([
            StockMove(
                company=transfer.project.company, product=line.product, warehouse=transfer.source_warehouse,
                direction=StockMove.Direction.OUT, quantity=line.quantity,
                reference=transfer.number, movement_date=transfer.transfer_date, note=line.notes, created_by=user,
            ),
            StockMove(
                company=transfer.project.company, product=line.product, warehouse=transfer.destination_warehouse,
                direction=StockMove.Direction.IN, quantity=line.quantity,
                reference=transfer.number, movement_date=transfer.transfer_date, note=line.notes, created_by=user,
            ),
        ])
    StockMove.objects.bulk_create(moves)
    apply_stock_moves_to_balances(moves)
    for index, line in enumerate(lines):
        line.stock_move_out = moves[index * 2]
        line.stock_move_in = moves[index * 2 + 1]
    type(lines[0]).objects.bulk_update(lines, ["stock_move_out", "stock_move_in", "updated_at"])
    transfer.status = ConstructionInventoryTransfer.Status.DONE
    transfer.save(update_fields=["status", "updated_at"])
    return transfer


@transaction.atomic
def post_construction_accounting(posting_id):
    posting = ConstructionAccountingPosting.objects.select_for_update().select_related("project").get(pk=posting_id)
    if posting.journal_entry_id:
        return posting
    settings = ConstructionProjectAccountSettings.objects.select_related(
        "revenue_account", "cost_account", "work_in_progress_account", "retention_account"
    ).get(project=posting.project, active=True)
    number = f"CST-{posting.pk:06d}"
    entry = JournalEntry.objects.create(
        company=posting.project.company, number=number, entry_date=posting.posting_date,
        reference=posting.reference, description=posting.get_posting_type_display(),
    )
    if posting.posting_type == ConstructionAccountingPosting.PostingType.RESOURCE_ACTUALIZATION:
        debit_account, credit_account = settings.cost_account, settings.work_in_progress_account
    else:
        debit_account, credit_account = settings.retention_account, settings.revenue_account
    JournalLine.objects.bulk_create([
        JournalLine(entry=entry, account=debit_account, description=posting.reference, debit=posting.amount),
        JournalLine(entry=entry, account=credit_account, description=posting.reference, credit=posting.amount),
    ])
    entry.total_debit = posting.amount
    entry.total_credit = posting.amount
    entry.status = JournalEntry.Status.POSTED
    entry.save(update_fields=["total_debit", "total_credit", "status", "updated_at"])
    posting.journal_entry = entry
    posting.save(update_fields=["journal_entry", "updated_at"])
    return posting


@transaction.atomic
def load_cost_sheet_from_boq(cost_sheet_id):
    cost_sheet = ConstructionCostSheet.objects.select_for_update().select_related("boq").get(pk=cost_sheet_id)
    if not cost_sheet.boq_id:
        raise ValidationError("Select a BOQ before loading the cost sheet.")
    existing_boq_item_ids = set(
        ConstructionCostSheetItem.objects.filter(cost_sheet_id=cost_sheet_id, boq_item_id__isnull=False)
        .values_list("boq_item_id", flat=True)
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    boq_items = list(
        ConstructionBOQItem.objects.filter(boq_id=cost_sheet.boq_id)
        .exclude(pk__in=existing_boq_item_ids)
        .order_by("sequence", "id")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    created_items = ConstructionCostSheetItem.objects.bulk_create([
        ConstructionCostSheetItem(
            cost_sheet=cost_sheet, boq_item=item, sequence=item.sequence, wbs_code=item.wbs_code,
            level=item.level, is_leaf_node=item.is_leaf_node, is_direct_amount=item.is_direct_amount,
            product=item.product, description=item.description, quantity=item.quantity,
            unit_cost=item.unit_price, revised_revenue=item.sales_amount,
        )
        for item in boq_items
    ], batch_size=ORM_CHUNK_SIZE)
    created_by_boq = {item.boq_item_id: item for item in created_items}
    boq_resources = list(
        ConstructionBOQCostLine.objects.filter(boq_item_id__in=created_by_boq)
        .select_related("product", "vendor", "work_package")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    ConstructionCostSheetResource.objects.bulk_create([
        ConstructionCostSheetResource(
            cost_sheet_item=created_by_boq[resource.boq_item_id], boq_resource=resource,
            sequence=resource.sequence, cost_category=resource.cost_category, input_type=resource.input_type,
            product_id=resource.product_id, job_position_id=resource.job_position_id,
            vendor_id=resource.vendor_id, work_package_id=resource.work_package_id,
            description=resource.description, unit=resource.unit, quantity=resource.quantity,
            unit_rate=resource.unit_rate, revised_cost=resource.amount,
            ownership=resource.ownership, pm_type=resource.pm_type,
            shift_master_id=resource.shift_master_id, effective_days=resource.effective_days,
            planned_manpower=resource.planned_manpower,
            labour_hours_per_day=resource.labour_hours_per_day,
            inherited_from_boq=True,
        )
        for resource in boq_resources
    ], batch_size=ORM_CHUNK_SIZE)
    return recalculate_cost_sheet(cost_sheet.pk)


@transaction.atomic
def apply_budget_change(request_id):
    request = ConstructionBudgetChangeRequest.objects.select_for_update().get(pk=request_id)
    lines = list(request.lines.all())
    if request.status not in {ApprovalStatus.DRAFT, ApprovalStatus.REJECTED}:
        raise ValidationError("Only a draft or rejected budget change can be applied.")
    if not lines:
        raise ValidationError("Add at least one budget change line before confirming the wizard.")
    for line in lines:
        if line.previous_amount < ZERO or line.proposed_amount < ZERO:
            raise ValidationError("Budget change amounts cannot be negative.")
        if line.revised_quantity < ZERO or line.revised_unit_rate < ZERO:
            raise ValidationError("Revised quantity and unit rate cannot be negative.")
        if line.cost_sheet_item_id and line.cost_sheet_item.cost_sheet.project_id != request.project_id:
            raise ValidationError("Every Cost Sheet item must belong to the budget change project.")
        if line.cost_sheet_resource_id and line.cost_sheet_resource.cost_sheet_item.cost_sheet.project_id != request.project_id:
            raise ValidationError("Every Cost Sheet resource must belong to the budget change project.")
        if line.line_type == "new_wbs" and (not request.cost_sheet_id or not line.new_wbs_name.strip()):
            raise ValidationError("A new WBS line requires a Cost Sheet and WBS name.")
        if line.line_type == "new_resource" and (not line.cost_sheet_item_id or not line.description.strip()):
            raise ValidationError("A new resource line requires a Cost Sheet item and description.")
        if line.product_id and line.product.company_id != request.project.company_id:
            raise ValidationError("Budget change products must belong to the project company.")
    item_ids = {line.cost_sheet_item_id for line in lines if line.cost_sheet_item_id}
    resource_ids = {line.cost_sheet_resource_id for line in lines if line.cost_sheet_resource_id}
    items = {item.pk: item for item in ConstructionCostSheetItem.objects.select_for_update().filter(pk__in=item_ids)}
    resources = {resource.pk: resource for resource in ConstructionCostSheetResource.objects.select_for_update().filter(pk__in=resource_ids)}
    changed_items, changed_resources = [], []
    new_items, new_resources = [], []
    for line in lines:
        if line.cost_sheet_resource_id and line.cost_sheet_resource_id in resources:
            resource = resources[line.cost_sheet_resource_id]
            resource.quantity = ZERO if line.zeroed else line.revised_quantity
            resource.unit_rate = line.revised_unit_rate
            resource.revised_cost = line.proposed_amount
            if line.pm_type or line.new_effective_days or line.new_labour_hours_per_day or line.current_planning_captured:
                resource.pm_type = line.pm_type or resource.pm_type
                resource.effective_days = line.new_effective_days
                resource.planned_manpower = line.new_planned_manpower
                resource.labour_hours_per_day = line.new_labour_hours_per_day
            changed_resources.append(resource)
        elif line.cost_sheet_item_id and line.cost_sheet_item_id in items:
            item = items[line.cost_sheet_item_id]
            item.quantity = ZERO if line.zeroed else line.revised_quantity
            item.unit_cost = line.revised_unit_rate
            item.revised_cost = line.proposed_amount
            changed_items.append(item)
        elif line.line_type == "new_wbs" and request.cost_sheet_id:
            new_items.append(ConstructionCostSheetItem(
                cost_sheet=request.cost_sheet, sequence=line.sequence, wbs_code=line.new_wbs_code,
                description=line.new_wbs_name or line.description, quantity=line.revised_quantity,
                unit_cost=line.revised_unit_rate, revised_cost=line.proposed_amount,
                planned_start=line.new_plan_start, planned_end=line.new_plan_end, is_cost_sheet_only=True,
            ))
        elif line.line_type == "new_resource" and line.cost_sheet_item_id:
            new_resources.append(ConstructionCostSheetResource(
                cost_sheet_item_id=line.cost_sheet_item_id, sequence=line.sequence,
                cost_category=line.cost_category or "other", input_type="product" if line.product_id else "manual",
                product_id=line.product_id, job_position_id=line.job_position_id,
                vendor_id=line.vendor_id, work_package_id=line.work_package_id,
                description=line.description, unit=line.product.unit if line.product_id else "Unit",
                quantity=line.revised_quantity,
                unit_rate=line.revised_unit_rate, revised_cost=line.proposed_amount,
                pm_type=line.pm_type, effective_days=line.new_effective_days,
                planned_manpower=line.new_planned_manpower,
                labour_hours_per_day=line.new_labour_hours_per_day,
            ))
    if changed_items:
        ConstructionCostSheetItem.objects.bulk_update(changed_items, ["quantity", "unit_cost", "revised_cost", "updated_at"])
    if changed_resources:
        ConstructionCostSheetResource.objects.bulk_update(
            changed_resources,
            ["quantity", "unit_rate", "revised_cost", "pm_type", "effective_days", "planned_manpower", "labour_hours_per_day", "updated_at"],
        )
    if new_items:
        ConstructionCostSheetItem.objects.bulk_create(new_items)
    if new_resources:
        ConstructionCostSheetResource.objects.bulk_create(new_resources)
    if request.cost_sheet_id:
        recalculate_cost_sheet(request.cost_sheet_id)
    return request


def _invoice_for_amount(*, company, partner, number, invoice_date, amount, description, invoice_type):
    invoice, created = Invoice.objects.get_or_create(
        company=company, number=number,
        defaults={
            "invoice_type": invoice_type, "partner": partner, "invoice_date": invoice_date,
            "due_date": invoice_date, "total": amount, "notes": description,
        },
    )
    if created:
        InvoiceLine.objects.create(invoice=invoice, description=description, quantity=1, unit_price=amount)
    return invoice


@transaction.atomic
def create_contract_down_payment_invoices(contract_id):
    contract = ConstructionContract.objects.select_for_update().select_related("project__company", "customer").get(pk=contract_id)
    lines = list(
        ConstructionContractDPLine.objects.select_for_update()
        .filter(contract=contract)
        .order_by("sequence", "id")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    if not lines:
        raise ValidationError("Define at least one down-payment schedule line.")
    invoice_numbers = [f"CST-DP-{contract.pk}-{line.sequence}" for line in lines]
    invoices_by_number = {
        invoice.number: invoice
        for invoice in Invoice.objects.filter(company=contract.project.company, number__in=invoice_numbers)
    }
    new_invoices = []
    amount_by_number = {}
    for line, number in zip(lines, invoice_numbers):
        amount = line.invoice_amount or (contract.contract_value * line.portion_percent / HUNDRED)
        amount_by_number[number] = amount
        if number not in invoices_by_number:
            new_invoices.append(Invoice(
                company=contract.project.company, number=number, invoice_type=Invoice.InvoiceType.CUSTOMER,
                partner=contract.customer, invoice_date=line.invoice_date or timezone.localdate(),
                due_date=line.invoice_date or timezone.localdate(), total=amount,
                notes=f"Down payment {contract.number}",
            ))
    if new_invoices:
        Invoice.objects.bulk_create(new_invoices, batch_size=ORM_CHUNK_SIZE)
        invoices_by_number.update({invoice.number: invoice for invoice in new_invoices})
        InvoiceLine.objects.bulk_create([
            InvoiceLine(
                invoice=invoice, description=f"Down payment {contract.number}", quantity=1,
                unit_price=amount_by_number[invoice.number],
            )
            for invoice in new_invoices
        ], batch_size=ORM_CHUNK_SIZE)
    for line, number in zip(lines, invoice_numbers):
        line.invoice = invoices_by_number[number]
        line.invoice_amount = amount_by_number[number]
        line.payment_status = "invoiced"
    ConstructionContractDPLine.objects.bulk_update(
        lines,
        ["invoice", "invoice_amount", "payment_status", "updated_at"],
        batch_size=ORM_CHUNK_SIZE,
    )
    contract.down_payment_status = "invoiced"
    contract.save(update_fields=["down_payment_status", "updated_at"])
    return contract


@transaction.atomic
def create_contract_retention_invoice(contract_id, stage):
    contract = ConstructionContract.objects.select_for_update().select_related("project__company", "customer").get(pk=contract_id)
    percent = contract.retention_percent if stage == 1 else contract.retention2_percent
    if percent <= 0:
        raise ValidationError(f"Retention {stage} percentage must be greater than zero.")
    amount = contract.contract_value * percent / HUNDRED
    release_date = contract.retention1_release_date if stage == 1 else contract.retention2_release_date
    invoice = _invoice_for_amount(
        company=contract.project.company, partner=contract.customer,
        number=f"CST-RET{stage}-{contract.pk}", invoice_date=release_date or timezone.localdate(),
        amount=amount, description=f"Retention {stage} release {contract.number}",
        invoice_type=Invoice.InvoiceType.CUSTOMER,
    )
    setattr(contract, f"retention{stage}_invoice", invoice)
    setattr(contract, f"retention{stage}_status", "invoiced")
    contract.save(update_fields=[f"retention{stage}_invoice", f"retention{stage}_status", "updated_at"])
    return contract


@transaction.atomic
def create_claim_invoice(claim_id):
    claim = ConstructionProgressiveClaim.objects.select_for_update().select_related(
        "project__company", "contract__customer", "vendor"
    ).get(pk=claim_id)
    if claim.invoice_id:
        return claim
    partner = claim.vendor if claim.claim_type == "subcontract" and claim.vendor_id else claim.contract.customer
    invoice_type = Invoice.InvoiceType.VENDOR if claim.claim_type == "subcontract" else Invoice.InvoiceType.CUSTOMER
    invoice = _invoice_for_amount(
        company=claim.project.company, partner=partner, number=f"CST-CLM-{claim.pk}",
        invoice_date=claim.claim_date, amount=claim.net_amount,
        description=f"Progressive claim {claim.number}", invoice_type=invoice_type,
    )
    claim.invoice = invoice
    claim.save(update_fields=["invoice", "updated_at"])
    return claim


@transaction.atomic
def create_purchase_request_from_demand(demand_id, user):
    from .procurement import create_construction_purchase_request

    return create_construction_purchase_request(demand_id, user)


def _normalise_boq_rows(raw_rows):
    rows, errors = [], []
    for index, raw in enumerate(raw_rows, start=1):
        try:
            description = str(raw.get("description") or raw.get("name") or "").strip()
            if not description:
                raise ValueError("description is required")
            rows.append({
                "sequence": int(raw.get("sequence") or index * 10),
                "wbs_code": str(raw.get("wbs_code") or raw.get("code") or "").strip(),
                "description": description,
                "unit": str(raw.get("unit") or "Unit"),
                "quantity": str(Decimal(str(raw.get("quantity") or 0))),
                "unit_price": str(Decimal(str(raw.get("unit_price") or raw.get("rate") or 0))),
                "budget_cost": str(Decimal(str(raw.get("budget_cost") or raw.get("cost") or 0))),
            })
        except (ValueError, TypeError, ArithmeticError) as exc:
            errors.append({"row": index, "error": str(exc)})
    return rows, errors


@transaction.atomic
def validate_boq_import(import_id):
    job = ConstructionBOQImportLog.objects.select_for_update().get(pk=import_id)
    raw_rows = job.payload
    if job.source_file:
        content = job.source_file.read().decode("utf-8-sig")
        job.source_checksum = hashlib.sha256(content.encode()).hexdigest()
        if job.source_file.name.lower().endswith(".json"):
            raw_rows = json.loads(content)
        else:
            raw_rows = list(csv.DictReader(StringIO(content)))
    if not isinstance(raw_rows, list):
        raise ValidationError("BOQ import payload must be a list of rows.")
    normalized, errors = _normalise_boq_rows(raw_rows)
    job.attempted_count = len(raw_rows)
    job.normalized_payload = normalized
    job.validation_errors = errors
    job.state = ConstructionBOQImportLog.State.FAILED if errors else ConstructionBOQImportLog.State.VALIDATED
    job.save(update_fields=["source_checksum", "attempted_count", "normalized_payload", "validation_errors", "state", "updated_at"])
    return job


@transaction.atomic
def execute_boq_import(import_id):
    job = validate_boq_import(import_id)
    if job.state != ConstructionBOQImportLog.State.VALIDATED:
        raise ValidationError("Resolve BOQ import validation errors before importing.")
    ConstructionBOQItem.objects.bulk_create([
        ConstructionBOQItem(
            boq=job.boq, sequence=row["sequence"], wbs_code=row["wbs_code"], description=row["description"],
            unit=row["unit"], quantity=Decimal(row["quantity"]), unit_price=Decimal(row["unit_price"]),
            budget_cost=Decimal(row["budget_cost"]),
        )
        for row in job.normalized_payload
    ])
    job.imported_count = len(job.normalized_payload)
    job.state = ConstructionBOQImportLog.State.IMPORTED
    job.save(update_fields=["imported_count", "state", "updated_at"])
    recalculate_boq(job.boq_id)
    return job


@transaction.atomic
def execute_opening_balance_import(import_id):
    job = ConstructionOpeningBalanceImport.objects.select_for_update().get(pk=import_id)
    rows = job.canonical_payload.get("balances", []) if isinstance(job.canonical_payload, dict) else []
    if not isinstance(rows, list):
        raise ValidationError("Opening balance payload must contain a balances list.")
    references = {str(row.get("reference", "")).strip() for row in rows}
    existing = set(
        ConstructionOpeningBalance.objects.filter(project=job.project, reference__in=references)
        .values_list("reference", flat=True)
    )
    creates, errors = [], []
    for index, row in enumerate(rows, start=1):
        reference = str(row.get("reference", "")).strip()
        if not reference:
            errors.append({"row": index, "error": "reference is required"})
            continue
        if reference in existing:
            continue
        try:
            creates.append(ConstructionOpeningBalance(
                project=job.project, reference=reference, balance_date=job.cutoff_date,
                budget_amount=Decimal(str(row.get("budget_amount", 0))),
                committed_amount=Decimal(str(row.get("committed_amount", 0))),
                actual_amount=Decimal(str(row.get("actual_amount", 0))),
                source_note=job.source_reference,
            ))
        except ArithmeticError as exc:
            errors.append({"row": index, "error": str(exc)})
    if errors:
        job.state = ConstructionOpeningBalanceImport.State.FAILED
        job.error_report = errors
    else:
        ConstructionOpeningBalance.objects.bulk_create(creates)
        job.state = ConstructionOpeningBalanceImport.State.COMPLETED
        job.created_count = len(creates)
        job.created_links = [row.reference for row in creates]
    job.attempted_count = len(rows)
    job.save(update_fields=["state", "error_report", "attempted_count", "created_count", "created_links", "updated_at"])
    return job


def _construction_project_children_complete(project_id):
    """Apply HMX's project completion guard to the local construction graph.

    HMX does not allow a construction project to finish while a construction
    Job Order or BOQ is still open.  Local legacy statuses are accepted where
    they represent the same terminal state (``done``/``approved``).
    """
    open_job_orders = ConstructionJobOrder.objects.filter(project_id=project_id).exclude(
        status__in=["complete", "done", "cancelled"]
    )
    if open_job_orders.exists():
        numbers = list(open_job_orders.order_by("number").values_list("number", flat=True)[:5])
        raise ValidationError(
            "All construction Job Orders must be Complete or Cancelled before the project is completed: "
            + ", ".join(numbers)
        )

    open_boqs = ConstructionBOQ.objects.filter(project_id=project_id).exclude(
        status__in=["complete", "approved", "cancelled", "superseded"]
    )
    if open_boqs.exists():
        numbers = list(open_boqs.order_by("number").values_list("number", flat=True)[:5])
        raise ValidationError(
            "All construction BOQs must be Complete, Cancelled, or Superseded before the project is completed: "
            + ", ".join(numbers)
        )


@transaction.atomic
def _transition_construction_project(instance, action, target_status):
    project = ConstructionProject.objects.select_for_update().get(pk=instance.pk)
    if action == "complete":
        _construction_project_children_complete(project.pk)
        project.progress = 100
        project.status = target_status
        project.save(update_fields=["progress", "status", "updated_at"])
    elif action == "cancel":
        ConstructionBOQ.objects.filter(project_id=project.pk).exclude(
            status__in=["complete", "approved", "cancelled", "superseded"]
        ).update(status="cancelled", updated_at=timezone.now())
        project.status = target_status
        project.save(update_fields=["status", "updated_at"])
    else:
        project.status = target_status
        project.save(update_fields=["status", "updated_at"])
    return project


def activate_construction_project(instance, user):
    return _transition_construction_project(instance, "activate", "active")


def complete_construction_project(instance, user):
    return _transition_construction_project(instance, "complete", "completed")


def hold_construction_project(instance, user):
    return _transition_construction_project(instance, "hold", "on_hold")


def resume_construction_project(instance, user):
    return _transition_construction_project(instance, "resume", "active")


def cancel_construction_project(instance, user):
    return _transition_construction_project(instance, "cancel", "cancelled")


def _validate_boq_progression(boq_id, action):
    boq = ConstructionBOQ.objects.get(pk=boq_id)
    if action == "in-progress":
        if not ConstructionBOQItem.objects.filter(boq_id=boq.pk).exists():
            raise ValidationError("Please add at least one BOQ item before progressing the BOQ.")
        if ConstructionBOQ.objects.filter(
            project_id=boq.project_id,
            status__in=["in_progress", "review"],
        ).exclude(pk=boq.pk).exists():
            raise ValidationError("There is already an in-progress BOQ for this project.")
    elif action == "complete":
        if not ConstructionBOQItem.objects.filter(boq_id=boq.pk).exists():
            raise ValidationError("A BOQ must contain at least one item before it can be completed.")
    return boq


def _validate_cost_sheet_progression(cost_sheet_id, action):
    cost_sheet = ConstructionCostSheet.objects.select_related("project", "boq").get(pk=cost_sheet_id)
    if action == "in-progress":
        if cost_sheet.project.status not in {"active", "in_progress"}:
            raise ValidationError("Cost Sheet can start only when its Project is In Progress.")
        if not ConstructionCostSheetItem.objects.filter(cost_sheet_id=cost_sheet.pk).exists():
            raise ValidationError("Cost Sheet must have at least one item.")
        recalculate_cost_sheet(cost_sheet.pk)
        cost_sheet.refresh_from_db()
    elif action == "complete":
        if ConstructionBudgetChangeRequest.objects.filter(
            cost_sheet_id=cost_sheet.pk, status__in=["draft", "submitted"]
        ).exists():
            raise ValidationError("Complete or reject the running Budget Change Request first.")
        if ConstructionResourceActualization.objects.filter(
            cost_sheet_id=cost_sheet.pk, status__in=["draft", "submitted", "confirmed"]
        ).exists():
            raise ValidationError("Complete or reject the running Resource Actualization first.")
    return cost_sheet


def _validate_job_order_progression(job_order_id, action):
    job_order = ConstructionJobOrder.objects.select_related("project", "cost_sheet_item").get(pk=job_order_id)
    if action == "confirm":
        if job_order.project.status not in {"active", "in_progress"}:
            raise ValidationError("A Job Order can start only when its Project is In Progress.")
        if job_order.planned_quantity <= ZERO:
            raise ValidationError("Plan Qty must be greater than 0 to confirm the Job Order.")
        if job_order.cost_sheet_item_id and job_order.planned_quantity > job_order.cost_sheet_item.quantity:
            raise ValidationError("Plan Qty cannot exceed the Cost Sheet Item quantity.")
        if job_order.actual_start and job_order.actual_start > timezone.localdate():
            raise ValidationError("Actual start date cannot be in the future.")
    elif action == "complete":
        if job_order.progress < 100:
            raise ValidationError("Job Order can be completed only after progress reaches 100%.")
    return job_order


def snapshot_job_order_labour_rates(job_order_id):
    job_order = ConstructionJobOrder.objects.select_related("project").get(pk=job_order_id)
    workers = list(job_order.workers.select_related("employee__job_position").all().iterator(
        chunk_size=ORM_CHUNK_SIZE
    ))
    if not workers:
        return []
    worker_ids = [worker.pk for worker in workers]
    existing_worker_ids = set(
        ConstructionLabourCostRate.objects.filter(
            worker_assignation_id__in=worker_ids
        ).values_list("worker_assignation_id", flat=True)
    )
    source = (
        ConstructionLabourCostRate.RateSource.COST_SHEET
        if job_order.cost_sheet_id
        else ConstructionLabourCostRate.RateSource.MANUAL
    )
    creates = [
        ConstructionLabourCostRate(
            worker_assignation_id=worker.pk,
            job_order_id=job_order.pk,
            project_id=job_order.project_id,
            employee_id=worker.employee_id,
            job_position_id=worker.employee.job_position_id,
            name=f"LCR-{job_order.number}-{worker.employee.employee_id}"[:64],
            assigned_hours=worker.planned_hours or ZERO,
            original_rate=ZERO,
            current_rate=ZERO,
            rate_source=source,
        )
        for worker in workers
        if worker.pk not in existing_worker_ids
    ]
    return ConstructionLabourCostRate.objects.bulk_create(
        creates,
        batch_size=ORM_CHUNK_SIZE,
    )


def _validate_quantity_survey_progression(survey_id, action):
    survey = ConstructionQuantitySurvey.objects.get(pk=survey_id)
    if action in {"confirm", "approve"}:
        has_lines = False
        has_invalid_line = False
        for line in ConstructionQuantitySurveyLine.objects.filter(survey_id=survey.pk).iterator(
            chunk_size=ORM_CHUNK_SIZE
        ):
            has_lines = True
            if line.accepted_quantity > line.measured_quantity:
                has_invalid_line = True
        if not has_lines:
            raise ValidationError("Quantity Survey must contain at least one line.")
        if has_invalid_line:
            raise ValidationError("Accepted quantity cannot exceed measured quantity.")
    return survey


@transaction.atomic
def review_quantity_survey_source(
    source_id,
    decision,
    approved_quantity,
    reviewer,
    *,
    reason="",
    evidence=None,
):
    """Append an immutable HMX-style review revision for one JO source."""
    source = (
        ConstructionQuantitySurveyJOSource.objects.select_for_update()
        .select_related("progress_log", "survey_line__survey")
        .get(pk=source_id)
    )
    if source.survey_line.survey.status != "draft":
        raise ValidationError("JO Source reviews can only be changed while the Quantity Survey is Draft.")
    if ConstructionProgressiveClaimLine.objects.filter(
        quantity_survey_line_id=source.survey_line_id
    ).exists():
        raise ValidationError("JO Source review cannot change after the Quantity Survey line is claimed.")
    available = source.available_quantity
    approved = Decimal(str(approved_quantity or ZERO))
    if approved < ZERO or approved > available:
        raise ValidationError("Approved quantity must be between zero and the available quantity.")
    if decision not in {
        ConstructionQuantitySurveyJOSourceReview.Decision.APPROVED,
        ConstructionQuantitySurveyJOSourceReview.Decision.REJECTED,
    }:
        raise ValidationError("Review decision must be Approved or Rejected.")
    if decision == ConstructionQuantitySurveyJOSourceReview.Decision.REJECTED:
        approved = ZERO
    rejected = available - approved
    reason = (reason or "").strip()
    if decision == ConstructionQuantitySurveyJOSourceReview.Decision.APPROVED and approved <= ZERO:
        raise ValidationError("Approved quantity must be greater than zero. Use Reject to approve nothing.")
    if (decision == ConstructionQuantitySurveyJOSourceReview.Decision.REJECTED or rejected > ZERO) and not reason:
        raise ValidationError("A reason is required for rejected quantity.")
    sequence = (
        ConstructionQuantitySurveyJOSourceReview.objects.filter(source_id=source.pk).aggregate(
            max_sequence=Max("sequence")
        )["max_sequence"]
        or 0
    ) + 1
    with construction_qs_source_review_write_scope():
        review = ConstructionQuantitySurveyJOSourceReview.objects.create(
            source=source,
            sequence=sequence,
            decision=decision,
            available_quantity=available,
            approved_quantity=approved,
            rejected_quantity=rejected,
            reason=reason or "",
            reviewer=reviewer,
            reviewed_at=timezone.now(),
        )
    evidence_rows = []
    for payload in evidence or ():
        if hasattr(payload, "name"):
            evidence_name = str(payload.name)
            file_size = int(getattr(payload, "size", 0) or 0)
            mime_type = str(getattr(payload, "content_type", "") or "").lower()
            if not evidence_name.lower().endswith((".jpg", ".jpeg", ".png")):
                raise ValidationError("QS review evidence must be a JPG or PNG image.")
            if file_size > MAX_QS_REVIEW_EVIDENCE_BYTES:
                raise ValidationError("QS review evidence cannot exceed 5 MB per image.")
            if mime_type and mime_type not in {"image/jpeg", "image/png"}:
                raise ValidationError("QS review evidence must be a JPG or PNG image.")
            evidence_rows.append(
                ConstructionQuantitySurveyJOSourceEvidence(
                    source=source,
                    name=evidence_name,
                    image=payload,
                    file_size=file_size,
                    mime_type=mime_type,
                    uploaded_by=reviewer,
                    uploaded_at=timezone.now(),
                )
            )
        else:
            evidence_name = str(payload.get("name") or "evidence")
            file_size = int(payload.get("file_size") or 0)
            mime_type = str(payload.get("mime_type") or "").lower()
            if not evidence_name.lower().endswith((".jpg", ".jpeg", ".png")):
                raise ValidationError("QS review evidence must be a JPG or PNG image.")
            if file_size > MAX_QS_REVIEW_EVIDENCE_BYTES:
                raise ValidationError("QS review evidence cannot exceed 5 MB per image.")
            if mime_type and mime_type not in {"image/jpeg", "image/png"}:
                raise ValidationError("QS review evidence must be a JPG or PNG image.")
            evidence_rows.append(
                ConstructionQuantitySurveyJOSourceEvidence(
                    source=source,
                    name=evidence_name,
                    file_size=file_size,
                    mime_type=mime_type,
                    uploaded_by=reviewer,
                    uploaded_at=timezone.now(),
                )
            )
    if evidence_rows:
        ConstructionQuantitySurveyJOSourceEvidence.objects.bulk_create(
            evidence_rows,
            batch_size=ORM_CHUNK_SIZE,
        )
        review.evidence.add(*evidence_rows)
    source.approved_quantity = approved
    source.notes = reason or source.notes
    with construction_qs_source_review_write_scope():
        source.save(update_fields=["approved_quantity", "notes", "updated_at"])
    return review


def _validate_claim_progression(claim_id, action):
    claim = ConstructionProgressiveClaim.objects.get(pk=claim_id)
    if action in {"approve", "confirm", "certify"}:
        recalculate_claim(claim.pk)
        if not ConstructionProgressiveClaimLine.objects.filter(claim_id=claim.pk).exists():
            raise ValidationError("Progressive Claim must contain at least one line.")
    return claim


@transaction.atomic
def recalculate_resource_actualization(actualization_id):
    actualization = ConstructionResourceActualization.objects.select_for_update().get(pk=actualization_id)
    total_actual = ZERO
    for line in ConstructionResourceActualizationLine.objects.filter(
        actualization_id=actualization.pk
    ).iterator(chunk_size=ORM_CHUNK_SIZE):
        total_actual += (line.quantity or ZERO) * (line.unit_cost or ZERO)
    actualization.total_actual_amount = total_actual
    actualization.variance_amount = total_actual - (actualization.budget_cost or ZERO)
    actualization.save(update_fields=["total_actual_amount", "variance_amount", "updated_at"])
    return actualization


def resource_actualization_overutilization(actualization):
    """Return HMX warning rows where a Resource Actualization exceeds its source budget."""
    rows = []
    for line in actualization.lines.select_related("cost_sheet_resource__cost_sheet_item").iterator(
        chunk_size=ORM_CHUNK_SIZE
    ):
        resource = line.cost_sheet_resource
        if resource is None:
            continue
        item = resource.cost_sheet_item
        target_qty = resource.quantity or ZERO
        target_budget = resource.revised_cost or resource.total_cost or ZERO
        effective_qty = resource.utilised_quantity or ZERO
        effective_budget = resource.utilised_budget or ZERO
        current_qty = line.quantity or ZERO
        current_budget = (line.quantity or ZERO) * (line.unit_cost or ZERO)
        projected_qty = effective_qty + current_qty
        projected_budget = effective_budget + current_budget
        over_qty = max(projected_qty - target_qty, ZERO)
        over_budget = max(projected_budget - target_budget, ZERO)
        if over_qty > ZERO or over_budget > ZERO:
            rows.append({
                "cost_sheet_item_id": item.pk,
                "cost_sheet_resource_id": resource.pk,
                "wbs_code": item.wbs_code,
                "wbs_name": item.description,
                "resource_label": resource.description,
                "input_type": resource.input_type,
                "target_qty": target_qty,
                "target_budget": target_budget,
                "effective_qty": effective_qty,
                "effective_budget": effective_budget,
                "current_qty": current_qty,
                "current_budget": current_budget,
                "projected_qty": projected_qty,
                "projected_budget": projected_budget,
                "over_qty": over_qty,
                "over_budget": over_budget,
            })
    return rows


def _resource_actualization_acknowledged(value):
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


@transaction.atomic
def handle_resource_actualization_action(instance, user, *, operation, acknowledgement="", comments=""):
    actualization = ConstructionResourceActualization.objects.select_for_update().get(pk=instance.pk)
    warnings = resource_actualization_overutilization(actualization)
    if warnings and not _resource_actualization_acknowledged(acknowledgement):
        raise ValidationError(
            "Acknowledge the projected overutilization before continuing."
        )
    if operation == "validate":
        if actualization.status != "draft":
            raise ValidationError("Only a Draft Resource Actualization can be validated.")
        recalculate_resource_actualization(actualization.pk)
        actualization.status = "validated"
        actualization.save(update_fields=["status", "updated_at"])
    elif operation in {"confirm", "submit"}:
        if actualization.status != "validated":
            raise ValidationError("Validate the Resource Actualization before confirming or submitting it.")
        actualization.status = "confirmed" if operation == "confirm" else "submitted"
        actualization.save(update_fields=["status", "updated_at"])
    elif operation == "approve":
        if actualization.status != "submitted":
            raise ValidationError("Only a Submitted Resource Actualization can be approved.")
        actualization.status = "approved"
        if comments:
            actualization.notes = f"{actualization.notes}\n{comments}".strip()
            actualization.save(update_fields=["status", "notes", "updated_at"])
        else:
            actualization.save(update_fields=["status", "updated_at"])
    else:
        raise ValidationError("Unsupported Resource Actualization operation.")
    return actualization


def validate_resource_actualization_action(instance, user, acknowledgement="", comments=""):
    return handle_resource_actualization_action(
        instance, user, operation="validate", acknowledgement=acknowledgement, comments=comments
    )


def confirm_resource_actualization_action(instance, user, acknowledgement="", comments=""):
    return handle_resource_actualization_action(
        instance, user, operation="confirm", acknowledgement=acknowledgement, comments=comments
    )


def submit_resource_actualization_action(instance, user, acknowledgement="", comments=""):
    return handle_resource_actualization_action(
        instance, user, operation="submit", acknowledgement=acknowledgement, comments=comments
    )


def approve_resource_actualization_action(instance, user, acknowledgement="", comments=""):
    return handle_resource_actualization_action(
        instance, user, operation="approve", acknowledgement=acknowledgement, comments=comments
    )


@transaction.atomic
def recalculate_upa(upa_id):
    upa = ConstructionUPA.objects.select_for_update().get(pk=upa_id)
    amount = ZERO
    changed_lines = []
    for line in upa.lines.all().iterator(chunk_size=ORM_CHUNK_SIZE):
        planning_changed = _apply_labour_line_contract(line)
        line_amount = (line.quantity or ZERO) * (line.unit_rate or ZERO)
        if planning_changed or line.amount != line_amount:
            line.amount = line_amount
            line.updated_at = timezone.now()
            changed_lines.append(line)
        amount += line_amount
    if changed_lines:
        ConstructionUPALine.objects.bulk_update(
            changed_lines,
            ["quantity", "unit", "amount", "updated_at"],
            batch_size=ORM_CHUNK_SIZE,
        )
    upa.amount = amount
    with construction_upa_lifecycle_write_scope():
        upa.save(update_fields=["amount", "updated_at"])
    return upa


def activate_construction_upa(instance, user):
    upa = recalculate_upa(instance.pk)
    if not upa.lines.exists():
        raise ValidationError("Add at least one resource line before activating the Unit Price Analysis.")
    if upa.work_qty <= ZERO:
        raise ValidationError("UPA Work Quantity must be greater than 0.")
    upa.status = ConstructionUPA.Status.ACTIVE
    upa.save(update_fields=["status", "updated_at"])
    return upa


def archive_construction_upa(instance, user):
    upa = ConstructionUPA.objects.select_for_update().get(pk=instance.pk)
    if upa.status != ConstructionUPA.Status.ACTIVE:
        raise ValidationError("Only Active Unit Price Analyses can be archived.")
    upa.status = ConstructionUPA.Status.ARCHIVED
    with construction_upa_lifecycle_write_scope():
        upa.save(update_fields=["status", "updated_at"])
    return upa


@transaction.atomic
def duplicate_construction_upa(instance, user=None):
    source = ConstructionUPA.objects.select_for_update().get(pk=instance.pk)
    if source.status not in {ConstructionUPA.Status.ACTIVE, ConstructionUPA.Status.ARCHIVED}:
        raise ValidationError("Only Active or Archived Unit Price Analyses can be duplicated.")
    base_name = f"{source.name} (Copy)"
    name = base_name
    suffix = 2
    while ConstructionUPA.objects.filter(company_id=source.company_id, name=name).exists():
        name = f"{base_name} {suffix}"
        suffix += 1
    duplicate = ConstructionUPA.objects.create(
        company=source.company,
        name=name,
        description=source.description,
        work_qty=source.work_qty,
        work_uom=source.work_uom,
        status=ConstructionUPA.Status.DRAFT,
    )
    lines = [
        ConstructionUPALine(
            upa=duplicate,
            sequence=line.sequence,
            cost_category=line.cost_category,
            input_type=line.input_type,
            product_id=line.product_id,
            job_position_id=line.job_position_id,
            vendor_id=line.vendor_id,
            work_package_id=line.work_package_id,
            description=line.description,
            ownership=line.ownership,
            pm_type=line.pm_type,
            shift_master_id=line.shift_master_id,
            effective_days=line.effective_days,
            planned_manpower=line.planned_manpower,
            labour_hours_per_day=line.labour_hours_per_day,
            quantity=line.quantity,
            unit=line.unit,
            unit_rate=line.unit_rate,
            amount=line.amount,
            notes=line.notes,
        )
        for line in source.lines.all().iterator(chunk_size=ORM_CHUNK_SIZE)
    ]
    if lines:
        ConstructionUPALine.objects.bulk_create(lines, batch_size=ORM_CHUNK_SIZE)
    return recalculate_upa(duplicate.pk)


@transaction.atomic
def record_job_order_progress(job_order_id, recorded_by, *, entry_mode, value, log_date=None, weather="", notes="", evidence=None):
    """Record the HMX Log Progress wizard's quantity/percentage modes."""
    job_order = ConstructionJobOrder.objects.select_for_update().get(pk=job_order_id)
    if job_order.status not in {"draft", "planned", "in_progress"}:
        raise ValidationError("Progress can only be logged for a Draft, Planned, or In Progress Job Order.")
    try:
        value = Decimal(str(value)) if value not in (None, "") else ZERO
    except Exception as exc:
        raise ValidationError("Progress input must be a valid number.") from exc
    previous_quantity = job_order.completed_quantity or ZERO
    planned_quantity = job_order.planned_quantity or ZERO
    if entry_mode == "percentage":
        from decimal import ROUND_HALF_UP

        if planned_quantity <= ZERO:
            raise ValidationError("Planned Quantity must be greater than 0 to log progress by percentage.")
        target = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if target < ZERO or target > HUNDRED:
            raise ValidationError("Target progress must be between 0 and 100%.")
        current_progress = (
            previous_quantity / planned_quantity * HUNDRED
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        target_quantity = (planned_quantity * target / HUNDRED).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if target < current_progress or target_quantity < previous_quantity:
            raise ValidationError(
                f"Target progress ({target}%) cannot be lower than the current progress ({current_progress}%)."
            )
        if target == current_progress and target_quantity <= previous_quantity:
            raise ValidationError(
                f"Target progress equals the current progress ({current_progress}%). Enter a higher target."
            )
        delta_quantity = target_quantity - previous_quantity
        if delta_quantity <= ZERO:
            raise ValidationError(
                f"Target {target}% rounds to the current quantity {previous_quantity} at 2 decimal places."
            )
        completed_quantity = target_quantity
        progress = (completed_quantity / planned_quantity * HUNDRED).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        input_percentage = target
    elif entry_mode == "quantity":
        if value <= ZERO:
            raise ValidationError("Quantity must be greater than 0.")
        delta_quantity = value
        completed_quantity = previous_quantity + delta_quantity
        progress = min(
            (completed_quantity / planned_quantity * HUNDRED) if planned_quantity else ZERO,
            HUNDRED,
        )
        input_percentage = None
    else:
        raise ValidationError("Entry mode must be quantity or percentage.")

    if evidence:
        evidence_name = str(getattr(evidence, "name", ""))
        extension = Path(evidence_name).suffix.lower()
        if extension not in CONSTRUCTION_PROGRESS_EVIDENCE_EXTENSIONS:
            raise ValidationError("Evidence file type not allowed. Allowed types: PDF, XLSX, JPG, PNG.")
        if int(getattr(evidence, "size", 0) or 0) > MAX_CONSTRUCTION_PROGRESS_EVIDENCE_BYTES:
            raise ValidationError("Evidence file size must not exceed 5 MB.")

    cumulative_quantity = completed_quantity
    log = ConstructionProgressLog.objects.create(
        job_order=job_order,
        log_date=log_date or timezone.localdate(),
        entry_mode=entry_mode,
        input_percentage=input_percentage,
        progress=progress,
        completed_quantity=delta_quantity,
        cumulative_quantity=cumulative_quantity,
        evidence=evidence,
        weather=weather,
        notes=notes,
        recorded_by=recorded_by,
    )
    job_order.completed_quantity = cumulative_quantity
    job_order.progress = progress
    update_fields = ["completed_quantity", "progress", "updated_at"]
    if progress >= HUNDRED:
        job_order.actual_end = log.log_date
        update_fields.append("actual_end")
    if job_order.status == "planned":
        job_order.status = "in_progress"
        update_fields.append("status")
    if job_order.actual_start is None:
        job_order.actual_start = log.log_date
        update_fields.append("actual_start")
    if progress >= HUNDRED:
        job_order.status = "done"
        update_fields.append("status")
    job_order.save(update_fields=update_fields)
    return log


def record_job_order_progress_action(instance, user, entry_mode, value, log_date=None, weather="", notes="", evidence=None):
    configured_mode = instance.progress_entry_mode or "quantity"
    if entry_mode and entry_mode != configured_mode:
        raise ValidationError(
            "The Job Order progress entry mode changed. Close this dialog and open Log Progress again."
        )
    parsed_date = None
    if log_date:
        try:
            parsed_date = date.fromisoformat(str(log_date))
        except ValueError as exc:
            raise ValidationError("Log Date must be a valid date.") from exc
    record_job_order_progress(
        instance.pk,
        user,
        entry_mode=configured_mode,
        value=value,
        log_date=parsed_date,
        weather=weather,
        notes=notes,
        evidence=evidence,
    )
    return ConstructionJobOrder.objects.get(pk=instance.pk)


@transaction.atomic
def confirm_job_order_action(instance, user, actual_start_date=""):
    job_order = ConstructionJobOrder.objects.select_for_update().get(pk=instance.pk)
    if job_order.status != "draft":
        raise ValidationError("Only a Draft Job Order can be confirmed.")
    if not actual_start_date:
        raise ValidationError("Actual Start Date is required to confirm the Job Order.")
    try:
        actual_start = date.fromisoformat(str(actual_start_date))
    except ValueError as exc:
        raise ValidationError("Actual Start Date must be a valid date.") from exc
    if actual_start > timezone.localdate():
        raise ValidationError("Actual Start Date cannot be in the future.")
    if job_order.planned_quantity <= ZERO:
        raise ValidationError("Plan Qty must be greater than 0 to confirm the Job Order.")
    _validate_job_order_progression(job_order.pk, "confirm")
    snapshot_job_order_labour_rates(job_order.pk)
    job_order.status = "in_progress"
    job_order.actual_start = actual_start
    job_order.save(update_fields=["status", "actual_start", "updated_at"])
    return job_order


@transaction.atomic
def complete_job_order_action(instance, user, actual_end_date="", completion_note="", force=False):
    job_order = ConstructionJobOrder.objects.select_for_update().get(pk=instance.pk)
    if job_order.status != "in_progress":
        raise ValidationError("Only an In Progress Job Order can be completed.")
    if not force and (job_order.progress or ZERO) < HUNDRED:
        raise ValidationError("Job Order can be completed only after progress reaches 100%.")
    if force and (job_order.progress or ZERO) < HUNDRED and not (completion_note or "").strip():
        raise ValidationError("Completion Note is required when force completing a Job Order.")
    parsed_end = timezone.localdate()
    if actual_end_date:
        try:
            parsed_end = date.fromisoformat(str(actual_end_date))
        except ValueError as exc:
            raise ValidationError("Actual End Date must be a valid date.") from exc
    if job_order.actual_start and parsed_end < job_order.actual_start:
        raise ValidationError("Actual End Date cannot be before Actual Start Date.")
    job_order.status = "complete"
    job_order.actual_end = parsed_end
    update_fields = ["status", "actual_end", "updated_at"]
    if completion_note:
        job_order.notes = f"{job_order.notes}\n{completion_note}".strip()
        update_fields.append("notes")
    job_order.save(update_fields=update_fields)
    return job_order


def force_complete_job_order_action(instance, user, actual_end_date="", completion_note=""):
    return complete_job_order_action(
        instance, user, actual_end_date=actual_end_date, completion_note=completion_note, force=True
    )


def _upa_resource_snapshot(line):
    return {
        "id": line.pk,
        "sequence": line.sequence,
        "cost_category": line.cost_category,
        "input_type": line.input_type,
        "product_id": line.product_id,
        "job_position_id": line.job_position_id,
        "vendor_id": line.vendor_id,
        "work_package_id": line.work_package_id,
        "description": line.description,
        "ownership": line.ownership,
        "pm_type": line.pm_type,
        "shift_master_id": line.shift_master_id,
        "effective_days": line.effective_days,
        "planned_manpower": line.planned_manpower,
        "labour_hours_per_day": str(line.labour_hours_per_day or ZERO),
        "quantity": str(line.quantity or ZERO),
        "unit": line.unit,
        "unit_rate": str(line.unit_rate or ZERO),
        "amount": str(line.amount or ZERO),
        "notes": line.notes,
    }


@transaction.atomic
def attach_upa_to_cost_sheet_item(cost_sheet_item_id, upa_id, coefficient, user=None):
    item = (
        ConstructionCostSheetItem.objects.select_for_update()
        .select_related("cost_sheet__project__company")
        .get(pk=cost_sheet_item_id)
    )
    upa = ConstructionUPA.objects.select_for_update().prefetch_related("lines").get(pk=upa_id)
    coefficient = (
        Decimal(str(coefficient))
        if coefficient not in (None, "")
        else ((item.quantity or ZERO) / upa.work_qty if upa.work_qty else ZERO)
    )
    if item.cost_sheet.status != "draft":
        raise ValidationError("UPA can only be attached while the Cost Sheet is Draft.")
    if upa.status != ConstructionUPA.Status.ACTIVE:
        raise ValidationError("Only an Active UPA can be attached to a Cost Sheet.")
    if upa.company_id != item.cost_sheet.project.company_id:
        raise ValidationError("UPA and Cost Sheet must belong to the same company.")
    if coefficient <= ZERO:
        raise ValidationError("UPA coefficient must be greater than zero.")
    if ConstructionUPAAttachment.objects.filter(upa_id=upa.pk, cost_sheet_item_id=item.pk).exists():
        raise ValidationError("This UPA is already attached to the Cost Sheet item.")
    lines = list(upa.lines.all().order_by("sequence", "id"))
    attachment = ConstructionUPAAttachment.objects.create(
        upa=upa,
        cost_sheet_item=item,
        company=item.cost_sheet.project.company,
        initial_coefficient=coefficient,
        upa_coefficient=coefficient,
        snapshot_name=upa.name,
        snapshot_work_qty=upa.work_qty,
        snapshot_work_uom=upa.work_uom,
        snapshot_work_uom_ratio=Decimal("1"),
        snapshot_wbs_qty=item.quantity,
        snapshot_wbs_uom=item.unit,
        snapshot_wbs_uom_ratio=Decimal("1"),
        snapshot_converted_qty=item.quantity,
        snapshot_amount=upa.amount,
        snapshot_lines=[_upa_resource_snapshot(line) for line in lines],
    )
    resources = []
    for line in lines:
        quantity = (line.quantity or ZERO) * coefficient
        resources.append(
            ConstructionCostSheetResource(
                cost_sheet_item=item,
                upa_attachment=attachment,
                upa_line_ref=line,
                sequence=line.sequence,
                cost_category=line.cost_category,
                input_type=line.input_type,
                product_id=line.product_id,
                job_position_id=line.job_position_id,
                vendor_id=line.vendor_id,
                work_package_id=line.work_package_id,
                description=line.description,
                unit=line.unit,
                pm_type=line.pm_type,
                shift_master_id=line.shift_master_id,
                effective_days=line.effective_days,
                planned_manpower=line.planned_manpower,
                labour_hours_per_day=line.labour_hours_per_day,
                quantity=quantity,
                unit_rate=line.unit_rate,
                revised_cost=quantity * (line.unit_rate or ZERO),
                ownership=line.ownership,
                notes=line.notes,
            )
        )
    if resources:
        ConstructionCostSheetResource.objects.bulk_create(resources, batch_size=ORM_CHUNK_SIZE)
    attachment.subtotal = sum((resource.revised_cost for resource in resources), ZERO)
    attachment.save(update_fields=["subtotal", "updated_at"])
    recalculate_cost_sheet(item.cost_sheet_id)
    return attachment


@transaction.atomic
def update_upa_attachment_coefficient(attachment_id, coefficient, user=None):
    attachment = (
        ConstructionUPAAttachment.objects.select_for_update()
        .select_related("upa", "cost_sheet_item__cost_sheet")
        .get(pk=attachment_id)
    )
    coefficient = Decimal(str(coefficient or ZERO))
    if attachment.cost_sheet_item.cost_sheet.status != "draft":
        raise ValidationError("UPA coefficient can only be changed while the Cost Sheet is Draft.")
    if coefficient <= ZERO:
        raise ValidationError("UPA coefficient must be greater than zero.")
    resources = list(
        ConstructionCostSheetResource.objects.select_for_update().filter(upa_attachment_id=attachment.pk)
    )
    source_by_id = {line.pk: line for line in attachment.upa.lines.all().order_by("sequence", "id")}
    source_by_sequence = {line.sequence: line for line in source_by_id.values()}
    changed = []
    for resource in resources:
        source = source_by_id.get(resource.upa_line_ref_id) or source_by_sequence.get(resource.sequence)
        if source is None:
            continue
        resource.quantity = (source.quantity or ZERO) * coefficient
        resource.revised_cost = resource.quantity * (resource.unit_rate or ZERO)
        changed.append(resource)
    if changed:
        ConstructionCostSheetResource.objects.bulk_update(changed, ["quantity", "revised_cost", "updated_at"], batch_size=ORM_CHUNK_SIZE)
    attachment.upa_coefficient = coefficient
    attachment.subtotal = sum((resource.revised_cost for resource in changed), ZERO)
    with construction_upa_generator_write_scope():
        attachment.save(update_fields=["upa_coefficient", "subtotal", "updated_at"])
    recalculate_cost_sheet(attachment.cost_sheet_item.cost_sheet_id)
    return attachment


@transaction.atomic
def detach_upa_from_cost_sheet_item(attachment_id, user=None):
    attachment = (
        ConstructionUPAAttachment.objects.select_for_update()
        .select_related("cost_sheet_item__cost_sheet")
        .get(pk=attachment_id)
    )
    if attachment.cost_sheet_item.cost_sheet.status != "draft":
        raise ValidationError("UPA can only be detached while the Cost Sheet is Draft.")
    cost_sheet_id = attachment.cost_sheet_item.cost_sheet_id
    ConstructionCostSheetResource.objects.filter(upa_attachment_id=attachment.pk).delete()
    with construction_upa_generator_write_scope():
        attachment.delete()
    recalculate_cost_sheet(cost_sheet_id)
    return cost_sheet_id


def save_construction_cost_sheet_attachments(cost_sheet, formset, user):
    """Persist direct Cost Sheet attachment rows with the request actor."""
    for form in formset.forms:
        if not form.has_changed():
            continue
        attachment = form.save(commit=False)
        if form.cleaned_data.get("DELETE"):
            if attachment.pk:
                attachment.delete()
            continue
        attachment.cost_sheet = cost_sheet
        attachment.uploaded_by = user
        attachment.save()
    return cost_sheet


def save_cost_sheet_items_with_upa(cost_sheet, formset, user):
    """Save WBS rows and mirror the selected UPA into generated resources."""
    instances = formset.save(commit=False)
    for deleted in formset.deleted_objects:
        deleted.delete()
    for item in instances:
        item.save()
    if cost_sheet.status != "draft":
        return cost_sheet
    items = list(
        cost_sheet.items.select_related("upa_pick").prefetch_related("upa_attachments").iterator(
            chunk_size=ORM_CHUNK_SIZE
        )
    )
    for item in items:
        attachments = list(item.upa_attachments.all())
        selected = item.upa_pick
        if selected:
            matching = next((row for row in attachments if row.upa_id == selected.pk), None)
            for row in attachments:
                if matching is None or row.pk != matching.pk:
                    detach_upa_from_cost_sheet_item(row.pk, user)
            coefficient = item.upa_pick_coefficient
            if matching is None:
                attach_upa_to_cost_sheet_item(item.pk, selected.pk, coefficient, user)
            elif coefficient not in (None, ""):
                update_upa_attachment_coefficient(matching.pk, coefficient, user)
        else:
            for row in attachments:
                detach_upa_from_cost_sheet_item(row.pk, user)
    recalculate_cost_sheet(cost_sheet.pk)
    return cost_sheet


def create_construction_cost_sheet_attachment(*, file, name, user, cost_sheet=None, cost_sheet_item=None, cost_sheet_resource=None, mime_type=""):
    """Create an attachment against the Cost Sheet, WBS item, or resource scope."""
    attachment = ConstructionCostSheetAttachment(
        cost_sheet=cost_sheet,
        cost_sheet_item=cost_sheet_item,
        cost_sheet_resource=cost_sheet_resource,
        name=name,
        file=file,
        mime_type=mime_type,
        uploaded_by=user,
    )
    attachment.save()
    return attachment


def _construction_attachment_file_type(name):
    extension = Path(name or "").suffix.lower()
    if extension in CONSTRUCTION_ATTACHMENT_IMAGE_EXTENSIONS:
        return "image"
    if extension == ".pdf":
        return "pdf"
    if extension in CONSTRUCTION_ATTACHMENT_SPREADSHEET_EXTENSIONS:
        return "spreadsheet"
    if extension in CONSTRUCTION_ATTACHMENT_DOCUMENT_EXTENSIONS:
        return "document"
    return "other"


def _construction_wbs_path(item, item_by_id):
    parts = []
    seen = set()
    cursor = item
    while cursor and cursor.pk not in seen:
        seen.add(cursor.pk)
        parts.append(cursor.description or cursor.wbs_code or str(cursor.pk))
        cursor = item_by_id.get(cursor.parent_item_id)
    return list(reversed(parts))


def build_construction_cost_sheet_attachment_index(
    cost_sheet,
    *,
    offset=0,
    limit=None,
    search=None,
    source_type=None,
    file_type=None,
):
    """Return the HMX read-only attachment index for one Cost Sheet.

    Direct Cost Sheet files and nested WBS/resource files are returned once,
    with source metadata and deterministic pagination. The index does not
    mutate the document and keeps all relationship loading bounded.
    """
    items = list(
        ConstructionCostSheetItem.objects.filter(cost_sheet_id=cost_sheet.pk)
        .only("id", "parent_item_id", "description", "wbs_code")
        .order_by("sequence", "pk")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    item_by_id = {item.pk: item for item in items}
    resources = list(
        ConstructionCostSheetResource.objects.filter(cost_sheet_item_id__in=item_by_id)
        .only("id", "cost_sheet_item_id", "description")
        .order_by("cost_sheet_item_id", "sequence", "pk")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )
    resource_by_id = {resource.pk: resource for resource in resources}
    attachments = list(
        ConstructionCostSheetAttachment.objects.filter(
            Q(cost_sheet_id=cost_sheet.pk)
            | Q(cost_sheet_item_id__in=item_by_id)
            | Q(cost_sheet_resource_id__in=resource_by_id)
        )
        .select_related("uploaded_by")
        .order_by("-created_at", "-pk")
        .iterator(chunk_size=ORM_CHUNK_SIZE)
    )

    rows = []
    for attachment in attachments:
        if attachment.cost_sheet_resource_id:
            resource = resource_by_id.get(attachment.cost_sheet_resource_id)
            if resource is None:
                continue
            item = item_by_id.get(resource.cost_sheet_item_id)
            if item is None:
                continue
            row_source_type = "resource_line"
            source_name = resource.description
            resource_name = source_name
            source_model = ConstructionCostSheetResource._meta.label_lower
            source_id = resource.pk
            path_parts = _construction_wbs_path(item, item_by_id)
        elif attachment.cost_sheet_item_id:
            item = item_by_id.get(attachment.cost_sheet_item_id)
            if item is None:
                continue
            row_source_type = "wbs_item"
            source_name = item.description or item.wbs_code
            resource_name = None
            source_model = ConstructionCostSheetItem._meta.label_lower
            source_id = item.pk
            path_parts = _construction_wbs_path(item, item_by_id)
        else:
            row_source_type = "cost_sheet"
            source_name = str(cost_sheet)
            resource_name = None
            source_model = ConstructionCostSheet._meta.label_lower
            source_id = cost_sheet.pk
            path_parts = []

        name = attachment.name or (Path(attachment.file.name).name if attachment.file else "")
        extension = Path(name).suffix.lower()
        rows.append({
            "id": attachment.pk,
            "name": name,
            "mime_type": attachment.mime_type or mimetypes.guess_type(name)[0] or "",
            "file_size": attachment.file_size,
            "created_at": attachment.created_at,
            "created_by_name": str(attachment.uploaded_by) if attachment.uploaded_by else None,
            "res_model": source_model,
            "res_id": source_id,
            "source_type": row_source_type,
            "source_name": source_name,
            "wbs_path": " > ".join(path_parts) if path_parts else None,
            "wbs_path_parts": path_parts,
            "resource_name": resource_name,
            "file_type": _construction_attachment_file_type(name),
            "extension_label": extension[1:].upper() if extension else "FILE",
        })

    kpis = {
        "total_attachments": len(rows),
        "cost_sheet": sum(row["source_type"] == "cost_sheet" for row in rows),
        "wbs_items": sum(row["source_type"] == "wbs_item" for row in rows),
        "resource_lines": sum(row["source_type"] == "resource_line" for row in rows),
        "source_scopes": len({(row["res_model"], row["res_id"]) for row in rows}),
    }
    filtered = rows
    if source_type:
        filtered = [row for row in filtered if row["source_type"] == source_type]
    if file_type:
        filtered = [row for row in filtered if row["file_type"] == file_type]
    if search:
        needle = str(search).lower()
        filtered = [
            row for row in filtered
            if needle in (row["name"] or "").lower()
            or needle in (row["source_name"] or "").lower()
            or needle in (row["wbs_path"] or "").lower()
        ]
    page_limit = min(int(limit or CONSTRUCTION_ATTACHMENT_INDEX_PAGE_SIZE), 100)
    page_offset = max(int(offset or 0), 0)
    return {
        "cost_sheet_id": cost_sheet.pk,
        "status": cost_sheet.status,
        "total": len(filtered),
        "offset": page_offset,
        "limit": page_limit,
        "kpis": kpis,
        "records": filtered[page_offset:page_offset + page_limit],
    }


def construction_cost_sheet_context(instance, user=None):
    return {
        "cost_sheet_attachment_index": build_construction_cost_sheet_attachment_index(instance),
        "job_order_generation_preview": preview_construction_job_order_generation(instance.pk),
    }


def handle_document_save(entity, instance, user):
    handlers = {
        "construction-boqs": recalculate_boq,
        "construction-cost-sheets": recalculate_cost_sheet,
        "construction-budget-changes": recalculate_budget_change,
        "construction-subcontract-job-orders": recalculate_subcontract_progress,
        "construction-quantity-surveys": refresh_quantity_survey,
        "construction-progressive-claims": recalculate_claim,
        "construction-upas": recalculate_upa,
    }
    handler = handlers.get(entity)
    return handler(instance.pk) if handler else instance


def handle_document_action(entity, instance, action, user):
    # HMX lifecycle guards.  The generic view has already assigned the target
    # status in memory; these checks deliberately read the locked database row
    # so side effects cannot bypass source, quantity, or completion rules.
    if entity == "construction-boqs" and action in {"in-progress", "complete"}:
        _validate_boq_progression(instance.pk, action)
    if entity == "construction-cost-sheets" and action in {"in-progress", "complete"}:
        _validate_cost_sheet_progression(instance.pk, action)
    if entity == "construction-job-orders" and action in {"confirm", "complete"}:
        _validate_job_order_progression(instance.pk, action)
    if entity == "construction-job-orders" and action == "confirm":
        snapshot_job_order_labour_rates(instance.pk)
    if entity == "construction-quantity-surveys" and action in {"confirm", "approve"}:
        _validate_quantity_survey_progression(instance.pk, action)
    if entity == "construction-progressive-claims" and action in {"approve", "confirm", "certify"}:
        _validate_claim_progression(instance.pk, action)
    if entity == "construction-resource-actualizations" and action in {"validate", "confirm", "submit"}:
        actualization = recalculate_resource_actualization(instance.pk)
        if action in {"confirm", "submit"} and actualization.status != "validated":
            raise ValidationError("Validate the Resource Actualization before confirming or submitting it.")
    if entity == "construction-upas" and action == "activate":
        return activate_construction_upa(instance, user)
    if entity == "construction-upas" and action == "archive":
        return archive_construction_upa(instance, user)
    if entity == "construction-upas" and action == "duplicate":
        return duplicate_construction_upa(instance, user)
    if entity == "construction-labour-cost-rates" and action == "archive":
        rate = ConstructionLabourCostRate.objects.select_for_update().get(pk=instance.pk)
        rate.active = False
        rate.rate_source = ConstructionLabourCostRate.RateSource.ARCHIVED
        rate.save(update_fields=["active", "rate_source", "updated_at"])
        return rate
    if entity == "construction-timesheets" and action == "submit":
        if not ConstructionTimesheet.objects.filter(pk=instance.pk, lines__isnull=False).exists():
            raise ValidationError("Cannot submit a Construction Timesheet with no Activity Logs.")
    if entity == "construction-boq-imports" and action == "validate":
        return validate_boq_import(instance.pk)
    if entity == "construction-boq-imports" and action == "import":
        return execute_boq_import(instance.pk)
    if entity == "construction-opening-balance-imports" and action == "execute":
        return execute_opening_balance_import(instance.pk)
    if entity == "construction-boqs" and action == "recompute":
        return recalculate_boq(instance.pk)
    if entity == "construction-boqs" and action == "amend":
        return amend_construction_boq(instance.pk, user, reason="")
    if entity == "construction-cost-sheets" and action == "load-boq":
        return load_cost_sheet_from_boq(instance.pk)
    if entity == "construction-cost-sheets" and action == "generate-job-orders":
        return generate_job_orders_from_cost_sheet(instance.pk, user)
    if entity == "construction-cost-sheets" and action == "recompute":
        return recalculate_cost_sheet(instance.pk)
    if entity == "construction-budget-changes" and action in {"approve", "confirm"}:
        apply_budget_change(instance.pk)
        return recalculate_budget_change(instance.pk)
    if entity == "construction-quantity-surveys" and action == "refresh":
        refresh_quantity_survey(instance.pk)
        return instance
    if entity == "construction-progressive-claims" and action in {"recompute", "certify"}:
        return recalculate_claim(instance.pk)
    if entity == "construction-progressive-claims" and action == "invoice":
        return create_claim_invoice(instance.pk)
    if entity == "construction-contracts" and action == "create-dp-invoices":
        return create_contract_down_payment_invoices(instance.pk)
    if entity == "construction-contracts" and action == "release-retention-1":
        return create_contract_retention_invoice(instance.pk, 1)
    if entity == "construction-contracts" and action == "release-retention-2":
        return create_contract_retention_invoice(instance.pk, 2)
    if entity == "construction-material-demands" and action == "create-purchase-request":
        create_purchase_request_from_demand(instance.pk, user)
        return instance
    if entity == "construction-material-demands" and action == "create-transfer":
        return create_construction_inventory_transfer_from_demand_action(
            instance, user, source_warehouse_id=None
        )
    if entity == "construction-inventory-transfers" and action == "create-backorder":
        return create_construction_inventory_transfer_backorder_action(instance, user)
    if entity == "construction-inventory-transfers" and action == "complete":
        return post_inventory_transfer(instance.pk, user)
    if entity == "construction-accounting-postings" and action == "post":
        return post_construction_accounting(instance.pk)
    if entity == "construction-project-account-settings" and action == "snapshot":
        snapshot_project_accounts(instance.project_id)
    return instance
