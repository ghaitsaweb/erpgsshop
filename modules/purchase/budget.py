"""Purchase-owned budget reservation and commitment adapter.

The local ProductBudget is intentionally simpler than HMX's header/line
budget engine.  This adapter preserves the important cross-document contract:
Purchase Requests hold budget, Purchase Orders take only the quantity/value
they actually source, and cancellation/closure releases only the amount that
is no longer economically committed.
"""

from collections import defaultdict
from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    ApprovalStatus,
    ProductBudget,
    ProductBudgetMovement,
    PurchaseBudgetCommitment,
    PurchaseBudgetReservation,
    PurchaseOrderLinePricingProvenance,
    PurchaseRequest,
    PurchaseRequestLine,
)


ZERO = Decimal("0")
MAX_BUDGET_LINES = 500


def _money(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _bounded(rows, label):
    rows = list(rows)
    if len(rows) > MAX_BUDGET_LINES:
        raise ValidationError(f"{label} exceeds the {MAX_BUDGET_LINES}-line budget limit.")
    return rows


def _locked_budgets(budget_ids, label="Product Budgets"):
    return {
        budget.pk: budget
        for budget in _bounded(
            ProductBudget.objects.select_for_update()
            .filter(pk__in=sorted(set(budget_ids)))
            .order_by("pk")[: MAX_BUDGET_LINES + 1],
            label,
        )
    }


def _movement(budget, movement_type, amount, reference, actor=None, *, notes=""):
    amount = _money(amount)
    if amount <= ZERO:
        return None
    return ProductBudgetMovement.objects.create(
        budget=budget,
        movement_type=movement_type,
        reference=f"{reference}-{uuid4().hex[:10]}",
        movement_date=timezone.localdate(),
        amount=amount,
        status=ApprovalStatus.APPROVED,
        requested_by=actor,
        approved_by=actor,
        notes=notes,
    )


def _assert_available(budget, amount):
    amount = _money(amount)
    if amount <= ZERO or budget.allow_overbudget:
        return
    if amount > budget.available_amount:
        raise ValidationError(
            f"Budget for {budget.product} has only {budget.available_amount} available; "
            f"{amount} is required."
        )


def _request_amounts(lines):
    amounts = defaultdict(Decimal)
    for line in lines:
        quantity = line.approved_quantity if line.approved_quantity > ZERO else line.quantity
        amount = _money(quantity * line.estimated_unit_price)
        if line.product_id and amount > ZERO:
            amounts[line.product_id] += amount
    return {product_id: _money(amount) for product_id, amount in amounts.items() if amount > ZERO}


def _budgets_for_products(company_id, year, product_ids, *, lock=True):
    queryset = ProductBudget.objects.filter(
        company_id=company_id,
        year=year,
        product_id__in=sorted(set(product_ids)),
        active=True,
    ).select_related("product").order_by("pk")
    if lock:
        queryset = queryset.select_for_update()
    return {budget.product_id: budget for budget in queryset}


def _reconcile_request_reservation(locked_request, budget, desired, actor):
    reservation = (
        PurchaseBudgetReservation.objects.select_for_update()
        .filter(purchase_request_id=locked_request.pk, budget_id=budget.pk)
        .first()
    )
    current = reservation.amount if reservation and reservation.status == PurchaseBudgetReservation.Status.RESERVED else ZERO
    desired = _money(desired)
    delta = desired - current
    if delta > ZERO:
        _assert_available(budget, delta)
        budget.reserved_amount += delta
        _movement(
            budget,
            ProductBudgetMovement.MovementType.RESERVE,
            delta,
            f"PR-{locked_request.pk}-reserve",
            actor,
            notes="Purchase Request budget reservation",
        )
    elif delta < ZERO:
        release = min(-delta, budget.reserved_amount)
        budget.reserved_amount -= release
        _movement(
            budget,
            ProductBudgetMovement.MovementType.RELEASE,
            release,
            f"PR-{locked_request.pk}-release",
            actor,
            notes="Purchase Request budget reservation reconciliation",
        )

    if reservation is None:
        if desired <= ZERO:
            return
        reservation = PurchaseBudgetReservation(
            purchase_request=locked_request,
            budget=budget,
            amount=desired,
            status=PurchaseBudgetReservation.Status.RESERVED,
        )
        reservation.save()
    else:
        reservation.amount = desired
        reservation.status = (
            PurchaseBudgetReservation.Status.RESERVED
            if desired > ZERO
            else PurchaseBudgetReservation.Status.RELEASED
        )
        if desired <= ZERO:
            reservation.released_at = timezone.now()
            reservation.release_reason = "reconciled"
        reservation.save(
            update_fields=["amount", "status", "released_at", "release_reason", "updated_at"]
        )
    budget.save(update_fields=["reserved_amount", "updated_at"])


@transaction.atomic
def reserve_purchase_request_budget(purchase_request, actor=None):
    """Create or reconcile one PR's budget holds; retries are idempotent."""

    locked = PurchaseRequest.objects.select_for_update().get(pk=purchase_request.pk)
    lines = _bounded(
        PurchaseRequestLine.objects.select_for_update()
        .filter(request_id=locked.pk)
        .order_by("pk")[: MAX_BUDGET_LINES + 1],
        "Purchase Request",
    )
    desired_by_product = _request_amounts(lines)
    budgets = _budgets_for_products(
        locked.company_id,
        locked.request_date.year,
        desired_by_product,
    )
    for product_id, desired in desired_by_product.items():
        budget = budgets.get(product_id)
        if budget is not None:
            _reconcile_request_reservation(locked, budget, desired, actor or locked.requestor)
    return locked


@transaction.atomic
def release_purchase_request_budget(purchase_request, actor=None, *, reason="cancelled"):
    locked = PurchaseRequest.objects.select_for_update().get(pk=purchase_request.pk)
    reservations = _bounded(
        PurchaseBudgetReservation.objects.select_for_update()
        .filter(
            purchase_request_id=locked.pk,
            status=PurchaseBudgetReservation.Status.RESERVED,
            amount__gt=ZERO,
        )
        .order_by("budget_id", "pk")[: MAX_BUDGET_LINES + 1],
        "Purchase Request budget reservations",
    )
    budgets_by_id = _locked_budgets(
        [reservation.budget_id for reservation in reservations],
        "Purchase Request budgets",
    )
    for reservation in reservations:
        budget = budgets_by_id.get(reservation.budget_id)
        if budget is None:
            raise ValidationError("A Purchase Request budget reservation points to a missing budget.")
        amount = min(reservation.amount, budget.reserved_amount)
        budget.reserved_amount -= amount
        budget.save(update_fields=["reserved_amount", "updated_at"])
        reservation.status = PurchaseBudgetReservation.Status.RELEASED
        reservation.amount = ZERO
        reservation.released_at = timezone.now()
        reservation.release_reason = reason[:80]
        reservation.save(update_fields=["status", "amount", "released_at", "release_reason", "updated_at"])
        _movement(
            budget,
            ProductBudgetMovement.MovementType.RELEASE,
            amount,
            f"PR-{locked.pk}-release",
            actor or locked.requestor,
            notes=f"Purchase Request budget release: {reason}",
        )
    return locked


def _order_budget_demands(order, lines):
    provenance = {
        row.order_line_id: row
        for row in PurchaseOrderLinePricingProvenance.objects.filter(order_line_id__in=[line.pk for line in lines])
        .select_related("purchase_request_line__request")
    }
    amounts = defaultdict(Decimal)
    source_requests = defaultdict(set)
    for line in lines:
        row = provenance.get(line.pk)
        if row and row.free_product:
            continue
        amount = _money(line.quantity * line.unit_price)
        if not line.product_id or amount <= ZERO:
            continue
        amounts[line.product_id] += amount
        if row and row.purchase_request_line_id:
            source_requests[line.product_id].add(row.purchase_request_line.request_id)
    return {key: _money(value) for key, value in amounts.items()}, source_requests


@transaction.atomic
def commit_purchase_order_budget(order, lines, actor=None):
    """Commit one PO once, taking only its value from existing PR holds."""

    if PurchaseBudgetCommitment.objects.filter(purchase_order_id=order.pk).exists():
        return order
    demands, source_requests = _order_budget_demands(order, lines)
    if not demands:
        return order
    budgets_by_product = _budgets_for_products(
        order.company_id,
        order.order_date.year,
        demands,
    )
    budget_ids = [budgets_by_product[product_id].pk for product_id in demands if product_id in budgets_by_product]
    reservations = _bounded(
        PurchaseBudgetReservation.objects.select_for_update()
        .filter(
            budget_id__in=budget_ids,
            purchase_request_id__in=sorted({request_id for ids in source_requests.values() for request_id in ids}),
            status=PurchaseBudgetReservation.Status.RESERVED,
            amount__gt=ZERO,
        )
        .order_by("budget_id", "purchase_request_id", "pk")[: MAX_BUDGET_LINES + 1],
        "Purchase Order budget reservations",
    ) if budget_ids else []
    reservations_by_key = defaultdict(list)
    for reservation in reservations:
        reservations_by_key[reservation.budget_id].append(reservation)

    commitment_rows = []
    for product_id, demand in demands.items():
        budget = budgets_by_product.get(product_id)
        if budget is None:
            continue
        covered = sum(
            (reservation.amount for reservation in reservations_by_key[budget.pk]
             if reservation.purchase_request_id in source_requests.get(product_id, set())),
            ZERO,
        )
        _assert_available(budget, max(demand - covered, ZERO))

    now = timezone.now()
    for product_id, demand in demands.items():
        budget = budgets_by_product.get(product_id)
        if budget is None:
            continue
        remaining = demand
        source_request_ids = source_requests.get(product_id, set())
        for reservation in reservations_by_key[budget.pk]:
            if remaining <= ZERO or reservation.purchase_request_id not in source_request_ids:
                continue
            taken = min(remaining, reservation.amount)
            reservation.amount -= taken
            reservation.status = (
                PurchaseBudgetReservation.Status.CONVERTED
                if reservation.amount <= ZERO
                else PurchaseBudgetReservation.Status.RESERVED
            )
            reservation.released_at = now
            reservation.release_reason = "converted_to_po"
            reservation.save(update_fields=["amount", "status", "released_at", "release_reason", "updated_at"])
            budget.reserved_amount -= taken
            remaining -= taken
        budget.committed_amount += demand
        budget.save(update_fields=["reserved_amount", "committed_amount", "updated_at"])
        source_request_id = next(iter(source_request_ids), None) if len(source_request_ids) == 1 else None
        commitment_rows.append(
            PurchaseBudgetCommitment(
                purchase_order=order,
                budget=budget,
                original_amount=demand,
                amount=demand,
                source_request_id=source_request_id,
            )
        )
        _movement(
            budget,
            ProductBudgetMovement.MovementType.COMMIT,
            demand,
            f"PO-{order.pk}-commit",
            actor,
            notes="Purchase Order budget commitment",
        )
    PurchaseBudgetCommitment.objects.bulk_create(
        commitment_rows,
        batch_size=MAX_BUDGET_LINES,
    )
    return order


@transaction.atomic
def release_purchase_order_budget(order, actor=None, *, reason="cancelled"):
    commitments = _bounded(
        PurchaseBudgetCommitment.objects.select_for_update()
        .filter(
            purchase_order_id=order.pk,
            status=PurchaseBudgetCommitment.Status.OPEN,
            amount__gt=ZERO,
        )
        .order_by("budget_id", "pk")[: MAX_BUDGET_LINES + 1],
        "Purchase Order budget commitments",
    )
    budgets_by_id = _locked_budgets(
        [commitment.budget_id for commitment in commitments],
        "Purchase Order budgets",
    )
    for commitment in commitments:
        budget = budgets_by_id.get(commitment.budget_id)
        if budget is None:
            raise ValidationError("A Purchase Order budget commitment points to a missing budget.")
        amount = min(commitment.amount, budget.committed_amount)
        budget.committed_amount -= amount
        budget.save(update_fields=["committed_amount", "updated_at"])
        commitment.amount = ZERO
        commitment.status = PurchaseBudgetCommitment.Status.RELEASED
        commitment.released_at = timezone.now()
        commitment.release_reason = reason[:80]
        commitment.save(update_fields=["amount", "status", "released_at", "release_reason", "updated_at"])
        _movement(
            budget,
            ProductBudgetMovement.MovementType.RELEASE,
            amount,
            f"PO-{order.pk}-release",
            actor,
            notes=f"Purchase Order budget release: {reason}",
        )
    return order


@transaction.atomic
def close_purchase_order_budget(order, actor=None):
    """Retain the received value and release the unreceived PO commitment."""

    commitments = _bounded(
        PurchaseBudgetCommitment.objects.select_for_update()
        .filter(purchase_order_id=order.pk, status=PurchaseBudgetCommitment.Status.OPEN)
        .order_by("budget_id", "pk")[: MAX_BUDGET_LINES + 1],
        "Purchase Order budget commitments",
    )
    if not commitments:
        return order
    lines = _bounded(
        list(order.lines.select_related("product").order_by("pk")[: MAX_BUDGET_LINES + 1]),
        "Purchase Order",
    )
    provenance = {
        row.order_line_id: row
        for row in PurchaseOrderLinePricingProvenance.objects.filter(order_line_id__in=[line.pk for line in lines])
    }
    received_by_product = defaultdict(Decimal)
    for line in lines:
        row = provenance.get(line.pk)
        if row and row.free_product:
            continue
        if line.quantity > ZERO and line.received_quantity > ZERO:
            received_by_product[line.product_id] += _money(
                line.quantity * line.unit_price * min(line.received_quantity / line.quantity, Decimal("1"))
            )
    budgets_by_id = _locked_budgets(
        [commitment.budget_id for commitment in commitments],
        "Purchase Order budgets",
    )
    for commitment in commitments:
        budget = budgets_by_id.get(commitment.budget_id)
        if budget is None:
            raise ValidationError("A Purchase Order budget commitment points to a missing budget.")
        retained = min(_money(received_by_product.get(budget.product_id, ZERO)), commitment.amount)
        release = commitment.amount - retained
        if release > ZERO:
            budget.committed_amount = max(ZERO, budget.committed_amount - release)
            _movement(
                budget,
                ProductBudgetMovement.MovementType.RELEASE,
                release,
                f"PO-{order.pk}-close-release",
                actor,
                notes="Purchase Order budget release for unreceived quantity",
            )
        budget.save(update_fields=["committed_amount", "updated_at"])
        commitment.amount = retained
        commitment.status = PurchaseBudgetCommitment.Status.CLOSED
        commitment.released_at = timezone.now()
        commitment.release_reason = "closed_received_value"
        commitment.save(update_fields=["amount", "status", "released_at", "release_reason", "updated_at"])
    return order
