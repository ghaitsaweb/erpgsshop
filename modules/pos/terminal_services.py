"""Transactional services used by the desktop POS terminal.

The generic ERP document form is useful for back-office maintenance, but a
cashier needs one atomic operation that owns the full retail/F&B lifecycle.
These services keep that lifecycle reusable for the web terminal, API clients,
and future hardware integrations.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import timedelta
import hashlib
import json
import uuid

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from modules.finance.models import POSOrderAccounting
from modules.finance.services import process_pos_order_accounting, reverse_pos_order_accounting

from core.models import Employee, StockMove

from .models import KitchenTicket, POSOrder, POSOrderLine, POSReturnLine, POSSession, RestaurantTable
from .realtime import publish_pos_event
from .retail_models import (
    EmployeeMealProgram,
    EmployeeMealProgramLine,
    EmployeeMealProgramRecord,
    EmployeeMealProgramRecordLine,
    KitchenTicketLine,
    POSCustomerQueueResetRule,
    POSCombo,
    POSHomeDeliveryFee,
    POSInternalConsumptionReason,
    POSInternalUsage,
    POSInternalUsageLine,
    POSInventoryTransfer,
    POSInventoryTransferLine,
    LoyaltyProgram,
    LoyaltyTier,
    LoyaltyTransaction,
    LoyaltyTierEvent,
    LoyaltyWelcomePoint,
    LoyaltyWallet,
    POSPayment,
    POSPaymentMethod,
    POSBankPayment,
    POSCashDrawerLog,
    POSCashMovement,
    POSDepositMovement,
    POSMemberDeposit,
    POSOutletOrder,
    POSOutletOrderLine,
    POSProductAvailability,
    POSProfile,
    POSPromotion,
    POSReservation,
    POSServiceCharge,
    POSTakeawayFee,
    POSStockDemand,
    POSStockDemandLine,
)


MONEY_QUANTUM = Decimal("0.01")
QTY_QUANTUM = Decimal("0.001")
_PRICELIST_UNSET = object()


def _decimal(value, *, field, minimum=None, quantum=None):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError({field: "Enter a valid number."}) from exc
    if minimum is not None and result < minimum:
        raise ValidationError({field: f"{field.replace('_', ' ').title()} must be at least {minimum}."})
    if quantum:
        result = result.quantize(quantum, rounding=ROUND_HALF_UP)
    return result


def _new_order_number():
    return f"POS-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:10].upper()}"


def _post_stock_move_once(*, product, warehouse, quantity, direction, reference, actor, note=""):
    quantity = _decimal(quantity, field="quantity", minimum=QTY_QUANTUM, quantum=QTY_QUANTUM)
    if quantity <= 0:
        return None
    existing = StockMove.objects.filter(
        product=product, warehouse=warehouse, reference=reference,
    ).first()
    if existing:
        return existing
    return StockMove.objects.create(
        company_id=product.company_id, product=product, warehouse=warehouse,
        direction=direction, quantity=quantity, reference=reference[:80],
        movement_date=timezone.localdate(), note=note[:2000], created_by=actor,
    )


def _is_stocked_pos_product(product):
    return product.product_type != Product.ProductType.SERVICE


def _post_pos_order_stock(order, *, direction, actor, reference_prefix, note):
    profile = order.session.register.profile
    if profile is None:
        raise ValidationError("Assign an active POS profile before posting stock.")
    for line in order.lines.select_related("product"):
        if not _is_stocked_pos_product(line.product):
            continue
        _post_stock_move_once(
            product=line.product,
            warehouse=profile.warehouse,
            quantity=line.quantity,
            direction=direction,
            reference=f"{reference_prefix}-{line.pk}",
            actor=actor,
            note=note,
        )


def _post_pos_return_stock(return_lines, *, order, actor):
    profile = order.session.register.profile
    if profile is None:
        raise ValidationError("Assign an active POS profile before posting returned stock.")
    for return_line in return_lines:
        product = return_line.source_line.product
        if not _is_stocked_pos_product(product):
            continue
        _post_stock_move_once(
            product=product,
            warehouse=profile.warehouse,
            quantity=return_line.quantity,
            direction=StockMove.Direction.IN,
            reference=f"POS-RETURN-{return_line.return_reference}-{return_line.pk}",
            actor=actor,
            note=f"POS return: {order.number}",
        )


def _payment_reversal_balances(order):
    """Return each positive tender and its still-refundable balance."""
    rows = []
    for payment in POSPayment.objects.filter(order=order).exclude(reference__startswith="REFUND-").select_related("payment_method"):
        reversed_amount = POSPayment.objects.filter(
            order=order, reference__startswith=f"REFUND-{order.number}-{payment.pk}",
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        remaining = max(Decimal("0"), (payment.amount + reversed_amount).quantize(MONEY_QUANTUM))
        rows.append((payment, remaining))
    return rows


def _active_pricelist(profile):
    today = timezone.localdate()
    return (
        profile.pricelists.filter(active=True)
        .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=today))
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=today))
        .prefetch_related("rules")
        .order_by("id")
        .first()
    )


def _terminal_unit_price(profile, product, quantity=Decimal("1"), pricelist=_PRICELIST_UNSET):
    """Resolve the first active profile pricelist rule for one terminal line."""
    if pricelist is _PRICELIST_UNSET:
        pricelist = _active_pricelist(profile)
    price = product.sale_price or Decimal("0")
    if not pricelist:
        return price.quantize(MONEY_QUANTUM)
    category_ids = set(product.pos_categories.values_list("pk", flat=True))
    for rule in pricelist.rules.all():
        if quantity < rule.minimum_quantity:
            continue
        if rule.apply_on == "product" and rule.product_id != product.pk:
            continue
        if rule.apply_on == "pos_category" and rule.pos_category_id not in category_ids:
            continue
        if rule.price_method == "fixed":
            price = rule.value
        elif rule.price_method == "discount":
            price = price - (price * rule.value / Decimal("100"))
        else:
            price = price + (price * rule.value / Decimal("100"))
        break
    return max(price, Decimal("0")).quantize(MONEY_QUANTUM)


def _resolve_combo_price(product, snapshot):
    if not snapshot:
        return None, {}
    try:
        combo_id = int(snapshot.get("combo_id"))
    except (TypeError, ValueError) as exc:
        raise ValidationError({"combo": "Select a valid combo."}) from exc
    combo = (
        POSCombo.objects.filter(pk=combo_id, product_id=product.pk, active=True)
        .prefetch_related("categories__lines__product")
        .first()
    )
    if combo is None:
        raise ValidationError({"combo": f"{product.name} is not an active combo."})
    selections = snapshot.get("selections") or {}
    normalized = {}
    total = combo.price
    for category in combo.categories.all():
        raw_ids = selections.get(str(category.pk), selections.get(category.pk, []))
        try:
            line_ids = {int(value) for value in raw_ids}
        except (TypeError, ValueError) as exc:
            raise ValidationError({"combo": f"Invalid choices for {category.name}."}) from exc
        if not category.minimum_pick <= len(line_ids) <= category.maximum_pick:
            raise ValidationError({"combo": f"Choose {category.minimum_pick} to {category.maximum_pick} items for {category.name}."})
        lines = {line.pk: line for line in category.lines.all()}
        if not line_ids.issubset(lines):
            raise ValidationError({"combo": f"Invalid choices for {category.name}."})
        normalized[str(category.pk)] = sorted(line_ids)
        total += sum((lines[line_id].additional_price for line_id in line_ids), Decimal("0"))
    return total.quantize(MONEY_QUANTUM), {"combo_id": combo.pk, "selections": normalized}


def _allocate_queue_number(profile):
    if not profile.allow_customer_queue:
        return ""
    locked_profile = POSProfile.objects.select_for_update().get(pk=profile.pk)
    rule = (
        POSCustomerQueueResetRule.objects.select_for_update()
        .filter(profile_id=locked_profile.pk)
        .first()
    )
    now = timezone.now()
    next_number = locked_profile.next_queue_number
    maximum = 10 ** locked_profile.queue_number_length - 1
    if rule:
        if locked_profile.queue_reset_method == "daily" and (
            not rule.last_reset_at or rule.last_reset_at.date() != timezone.localdate()
        ):
            rule.next_queue_number = rule.starting_queue_number
            rule.last_reset_at = now
            rule.save(update_fields=["next_queue_number", "last_reset_at", "updated_at"])
        next_number = rule.next_queue_number
        maximum = rule.maximum_queue_number
        rule.next_queue_number = rule.starting_queue_number if next_number >= maximum else next_number + 1
        rule.save(update_fields=["next_queue_number", "updated_at"])
    else:
        if locked_profile.queue_reset_method == "maximum" and next_number > maximum:
            next_number = 1
        locked_profile.next_queue_number = next_number + 1 if next_number < maximum else 1
        locked_profile.save(update_fields=["next_queue_number", "updated_at"])
    prefix = locked_profile.queue_prefix or "Q"
    return f"{prefix}-{next_number:0{locked_profile.queue_number_length}d}"


def _apply_terminal_charges(order, profile):
    subtotal = order.subtotal_amount or Decimal("0")
    service_charge = Decimal("0")
    if profile.allow_service_charge:
        config = POSServiceCharge.objects.filter(company_id=profile.company_id, active=True).first()
        if config:
            base = subtotal - order.discount_amount if config.calculation_base == "after_discount" else subtotal
            service_charge = config.value if config.charge_type == "fixed" else base * config.value / Decimal("100")
    order_charge = Decimal("0")
    if order.order_type == POSOrder.OrderType.TAKEAWAY and profile.allow_takeaway_fee:
        config = POSTakeawayFee.objects.filter(company_id=profile.company_id, active=True).first()
        if config:
            order_charge = config.amount if config.calculation_type == "fixed" else subtotal * config.amount / Decimal("100")
    elif order.order_type == POSOrder.OrderType.DELIVERY and profile.allow_home_delivery:
        config = POSHomeDeliveryFee.objects.filter(company_id=profile.company_id, active=True).first()
        if config:
            order_charge = config.amount if config.calculation_type != "percentage" else subtotal * config.amount / Decimal("100")
    order.service_charge_amount = max(service_charge, Decimal("0")).quantize(MONEY_QUANTUM)
    order.takeaway_fee_amount = max(order_charge, Decimal("0")).quantize(MONEY_QUANTUM)
    order.total = (
        subtotal - order.discount_amount + order.service_charge_amount
        + order.takeaway_fee_amount + order.tax_amount
    ).quantize(MONEY_QUANTUM)
    order.save(update_fields=["service_charge_amount", "takeaway_fee_amount", "total", "updated_at"])


def _promotion_applied_discount(*, profile, customer, items, promotion_code="", payment_method=None, existing_notes=""):
    """Evaluate automatic/coupon promotions and return discount plus reward lines."""
    now = timezone.now()
    promotions = POSPromotion.objects.filter(
        company_id=profile.company_id, active=True,
    ).filter(Q(start_at__isnull=True) | Q(start_at__lte=now)).filter(
        Q(end_at__isnull=True) | Q(end_at__gte=now)
    ).prefetch_related("criteria", "rules__rewards__product", "rules__rewards__add_on_lines__product").order_by("priority", "id")
    if promotion_code:
        promotions = promotions.filter(code__iexact=str(promotion_code).strip(), usage="coupon")
    else:
        promotions = promotions.filter(usage="automatic")
    pricelist = _active_pricelist(profile)
    cart_total = Decimal("0")
    for item in items:
        quantity = Decimal(str(item.get("quantity", 0)))
        combo_price, _ = _resolve_combo_price(item["product"], item.get("combo_snapshot"))
        unit_price = combo_price or _terminal_unit_price(profile, item["product"], quantity, pricelist=pricelist)
        cart_total += quantity * unit_price
    cart_quantity = sum((Decimal(str(item.get("quantity", 0))) for item in items), Decimal("0"))
    products = [item["product"] for item in items]
    total_discount = Decimal("0")
    applied_codes = []
    reward_items = []
    for promotion in promotions:
        if existing_notes and f"Promotion: {promotion.code}" in existing_notes:
            continue
        if promotion.profiles.exists() and not promotion.profiles.filter(pk=profile.pk).exists():
            continue
        if promotion.registered_member_required and customer is None:
            continue
        promotion_filter = Q(notes__icontains=f"Promotion: {promotion.code}") & ~Q(status=POSOrder.Status.CANCELLED)
        used_count = POSOrder.objects.filter(profile__company_id=profile.company_id).filter(promotion_filter).count()
        if promotion.usage_limit is not None and used_count >= promotion.usage_limit:
            continue
        if promotion.usage_limit_per_customer is not None and customer is not None:
            customer_count = POSOrder.objects.filter(customer_id=customer.pk).filter(promotion_filter).count()
            if customer_count >= promotion.usage_limit_per_customer:
                continue
        results = []
        for criterion in promotion.criteria.all():
            if criterion.criterion_type == "minimum_amount":
                results.append(cart_total >= criterion.threshold)
            elif criterion.criterion_type == "minimum_quantity":
                results.append(cart_quantity >= criterion.threshold)
            elif criterion.criterion_type == "product":
                results.append(any(product.pk == criterion.product_id for product in products))
            elif criterion.criterion_type == "pos_category":
                results.append(any(product.pos_categories.filter(pk=criterion.pos_category_id).exists() for product in products))
            elif criterion.criterion_type == "payment_method":
                results.append(bool(payment_method and criterion.payment_method_id == payment_method.pk))
            else:
                results.append(False)
        if results and (all(results) if promotion.criteria_type == "all" else any(results)) is False:
            continue
        rewards = [reward for rule in promotion.rules.all() if rule.active for reward in rule.rewards.all()]
        if not rewards:
            continue
        for reward in rewards:
            if reward.reward_type == "discount":
                discount = Decimal(reward.value or 0)
                if reward.maximum_amount:
                    discount = min(discount, Decimal(reward.maximum_amount))
                total_discount += min(discount, cart_total - total_discount).quantize(MONEY_QUANTUM)
            elif reward.reward_type == "free_product" and reward.product_id:
                reward_items.append({"product": reward.product, "quantity": reward.quantity, "_promotion_free": True, "unit_price": Decimal("0")})
            elif reward.reward_type == "add_on":
                for add_on in reward.add_on_lines.all():
                    reward_items.append({"product": add_on.product, "quantity": add_on.quantity, "_promotion_price": add_on.add_on_price, "unit_price": add_on.add_on_price})
        applied_codes.append(promotion.code)
        if not promotion.stackable:
            break
    return min(total_discount, cart_total).quantize(MONEY_QUANTUM), ", ".join(applied_codes), reward_items


def _apply_payment_method_promotions(*, order, profile, payment_method):
    # Payment-method promotions are evaluated at tender time, after the
    # cashier has selected the actual tender.  Do not re-run unrelated
    # automatic promotions that were already evaluated while creating the
    # order.
    if not POSPromotion.objects.filter(
        company_id=profile.company_id, active=True,
        criteria__criterion_type="payment_method", criteria__payment_method=payment_method,
    ).exists():
        return Decimal("0")
    items = [
        {"product": line.product, "quantity": line.quantity, "unit_price": line.unit_price, "combo_snapshot": line.combo_snapshot}
        for line in order.lines.select_related("product").all()
    ]
    discount, code, reward_items = _promotion_applied_discount(
        profile=profile, customer=order.customer, items=items, payment_method=payment_method,
        existing_notes=order.notes,
    )
    if not code:
        return Decimal("0")
    for item in reward_items:
        product = item["product"]
        quantity = _decimal(item.get("quantity", 1), field="quantity", minimum=QTY_QUANTUM, quantum=QTY_QUANTUM)
        unit_price = _decimal(item.get("unit_price", 0), field="unit_price", minimum=Decimal("0"), quantum=MONEY_QUANTUM)
        POSOrderLine.objects.create(
            order=order, product=product, quantity=quantity, unit_price=unit_price,
            notes=f"Promotion {code}"[:200],
        )
    order.discount_amount = (order.discount_amount + discount).quantize(MONEY_QUANTUM)
    order.notes = f"{order.notes} Promotion: {code}"[:2000]
    _apply_terminal_charges(order, profile)
    return discount


@transaction.atomic
def create_terminal_order(*, session, profile, items, order_type="retail", restaurant_table=None,
                          customer=None, notes="", guest_display_name="", pax=1, discount_amount=0,
                          is_preorder=False, fulfillment_date=None, promotion_code="", client_request_id="",
                          allow_occupied_table=False, actor=None):
    """Create a complete open order and reserve its dine-in table atomically."""
    locked_session = (
        POSSession.objects.select_for_update(of=("self",))
        .select_related("register__profile")
        .get(pk=session.pk)
    )
    if locked_session.status != POSSession.Status.OPEN:
        raise ValidationError("The POS session is closed.")
    if not locked_session.register.active:
        raise ValidationError("The POS register is inactive.")
    if profile is None or profile.company_id != locked_session.register.company_id:
        raise ValidationError("Select a POS profile from the session company.")
    if locked_session.register.profile_id and locked_session.register.profile_id != profile.pk:
        raise ValidationError("The POS profile does not belong to this register.")
    if not profile.active:
        raise ValidationError("The POS profile is inactive.")
    if client_request_id:
        existing_order = POSOrder.objects.filter(client_request_id=client_request_id).first()
        if existing_order:
            if existing_order.session_id != locked_session.pk:
                raise ValidationError("The client request id belongs to another POS session.")
            return existing_order
    if order_type not in {choice[0] for choice in POSOrder.OrderType.choices}:
        raise ValidationError({"order_type": "Select a valid POS order type."})
    if not items:
        raise ValidationError("Add at least one product to the order.")
    discount_amount = _decimal(discount_amount or 0, field="discount_amount", minimum=Decimal("0"), quantum=MONEY_QUANTUM)
    promotion_discount, applied_promotion, promotion_items = _promotion_applied_discount(
        profile=profile, customer=customer, items=items, promotion_code=promotion_code,
    )
    items = list(items) + promotion_items
    discount_amount = (discount_amount + promotion_discount).quantize(MONEY_QUANTUM)
    if discount_amount and not profile.allow_global_discount:
        raise ValidationError("Global discounts are disabled for this POS profile.")
    if is_preorder and not profile.allow_preorder:
        raise ValidationError("Pre-orders are disabled for this POS profile.")
    if is_preorder and not fulfillment_date:
        raise ValidationError({"fulfillment_date": "Select a fulfillment date for the pre-order."})

    if profile.validate_product_availability:
        availability = {
            row.product_id: row
            for row in POSProductAvailability.objects.filter(
                profile_id=profile.pk,
                product_id__in=[item["product"].pk for item in items],
            ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
        }
        for item in items:
            row = availability.get(item["product"].pk)
            if row and (row.status == "hidden" or (row.status == "sold_out" and not profile.allow_oversell)):
                raise ValidationError({"product": f"{item['product'].name} is not available at this POS."})

    pricelist = _active_pricelist(profile)

    locked_table = None
    if order_type == POSOrder.OrderType.DINE_IN:
        if restaurant_table is None:
            raise ValidationError({"restaurant_table": "Select a table for dine-in orders."})
        locked_table = (
            RestaurantTable.objects.select_for_update()
            .select_related("register")
            .get(pk=restaurant_table.pk)
        )
        if locked_table.register_id != locked_session.register_id:
            raise ValidationError("The table must belong to the selected register.")
        allowed_table_states = {RestaurantTable.Status.AVAILABLE, RestaurantTable.Status.RESERVED}
        if allow_occupied_table:
            allowed_table_states.add(RestaurantTable.Status.OCCUPIED)
        if locked_table.status not in allowed_table_states:
            raise ValidationError("The selected table is not available.")

    order = POSOrder.objects.create(
        session=locked_session,
        profile=profile,
        number=_new_order_number(),
        client_request_id=client_request_id or None,
        customer=customer,
        order_type=order_type,
        restaurant_table=locked_table,
        notes=((notes or "") + (f" Promotion: {applied_promotion}" if applied_promotion else ""))[:2000],
        guest_display_name=(guest_display_name or "")[:160],
        pax=max(1, int(pax or 1)),
        discount_amount=discount_amount,
        is_preorder=bool(is_preorder),
        fulfillment_date=fulfillment_date if is_preorder else None,
        queue_number=_allocate_queue_number(profile),
    )
    for item in items:
        product = item["product"]
        quantity = _decimal(item.get("quantity", 1), field="quantity", minimum=QTY_QUANTUM, quantum=QTY_QUANTUM)
        combo_price, combo_snapshot = _resolve_combo_price(product, item.get("combo_snapshot"))
        expected_price = combo_price or _terminal_unit_price(profile, product, quantity, pricelist=pricelist)
        if item.get("_promotion_free"):
            expected_price = Decimal("0")
        elif item.get("_promotion_price") is not None:
            expected_price = _decimal(item["_promotion_price"], field="unit_price", minimum=Decimal("0"), quantum=MONEY_QUANTUM)
        requested_price = item.get("unit_price", expected_price)
        unit_price = _decimal(requested_price, field="unit_price", minimum=Decimal("0"), quantum=MONEY_QUANTUM)
        if not profile.allow_change_price and unit_price != expected_price:
            raise ValidationError({"unit_price": f"Price changes are disabled for {product.name}."})
        line_discount_percent = _decimal(item.get("discount_percent", 0), field="discount_percent", minimum=Decimal("0"), quantum=Decimal("0.01"))
        line_discount_amount = _decimal(item.get("discount_amount", 0), field="discount_amount", minimum=Decimal("0"), quantum=MONEY_QUANTUM)
        if (line_discount_percent or line_discount_amount) and not profile.allow_line_discount:
            raise ValidationError("Line discounts are disabled for this POS profile.")
        POSOrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=unit_price,
            discount_percent=line_discount_percent,
            discount_amount=line_discount_amount,
            combo_snapshot=combo_snapshot,
            kitchen_station=(item.get("kitchen_station") or "")[:80],
            notes=(item.get("notes") or "")[:200],
        )
    if locked_table:
        locked_table.status = RestaurantTable.Status.OCCUPIED
        locked_table.save(update_fields=["status", "updated_at"])
    order.refresh_from_db()
    _apply_terminal_charges(order, profile)
    order.refresh_from_db()
    publish_pos_event(
        profile=profile, model_name="POSOrder", record_identifier=order.pk, operation="create",
        payload={"status": order.status, "number": order.number, "total": str(order.total)},
    )
    return order


def _reservation_items(reservation):
    return [
        {
            "product": line.product,
            "quantity": line.quantity,
            "unit_price": line.product.sale_price,
            "notes": line.notes or line.description,
        }
        for line in reservation.lines.select_related("product").all()
    ]


@transaction.atomic
def convert_terminal_reservation(*, reservation, session, profile, actor, items=None):
    """Turn a confirmed/seated reservation into one open terminal order.

    The reservation is locked before the order is created, so a double-click or
    two cashiers cannot create two orders from the same booking.  Reservation
    lines are used when the cashier does not add a fresh cart payload.
    """
    locked = (
        POSReservation.objects.select_for_update()
        .select_related("profile", "customer", "primary_table")
        .get(pk=reservation.pk)
    )
    if locked.converted_order_id:
        return locked.converted_order
    if locked.state not in {POSReservation.State.CONFIRMED, POSReservation.State.SEATED}:
        raise ValidationError("Only a confirmed or seated reservation can be converted.")
    if locked.profile_id != profile.pk:
        raise ValidationError("The reservation belongs to another POS profile.")

    order_type = (
        POSOrder.OrderType.TAKEAWAY
        if locked.reservation_type == "takeaway"
        else POSOrder.OrderType.DINE_IN
    )
    selected_items = items if items is not None else _reservation_items(locked)
    if not selected_items:
        raise ValidationError("Add at least one product or configure reservation lines first.")
    order = create_terminal_order(
        session=session,
        profile=profile,
        items=selected_items,
        order_type=order_type,
        restaurant_table=locked.primary_table if order_type == POSOrder.OrderType.DINE_IN else None,
        customer=locked.customer,
        notes=locked.remarks,
        guest_display_name=locked.guest_display_name,
        pax=locked.pax,
        actor=actor,
    )
    locked.converted_order = order
    locked.state = POSReservation.State.CONVERTED
    locked.save(update_fields=["converted_order", "state", "updated_at"])
    return order


@transaction.atomic
def cancel_terminal_order(*, order, actor):
    """Cancel an unpaid terminal order and release its table when safe."""
    locked = (
        POSOrder.objects.select_for_update()
        .select_related("restaurant_table", "session")
        .get(pk=order.pk)
    )
    if locked.status != POSOrder.Status.OPEN:
        raise ValidationError("Only open orders can be cancelled from the terminal.")
    if locked.session.register.profile and not locked.session.register.profile.allow_void:
        raise ValidationError("Voiding orders is disabled for this POS profile.")
    locked.status = POSOrder.Status.CANCELLED
    locked.save(update_fields=["status", "updated_at"])
    if locked.restaurant_table_id:
        table = RestaurantTable.objects.select_for_update().get(pk=locked.restaurant_table_id)
        has_open_order = POSOrder.objects.filter(
            restaurant_table_id=table.pk, status=POSOrder.Status.OPEN
        ).exists()
        has_active_reservation = POSReservation.objects.filter(
            primary_table_id=table.pk,
            state__in=[POSReservation.State.CONFIRMED, POSReservation.State.SEATED],
        ).exists()
        if not has_open_order and not has_active_reservation:
            table.status = RestaurantTable.Status.AVAILABLE
            table.save(update_fields=["status", "updated_at"])
    if locked.session.register.profile_id:
        publish_pos_event(
            profile=locked.session.register.profile, model_name="POSOrder", record_identifier=locked.pk,
            operation="update", payload={"status": locked.status, "number": locked.number},
        )
    return locked


@transaction.atomic
def refund_terminal_order(*, order, actor):
    """Refund a paid order and reverse its posted accounting exactly once."""
    locked = (
        POSOrder.objects.select_for_update()
        .select_related("session__register__profile", "restaurant_table")
        .get(pk=order.pk)
    )
    profile = locked.session.register.profile
    if locked.status != POSOrder.Status.PAID:
        raise ValidationError("Only paid orders can be refunded from the terminal.")
    if profile and not profile.allow_return:
        raise ValidationError("Returns are disabled for this POS profile.")
    accounting = POSOrderAccounting.objects.filter(order_id=locked.pk).first()
    if accounting and accounting.status in {POSOrderAccounting.Status.POSTED, POSOrderAccounting.Status.INVOICED}:
        reverse_pos_order_accounting(accounting, actor)
    original_payments = _payment_reversal_balances(locked)
    reversed_methods = [payment.payment_method.code for payment, remaining in original_payments if remaining > 0]
    POSBankPayment.objects.filter(order=locked, status=POSBankPayment.Status.PAID).update(status=POSBankPayment.Status.CANCELLED)
    for loyalty_tx in LoyaltyTransaction.objects.select_related("wallet").filter(
        order=locked, transaction_type__in=["earn", "redeem"],
    ):
        wallet = LoyaltyWallet.objects.select_for_update().get(pk=loyalty_tx.wallet_id)
        reversal_points = -loyalty_tx.points
        wallet.points_balance = max(Decimal("0"), wallet.points_balance + reversal_points)
        wallet.save(update_fields=["points_balance", "updated_at"])
        LoyaltyTransaction.objects.create(
            wallet=wallet, order=locked, transaction_type="adjustment", points=reversal_points,
            balance_after=wallet.points_balance, reference=f"REFUND-{locked.number}-LOYALTY",
            notes=f"Reversal of loyalty transaction {loyalty_tx.pk}",
        )
    for meal_record in EmployeeMealProgramRecord.objects.select_for_update().filter(order=locked, state=EmployeeMealProgramRecord.State.POSTED):
        meal_record.state = EmployeeMealProgramRecord.State.REVERSED
        meal_record.reversed_at = timezone.now()
        meal_record.reversed_by = actor
        meal_record.reversal_reason = f"POS order {locked.number} refunded"
        meal_record.save(update_fields=["state", "reversed_at", "reversed_by", "reversal_reason", "updated_at"])
    for payment, remaining in original_payments:
        if remaining <= 0:
            continue
        reversal_reference = f"REFUND-{locked.number}-{payment.pk}"
        if not POSPayment.objects.filter(order=locked, reference=reversal_reference).exists():
            POSPayment.objects.create(
                order=locked, payment_method=payment.payment_method, amount=-remaining,
                reference=reversal_reference, approval_code="REVERSAL", cashier=actor,
                mdr_percentage=payment.mdr_percentage, mdr_charge_amount=Decimal("0"),
            )
        if payment.payment_method.method_type == "deposit" or payment.payment_method.deposit_payment:
            deposit = POSMemberDeposit.objects.select_for_update().filter(
                company_id=locked.session.register.company_id, member_id=locked.customer_id, active=True,
            ).first()
            if deposit:
                before = deposit.balance
                deposit.balance += remaining
                deposit.save(update_fields=["balance", "updated_at"])
                POSDepositMovement.objects.create(
                    deposit=deposit, order=locked, payment=payment, movement_type="refund", amount=remaining,
                    balance_before=before, balance_after=deposit.balance,
                    reference=f"REFUND-{locked.number}", recorded_by=actor,
                )
    locked.status = POSOrder.Status.REFUNDED
    locked.return_state = "returned"
    locked.save(update_fields=["status", "return_state", "updated_at"])
    _post_pos_order_stock(
        locked,
        direction=StockMove.Direction.IN,
        actor=actor,
        reference_prefix=f"POS-REFUND-{locked.number}",
        note=f"POS full refund: {locked.number}",
    )
    if locked.restaurant_table_id:
        table = RestaurantTable.objects.select_for_update().get(pk=locked.restaurant_table_id)
        if not POSOrder.objects.filter(
            restaurant_table_id=table.pk,
            status__in=[POSOrder.Status.OPEN, POSOrder.Status.PAID],
        ).exists():
            table.status = RestaurantTable.Status.AVAILABLE
            table.save(update_fields=["status", "updated_at"])
    if profile:
        publish_pos_event(
            profile=profile, model_name="POSOrder", record_identifier=locked.pk, operation="update",
            payload={"status": locked.status, "number": locked.number, "return_state": locked.return_state, "reversed_payment_methods": reversed_methods},
        )
    return locked


@transaction.atomic
def process_terminal_return(*, order, action, return_type, actor, line_quantities=None, return_reference="", replacement_items=None):
    """Authorize and complete full or line-level return/exchange flows."""
    locked = POSOrder.objects.select_for_update().select_related("session__register__profile").get(pk=order.pk)
    profile = locked.session.register.profile
    if not profile or not profile.allow_return:
        raise ValidationError("Returns are disabled for this POS profile.")
    if return_type not in {choice[0] for choice in POSOrder.RETURN_TYPE_CHOICES}:
        raise ValidationError("Select void, return, or exchange.")
    if action == "authorize":
        if locked.status != POSOrder.Status.PAID:
            raise ValidationError("Only paid orders can be authorized for return.")
        if return_type == "exchange" and not profile.allow_exchange:
            raise ValidationError("Exchanges are disabled for this POS profile.")
        return_reference = return_reference or f"RET-{locked.number}-{uuid.uuid4().hex[:8].upper()}"
        requested = line_quantities or {str(line.pk): str(line.quantity) for line in locked.lines.all()}
        existing = set(POSReturnLine.objects.filter(source_order=locked, status=POSReturnLine.Status.AUTHORIZED).values_list("source_line_id", flat=True))
        total_refund = Decimal("0")
        authorized_count = 0
        all_lines_returned = True
        for line in locked.lines.select_related("product"):
            raw_quantity = requested.get(str(line.pk), 0)
            quantity = _decimal(raw_quantity, field="quantity", minimum=Decimal("0"), quantum=QTY_QUANTUM)
            already_returned = POSReturnLine.objects.filter(
                source_line=line, status=POSReturnLine.Status.COMPLETED,
            ).aggregate(total=Sum("quantity"))["total"] or Decimal("0")
            if quantity <= 0:
                all_lines_returned = False
                continue
            if quantity < line.quantity:
                all_lines_returned = False
            if line.pk in existing or quantity + already_returned > line.quantity:
                raise ValidationError(f"Return quantity exceeds the remaining quantity for {line.product.name}.")
            refund_amount = (line.subtotal * quantity / line.quantity).quantize(MONEY_QUANTUM)
            POSReturnLine.objects.create(
                return_reference=return_reference, source_order=locked, source_line=line,
                return_type=return_type, quantity=quantity, refund_amount=refund_amount,
            )
            total_refund += refund_amount
            authorized_count += 1
        if not authorized_count:
            raise ValidationError("Select at least one line quantity to return.")
        if all_lines_returned:
            # Include service/takeaway/tax charges in a complete order return.
            total_refund = locked.total.quantize(MONEY_QUANTUM)
            last_line = POSReturnLine.objects.filter(return_reference=return_reference).order_by("-id").first()
            if last_line:
                line_refund = POSReturnLine.objects.filter(return_reference=return_reference).exclude(pk=last_line.pk).aggregate(total=Sum("refund_amount"))["total"] or Decimal("0")
                last_line.refund_amount = max(Decimal("0"), total_refund - line_refund).quantize(MONEY_QUANTUM)
                last_line.save(update_fields=["refund_amount", "updated_at"])
        locked.return_type = return_type
        locked.return_state = "voided" if total_refund >= locked.total else ("exchanged" if return_type == "exchange" else "partially_returned")
        locked.save(update_fields=["return_type", "return_state", "updated_at"])
        return locked, return_reference, total_refund, None
    if action != "complete":
        raise ValidationError("Use authorize or complete for the return flow.")
    if locked.return_type != return_type:
        raise ValidationError("Authorize this return type before completing it.")
    authorized = POSReturnLine.objects.select_for_update().filter(
        source_order=locked, status=POSReturnLine.Status.AUTHORIZED,
        **({"return_reference": return_reference} if return_reference else {}),
    )
    return_lines = list(authorized.select_related("source_line__product"))
    if not return_lines:
        raise ValidationError("No authorized return lines are waiting for completion.")
    refund_total = sum((line.refund_amount for line in return_lines), Decimal("0")).quantize(MONEY_QUANTUM)
    if refund_total >= locked.total:
        refunded = refund_terminal_order(order=locked, actor=actor)
        POSReturnLine.objects.filter(pk__in=[line.pk for line in return_lines]).update(status=POSReturnLine.Status.COMPLETED, updated_at=timezone.now())
        replacement_order = None
        if return_type == "exchange" and replacement_items:
            replacement_order = create_terminal_order(
                session=locked.session, profile=profile, items=replacement_items,
                order_type=locked.order_type, restaurant_table=locked.restaurant_table,
                customer=locked.customer, notes=f"Exchange for {locked.number}", guest_display_name=locked.guest_display_name,
                pax=locked.pax, allow_occupied_table=True, actor=actor,
            )
            if len(replacement_items) == 1:
                POSReturnLine.objects.filter(pk__in=[line.pk for line in return_lines]).update(
                    replacement_product=replacement_items[0]["product"],
                    replacement_quantity=replacement_items[0].get("quantity", 1),
                    updated_at=timezone.now(),
                )
        return refunded, return_lines[0].return_reference, refund_total, replacement_order
    original_payments = _payment_reversal_balances(locked)
    if locked.total <= 0:
        raise ValidationError("The source order has no refundable total.")
    ratio = refund_total / locked.total
    for payment, remaining in original_payments:
        reversal_amount = min(remaining, (payment.amount * ratio).quantize(MONEY_QUANTUM))
        if reversal_amount <= 0:
            continue
        POSPayment.objects.create(
            order=locked, payment_method=payment.payment_method, amount=-reversal_amount,
            reference=f"REFUND-{locked.number}-{payment.pk}-{return_lines[0].pk}", approval_code="REVERSAL",
            cashier=actor, mdr_percentage=payment.mdr_percentage, mdr_charge_amount=Decimal("0"),
        )
        if payment.payment_method.method_type == "deposit" or payment.payment_method.deposit_payment:
            deposit = POSMemberDeposit.objects.select_for_update().filter(
                company_id=locked.session.register.company_id, member_id=locked.customer_id, active=True,
            ).first()
            if deposit:
                before = deposit.balance
                deposit.balance += reversal_amount
                deposit.save(update_fields=["balance", "updated_at"])
                POSDepositMovement.objects.create(
                    deposit=deposit, order=locked, payment=payment, movement_type="refund", amount=reversal_amount,
                    balance_before=before, balance_after=deposit.balance,
                    reference=f"REFUND-{locked.number}-{return_lines[0].pk}", recorded_by=actor,
                )
    POSReturnLine.objects.filter(pk__in=[line.pk for line in return_lines]).update(status=POSReturnLine.Status.COMPLETED, updated_at=timezone.now())
    _post_pos_return_stock(return_lines, order=locked, actor=actor)
    locked.return_state = "partially_returned" if return_type != "exchange" else "exchanged"
    locked.save(update_fields=["return_state", "updated_at"])
    publish_pos_event(
        profile=profile, model_name="POSOrder", record_identifier=locked.pk, operation="update",
        payload={"status": locked.status, "number": locked.number, "return_state": locked.return_state, "refund_total": str(refund_total)},
    )
    replacement_order = None
    if return_type == "exchange" and replacement_items:
        replacement_order = create_terminal_order(
            session=locked.session, profile=profile, items=replacement_items,
            order_type=locked.order_type, restaurant_table=locked.restaurant_table,
            customer=locked.customer, notes=f"Exchange for {locked.number}", guest_display_name=locked.guest_display_name,
            pax=locked.pax, allow_occupied_table=True, actor=actor,
        )
        if len(replacement_items) == 1:
            POSReturnLine.objects.filter(pk__in=[line.pk for line in return_lines]).update(
                replacement_product=replacement_items[0]["product"],
                replacement_quantity=replacement_items[0].get("quantity", 1),
                updated_at=timezone.now(),
            )
    return locked, return_lines[0].return_reference, refund_total, replacement_order


@transaction.atomic
def create_terminal_stock_demand(*, order, actor):
    """Create one draft stock demand from a completed POS order."""
    locked = (
        POSOrder.objects.select_for_update()
        .select_related("session__register__profile", "session__register__warehouse")
        .get(pk=order.pk)
    )
    if locked.status != POSOrder.Status.PAID:
        raise ValidationError("Stock demand can only be created from a paid order.")
    existing = POSStockDemand.objects.filter(source_order_id=locked.pk).first()
    if existing:
        return existing
    profile = locked.session.register.profile
    if profile is None:
        raise ValidationError("Assign a POS profile before creating stock demand.")
    warehouse = profile.warehouse if profile else locked.session.register.warehouse
    demand = POSStockDemand.objects.create(
        company_id=locked.session.register.company_id,
        profile=profile,
        source_order=locked,
        reference=f"SD-{locked.number}"[:64],
        warehouse=warehouse,
        notes=f"Created from POS order {locked.number}",
    )
    POSStockDemandLine.objects.bulk_create([
        POSStockDemandLine(
            demand=demand,
            product=line.product,
            demanded_quantity=line.quantity,
            unit=line.product.unit,
        )
        for line in locked.lines.select_related("product").all()
    ])
    publish_pos_event(
        profile=profile, model_name="POSStockDemand", record_identifier=demand.pk, operation="create",
        payload={"reference": demand.reference, "status": demand.status, "order_id": locked.pk},
    )
    return demand


@transaction.atomic
def update_terminal_table_layout(*, table, x_position, y_position, width=None, height=None, shape=None):
    """Persist a POS Apps-style table layout change with bounded geometry."""
    locked = RestaurantTable.objects.select_for_update().get(pk=table.pk)
    x_position = _decimal(x_position, field="x_position", minimum=Decimal("0"), quantum=Decimal("1"))
    y_position = _decimal(y_position, field="y_position", minimum=Decimal("0"), quantum=Decimal("1"))
    width = _decimal(width if width is not None else locked.width, field="width", minimum=Decimal("40"), quantum=Decimal("0.01"))
    height = _decimal(height if height is not None else locked.height, field="height", minimum=Decimal("40"), quantum=Decimal("0.01"))
    if width > Decimal("600") or height > Decimal("600"):
        raise ValidationError("Table width and height cannot exceed 600 pixels.")
    if shape and shape not in {"square", "round"}:
        raise ValidationError({"shape": "Select square or round for the table shape."})
    locked.x_position = int(x_position)
    locked.y_position = int(y_position)
    locked.width = width
    locked.height = height
    if shape:
        locked.shape = shape
    locked.save(update_fields=["x_position", "y_position", "width", "height", "shape", "updated_at"])
    profile = locked.register.profile if hasattr(locked, "register") else None
    if profile:
        publish_pos_event(
            profile=profile, model_name="RestaurantTable", record_identifier=locked.pk, operation="update",
            payload={"x": locked.x_position, "y": locked.y_position, "width": str(locked.width), "height": str(locked.height)},
        )
    return locked


def _award_loyalty_points(order, profile):
    if not profile.allow_loyalty or not order.customer_id:
        return None
    program = LoyaltyProgram.objects.filter(
        company_id=profile.company_id, active=True,
    ).filter(Q(valid_from__isnull=True) | Q(valid_from__lte=timezone.localdate())).filter(
        Q(valid_until__isnull=True) | Q(valid_until__gte=timezone.localdate())
    ).order_by("id").first()
    if not program or not program.point_currency_rate or program.point_currency_rate <= 0:
        return None
    wallet, wallet_created = LoyaltyWallet.objects.get_or_create(
        program=program, member_id=order.customer_id,
        defaults={"points_balance": Decimal("0"), "lifetime_points": Decimal("0"), "active": True},
    )
    wallet = LoyaltyWallet.objects.select_for_update().get(pk=wallet.pk)
    if not wallet.active:
        return None
    _expire_due_loyalty_points(wallet)
    if wallet_created:
        welcome_points = LoyaltyWelcomePoint.objects.filter(
            program=program, active=True,
        ).filter(Q(start_date__isnull=True) | Q(start_date__lte=timezone.localdate())).filter(
            Q(end_date__isnull=True) | Q(end_date__gte=timezone.localdate())
        ).aggregate(total=Sum("bonus_points"))["total"] or 0
        if welcome_points:
            welcome = Decimal(welcome_points).quantize(MONEY_QUANTUM)
            wallet.points_balance += welcome
            wallet.lifetime_points += welcome
            wallet.save(update_fields=["points_balance", "lifetime_points", "updated_at"])
            LoyaltyTransaction.objects.create(
                wallet=wallet, transaction_type="opening", points=welcome,
                balance_after=wallet.points_balance, reference=f"WELCOME-{wallet.member_id}",
                expires_at=(timezone.now() + timedelta(days=program.point_expiry_days)) if program.point_expiry_days else None,
            )
    previous_tier = wallet.tier
    if LoyaltyTransaction.objects.filter(wallet=wallet, order=order, transaction_type="earn").exists():
        return wallet
    points = (order.total / program.point_currency_rate).quantize(MONEY_QUANTUM)
    tier = LoyaltyTier.objects.filter(
        program=program, active=True, minimum_points__lte=wallet.lifetime_points + points,
    ).order_by("-minimum_points", "sequence").first()
    wallet.points_balance += points
    wallet.lifetime_points += points
    wallet.tier = tier
    wallet.save(update_fields=["points_balance", "lifetime_points", "tier", "updated_at"])
    LoyaltyTransaction.objects.create(
        wallet=wallet, order=order, transaction_type="earn", points=points,
        balance_after=wallet.points_balance, reference=f"EARN-{order.number}",
        expires_at=(timezone.now() + timedelta(days=program.point_expiry_days)) if program.point_expiry_days else None,
    )
    if previous_tier_id := (previous_tier.pk if previous_tier else None):
        if tier and previous_tier_id != tier.pk:
            LoyaltyTierEvent.objects.create(wallet=wallet, previous_tier=previous_tier, new_tier=tier, reason=f"Order {order.number}")
    elif tier:
        LoyaltyTierEvent.objects.create(wallet=wallet, new_tier=tier, reason=f"Order {order.number}")
    return wallet


def _expire_due_loyalty_points(wallet):
    now = timezone.now()
    due = list(LoyaltyTransaction.objects.filter(
        wallet=wallet, transaction_type__in=["earn", "opening"], points__gt=0,
        expires_at__isnull=False, expires_at__lte=now,
    ))
    if not due or wallet.points_balance <= 0:
        return wallet
    amount = min(wallet.points_balance, sum((row.points for row in due), Decimal("0")))
    wallet.points_balance -= amount
    wallet.save(update_fields=["points_balance", "updated_at"])
    LoyaltyTransaction.objects.create(
        wallet=wallet, transaction_type="expiry", points=-amount,
        balance_after=wallet.points_balance, reference=f"EXPIRY-{wallet.pk}-{now:%Y%m%d%H%M%S}",
    )
    LoyaltyTransaction.objects.filter(pk__in=[row.pk for row in due]).update(expires_at=None, updated_at=now)
    return wallet


@transaction.atomic
def pay_terminal_order(*, order, payment_method, actor, amount=None, reference="", approval_code="", local_uuid=""):
    """Capture one payment, supporting split tender, then post when settled."""
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise ValidationError("An authenticated cashier is required.")
    locked = (
        POSOrder.objects.select_for_update(of=("self",))
        .select_related("session__register__profile", "restaurant_table")
        .get(pk=order.pk)
    )
    if locked.status != POSOrder.Status.OPEN:
        raise ValidationError("Only open orders can be paid from the terminal.")
    if locked.session.status != POSSession.Status.OPEN:
        raise ValidationError("The POS session is closed.")
    profile = locked.session.register.profile
    if profile is None or not profile.active:
        raise ValidationError("Assign an active POS profile to the register.")
    method = POSPaymentMethod.objects.get(pk=payment_method.pk)
    if method.company_id != locked.session.register.company_id or not method.active:
        raise ValidationError("Select an active payment method from this company.")
    configured_methods = profile.payment_method_lines.filter(selected=True, payment_method__active=True)
    if profile.payment_method_lines.exists() and not configured_methods.filter(payment_method_id=method.pk).exists():
        raise ValidationError("This payment method is not enabled for the POS profile.")
    _apply_payment_method_promotions(order=locked, profile=profile, payment_method=method)
    locked.refresh_from_db()
    if local_uuid:
        existing_payment = POSPayment.objects.filter(local_uuid=local_uuid, order_id=locked.pk).first()
        if existing_payment:
            locked.refresh_from_db()
            accounting = POSOrderAccounting.objects.filter(order=locked).first() if locked.status == POSOrder.Status.PAID else None
            return locked, accounting
    already_paid = POSPayment.objects.filter(order_id=locked.pk).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    amount_due = (locked.total - already_paid).quantize(MONEY_QUANTUM)
    if amount is None or amount == "":
        amount = amount_due
    amount = _decimal(amount, field="amount", minimum=MONEY_QUANTUM, quantum=MONEY_QUANTUM)
    if amount <= 0:
        raise ValidationError("The order total must be greater than zero.")
    if amount > amount_due:
        raise ValidationError({"amount": f"Payment cannot exceed the remaining balance of {amount_due}."})

    mdr_percentage = Decimal("0")
    mdr_charge = Decimal("0")
    if method.use_mdr:
        mdr = method.mdr_charges.order_by("id").first()
        if mdr:
            mdr_percentage = mdr.percentage
            mdr_charge = (amount * mdr_percentage / Decimal("100") + mdr.surcharge_amount).quantize(MONEY_QUANTUM)
    deposit = None
    if method.method_type == "deposit" or method.deposit_payment:
        if not locked.customer_id:
            raise ValidationError("A customer/member is required for member wallet payment.")
        deposit = POSMemberDeposit.objects.select_for_update().filter(
            company_id=locked.session.register.company_id, member_id=locked.customer_id, active=True,
        ).first()
        if not deposit or deposit.balance < amount:
            raise ValidationError("The member wallet balance is insufficient.")
    payment = POSPayment.objects.create(
        order=locked,
        payment_method=method,
        amount=amount,
        reference=reference or locked.number,
        approval_code=approval_code or "",
        cashier=actor,
        local_uuid=local_uuid or None,
        mdr_percentage=mdr_percentage,
        mdr_charge_amount=mdr_charge,
    )
    if deposit:
        before = deposit.balance
        deposit.balance = (deposit.balance - amount).quantize(MONEY_QUANTUM)
        deposit.save(update_fields=["balance", "updated_at"])
        POSDepositMovement.objects.create(
            deposit=deposit, order=locked, payment=payment, movement_type="payment", amount=amount,
            balance_before=before, balance_after=deposit.balance, reference=locked.number, recorded_by=actor,
        )
    if method.method_type == "cash":
        profile_for_drawer = locked.session.register.profile
        if profile_for_drawer:
            POSCashDrawerLog.objects.create(
                profile=profile_for_drawer, cashier=actor, trigger_type="payment",
                printer_name=reference or "",
            )
        cash_total = POSPayment.objects.filter(
            order__session=locked.session, payment_method__method_type="cash",
            order__status__in=[POSOrder.Status.OPEN, POSOrder.Status.PAID],
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        locked.session.cash_sales_total = cash_total
        locked.session.save(update_fields=["cash_sales_total", "updated_at"])
    new_paid = (already_paid + amount).quantize(MONEY_QUANTUM)
    fully_paid = new_paid >= locked.total
    locked.payment_method = method.code
    locked.paid_amount = new_paid
    update_fields = ["payment_method", "paid_amount", "updated_at"]
    if fully_paid:
        locked.status = POSOrder.Status.PAID
        update_fields.append("status")
    if fully_paid and locked.order_type != POSOrder.OrderType.RETAIL:
        locked.fnb_state = "sent"
        update_fields.append("fnb_state")
    locked.save(update_fields=update_fields)

    if fully_paid and locked.order_type != POSOrder.OrderType.RETAIL and not locked.kitchen_tickets.exists():
        grouped_lines = {}
        for line in locked.lines.select_related("product"):
            grouped_lines.setdefault(line.kitchen_station or "Main Kitchen", []).append(line)
        for sequence, (station, station_lines) in enumerate(grouped_lines.items(), start=1):
            ticket = KitchenTicket.objects.create(
                order=locked, reference=f"KT-{locked.number}-{sequence}", station=station,
                sequence=sequence, status=KitchenTicket.Status.QUEUED,
            )
            for line in station_lines:
                KitchenTicketLine.objects.create(
                    ticket=ticket, order_line=line, reference=f"{ticket.reference}-{line.pk}",
                    quantity=line.quantity, notes=line.notes, unit=line.product.unit, display_sequence=line.pk,
                )
        locked.lines.update(fnb_state="queued")

    if fully_paid:
        _post_pos_order_stock(
            locked,
            direction=StockMove.Direction.OUT,
            actor=actor,
            reference_prefix=f"POS-SALE-{locked.number}",
            note=f"POS sale: {locked.number}",
        )

    accounting = None
    if fully_paid:
        accounting, _ = POSOrderAccounting.objects.get_or_create(order=locked)
        accounting = process_pos_order_accounting(accounting, actor)
        _award_loyalty_points(locked, profile)
    locked.refresh_from_db()
    publish_pos_event(
        profile=profile, model_name="POSOrder", record_identifier=locked.pk, operation="update",
        payload={"status": locked.status, "number": locked.number, "paid_amount": str(locked.paid_amount)},
    )
    return locked, accounting


@transaction.atomic
def update_terminal_kitchen_ticket(*, ticket, action, actor, line_ids=None):
    """Move one KOT through the cashier/KDS lifecycle atomically."""
    locked = (
        KitchenTicket.objects.select_for_update()
        .select_related("order", "order__restaurant_table")
        .get(pk=ticket.pk)
    )
    transitions = {
        "prepare": (KitchenTicket.Status.QUEUED, KitchenTicket.Status.PREPARING),
        "ready": (KitchenTicket.Status.PREPARING, KitchenTicket.Status.READY),
        "serve": (KitchenTicket.Status.READY, KitchenTicket.Status.SERVED),
        "cancel": (
            {KitchenTicket.Status.QUEUED, KitchenTicket.Status.PREPARING},
            KitchenTicket.Status.CANCELLED,
        ),
    }
    if action not in transitions:
        raise ValidationError("Unsupported kitchen ticket action.")
    allowed, target = transitions[action]
    if locked.status not in (allowed if isinstance(allowed, set) else {allowed}):
        raise ValidationError("That kitchen ticket action is not available for its current status.")
    now = timezone.now()
    locked.status = target
    timestamp_field = {
        KitchenTicket.Status.PREPARING: "firing_started_at",
        KitchenTicket.Status.READY: "ready_at",
        KitchenTicket.Status.SERVED: "served_at",
        KitchenTicket.Status.CANCELLED: "cancelled_at",
    }.get(target)
    update_fields = ["status", "updated_at"]
    if timestamp_field:
        setattr(locked, timestamp_field, now)
        update_fields.append(timestamp_field)
    locked.save(update_fields=update_fields)
    line_status = {
        KitchenTicket.Status.PREPARING: "preparing",
        KitchenTicket.Status.READY: "ready",
        KitchenTicket.Status.SERVED: "served",
        KitchenTicket.Status.CANCELLED: "cancelled",
    }.get(target)
    if line_status:
        ticket_lines = locked.lines.all()
        if line_ids:
            ticket_lines = ticket_lines.filter(pk__in=line_ids)
            if not ticket_lines.exists():
                raise ValidationError("Select at least one KOT line.")
        ticket_lines.update(status=line_status, updated_at=now)
        locked.order.lines.filter(kitchen_lines__ticket_id=locked.pk, kitchen_lines__id__in=ticket_lines.values("pk")).update(fnb_state=line_status, updated_at=now)
        states = set(locked.order.lines.values_list("fnb_state", flat=True))
        if states and states <= {"served", "cancelled"} and "served" in states:
            locked.order.fnb_state = "served"
        elif "preparing" in states:
            locked.order.fnb_state = "preparing"
        elif "ready" in states:
            locked.order.fnb_state = "ready"
        elif states and states <= {"cancelled"}:
            locked.order.fnb_state = "draft"
        locked.order.save(update_fields=["fnb_state", "updated_at"])
    if target == KitchenTicket.Status.SERVED and locked.order.restaurant_table_id:
        table = RestaurantTable.objects.select_for_update().get(pk=locked.order.restaurant_table_id)
        active_ticket = KitchenTicket.objects.filter(
            order__restaurant_table_id=table.pk,
            status__in=[KitchenTicket.Status.QUEUED, KitchenTicket.Status.PREPARING, KitchenTicket.Status.READY],
        ).exists()
        active_order = POSOrder.objects.filter(
            restaurant_table_id=table.pk, status=POSOrder.Status.OPEN
        ).exists()
        active_reservation = POSReservation.objects.filter(
            primary_table_id=table.pk,
            state__in=[POSReservation.State.CONFIRMED, POSReservation.State.SEATED],
        ).exists()
        if not active_ticket and not active_order and not active_reservation:
            table.status = RestaurantTable.Status.AVAILABLE
            table.save(update_fields=["status", "updated_at"])
    profile = locked.order.profile or locked.order.session.register.profile
    if profile:
        publish_pos_event(
            profile=profile, model_name="KitchenTicket", record_identifier=locked.pk, operation="update",
            payload={"status": locked.status, "station": locked.station, "order_id": locked.order_id},
        )
    return locked


@transaction.atomic
def close_terminal_session(*, session, actor, closing_cash, variance_reason="", counted_denominations=None):
    """Close a register only after all orders are settled and reconcile cash."""
    locked = POSSession.objects.select_for_update().select_related("register__profile").get(pk=session.pk)
    if locked.status != POSSession.Status.OPEN:
        raise ValidationError("The POS session is already closed.")
    if POSOrder.objects.filter(session=locked, status=POSOrder.Status.OPEN).exists():
        raise ValidationError("Close or pay every open order before closing the session.")
    cash_sales = POSPayment.objects.filter(
        order__session=locked, order__status=POSOrder.Status.PAID,
        payment_method__method_type="cash",
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    movements = POSCashMovement.objects.filter(session=locked, active=True)
    cash_in = movements.filter(movement_type=POSCashMovement.MovementType.CASH_IN).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    cash_out = movements.filter(movement_type=POSCashMovement.MovementType.CASH_OUT).aggregate(total=Sum("amount"))["total"] or Decimal("0")
    expected = (locked.opening_cash + cash_sales + cash_in - cash_out).quantize(MONEY_QUANTUM)
    actual = _decimal(closing_cash, field="closing_cash", minimum=Decimal("0"), quantum=MONEY_QUANTUM)
    denomination_summary = counted_denominations or {}
    if denomination_summary:
        counted_total = Decimal("0")
        for denomination, quantity in denomination_summary.items():
            denomination_value = _decimal(denomination, field="denomination", minimum=Decimal("0"), quantum=MONEY_QUANTUM)
            quantity_value = _decimal(quantity, field="denomination_quantity", minimum=Decimal("0"), quantum=Decimal("1"))
            counted_total += denomination_value * quantity_value
        actual = counted_total.quantize(MONEY_QUANTUM)
    variance = (actual - expected).quantize(MONEY_QUANTUM)
    if variance and not str(variance_reason or "").strip():
        raise ValidationError("Enter a reason for the cash variance.")
    payment_summary = {}
    for row in POSPayment.objects.filter(order__session=locked, order__status=POSOrder.Status.PAID).values("payment_method__code").annotate(total=Sum("amount")):
        payment_summary[row["payment_method__code"]] = str(row["total"] or 0)
    locked.cash_sales_total = cash_sales
    locked.cash_in_total = cash_in
    locked.cash_out_total = cash_out
    locked.expected_closing_cash = expected
    locked.closing_cash = actual
    locked.variance_amount = variance
    locked.variance_reason = str(variance_reason or "")[:2000]
    locked.closing_summary = {
        "payment_totals": payment_summary, "cash_in": str(cash_in), "cash_out": str(cash_out),
        "orders": POSOrder.objects.filter(session=locked, status=POSOrder.Status.PAID).count(),
        "counted_denominations": denomination_summary,
    }
    locked.status = POSSession.Status.CLOSED
    locked.closed_by = actor
    locked.closed_at = timezone.now()
    locked.save(update_fields=[
        "cash_sales_total", "cash_in_total", "cash_out_total", "expected_closing_cash", "closing_cash",
        "variance_amount", "variance_reason", "closing_summary", "status", "closed_by", "closed_at", "updated_at",
    ])
    if locked.register.profile_id:
        publish_pos_event(
            profile=locked.register.profile, model_name="POSSession", record_identifier=locked.pk, operation="update",
            payload={"status": locked.status, "expected_closing_cash": str(expected), "variance": str(variance)},
        )
    return locked


@transaction.atomic
def redeem_terminal_loyalty(*, order, wallet, points, actor):
    """Redeem member points against an open order with an auditable transaction."""
    locked_order = POSOrder.objects.select_for_update().select_related("profile", "session").get(pk=order.pk)
    locked_wallet = LoyaltyWallet.objects.select_for_update().select_related("program").get(pk=wallet.pk)
    points = _decimal(points, field="points", minimum=MONEY_QUANTUM, quantum=MONEY_QUANTUM)
    if locked_order.status != POSOrder.Status.OPEN:
        raise ValidationError("Loyalty can only be redeemed on an open order.")
    if not locked_order.customer_id or locked_wallet.member_id != locked_order.customer_id:
        raise ValidationError("The loyalty wallet does not belong to this order customer.")
    if not locked_wallet.active or locked_wallet.points_balance < points:
        raise ValidationError("The loyalty wallet balance is insufficient.")
    if points < locked_wallet.program.minimum_redemption:
        raise ValidationError(f"Minimum redemption is {locked_wallet.program.minimum_redemption} points.")
    value = (points * locked_wallet.program.point_currency_rate).quantize(MONEY_QUANTUM)
    value = min(value, locked_order.subtotal_amount - locked_order.discount_amount).quantize(MONEY_QUANTUM)
    if value <= 0:
        raise ValidationError("The order has no redeemable balance.")
    locked_wallet.points_balance -= points
    locked_wallet.save(update_fields=["points_balance", "updated_at"])
    LoyaltyTransaction.objects.create(
        wallet=locked_wallet, order=locked_order, transaction_type="redeem", points=-points,
        balance_after=locked_wallet.points_balance, reference=f"REDEEM-{locked_order.number}",
    )
    locked_order.discount_amount = (locked_order.discount_amount + value).quantize(MONEY_QUANTUM)
    _apply_terminal_charges(locked_order, locked_order.profile)
    publish_pos_event(
        profile=locked_order.profile, model_name="POSOrder", record_identifier=locked_order.pk, operation="update",
        payload={"discount_amount": str(locked_order.discount_amount), "loyalty_points": str(points)},
    )
    return locked_order, locked_wallet, value


@transaction.atomic
def enroll_terminal_loyalty(*, profile, customer):
    if profile is None:
        raise ValidationError("Assign an active POS profile to the session first.")
    if not profile.allow_loyalty:
        raise ValidationError("Loyalty is disabled for this POS profile.")
    program = LoyaltyProgram.objects.filter(company_id=profile.company_id, active=True).filter(
        Q(valid_from__isnull=True) | Q(valid_from__lte=timezone.localdate())
    ).filter(Q(valid_until__isnull=True) | Q(valid_until__gte=timezone.localdate())).order_by("id").first()
    if not program:
        raise ValidationError("No active loyalty program is configured for this company.")
    wallet, created = LoyaltyWallet.objects.get_or_create(
        program=program, member=customer,
        defaults={"points_balance": Decimal("0"), "lifetime_points": Decimal("0"), "active": True},
    )
    wallet = LoyaltyWallet.objects.select_for_update().get(pk=wallet.pk)
    _expire_due_loyalty_points(wallet)
    if created:
        welcome = LoyaltyWelcomePoint.objects.filter(program=program, active=True).filter(
            Q(start_date__isnull=True) | Q(start_date__lte=timezone.localdate())
        ).filter(Q(end_date__isnull=True) | Q(end_date__gte=timezone.localdate())).aggregate(total=Sum("bonus_points"))["total"] or 0
        if welcome:
            points = Decimal(welcome).quantize(MONEY_QUANTUM)
            wallet.points_balance = points
            wallet.lifetime_points = points
            wallet.save(update_fields=["points_balance", "lifetime_points", "updated_at"])
            LoyaltyTransaction.objects.create(
                wallet=wallet, transaction_type="opening", points=points,
                balance_after=points, reference=f"WELCOME-{customer.pk}",
                expires_at=(timezone.now() + timedelta(days=program.point_expiry_days)) if program.point_expiry_days else None,
            )
    return wallet, created


@transaction.atomic
def expire_terminal_loyalty_wallet(*, wallet, actor, reason="Manual expiry"):
    locked = LoyaltyWallet.objects.select_for_update().get(pk=wallet.pk)
    points = locked.points_balance
    if points <= 0:
        return locked
    locked.points_balance = Decimal("0")
    locked.save(update_fields=["points_balance", "updated_at"])
    LoyaltyTransaction.objects.create(
        wallet=locked, transaction_type="expiry", points=-points,
        balance_after=locked.points_balance, reference=f"EXPIRY-{locked.pk}-{timezone.localdate():%Y%m%d}", notes=reason[:500],
    )
    return locked


@transaction.atomic
def create_terminal_internal_usage(*, session, profile, reason, items, actor, order=None, note=""):
    if profile is None:
        raise ValidationError("Assign an active POS profile to the session first.")
    if not profile.internal_consumption_enabled:
        raise ValidationError("Internal consumption is disabled for this POS profile.")
    locked_reason = POSInternalConsumptionReason.objects.get(pk=reason.pk, company_id=profile.company_id, active=True)
    if locked_reason.consumption_type == "wastage" and not profile.allow_wastage:
        raise ValidationError("Wastage is disabled for this POS profile.")
    if locked_reason.consumption_type == "complimentary" and not profile.allow_complimentary:
        raise ValidationError("Complimentary usage is disabled for this POS profile.")
    if locked_reason.consumption_type == "employee_meal" and not profile.allow_employee_meal:
        raise ValidationError("Employee meal is disabled for this POS profile.")
    usage = POSInternalUsage.objects.create(
        reference=f"IU-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        usage_type=locked_reason.consumption_type, reason=locked_reason, profile=profile,
        session=session, order=order, recorded_by=actor, note=(note or "")[:2000],
    )
    for sequence, item in enumerate(items, start=1):
        product = item["product"]
        quantity = _decimal(item.get("quantity", 1), field="quantity", minimum=QTY_QUANTUM, quantum=QTY_QUANTUM)
        POSInternalUsageLine.objects.create(
            usage=usage, product=product, sequence=sequence, quantity=quantity,
            unit=getattr(product, "unit", "Unit") or "Unit", note=(item.get("note") or "")[:240],
        )
        _post_stock_move_once(
            product=product, warehouse=profile.warehouse, quantity=quantity,
            direction=StockMove.Direction.OUT, reference=f"{usage.reference}-{product.pk}-{sequence}",
            actor=actor, note=f"POS internal consumption: {usage.reference}",
        )
    publish_pos_event(
        profile=profile, model_name="POSInternalUsage", record_identifier=usage.pk, operation="create",
        payload={"reference": usage.reference, "usage_type": usage.usage_type},
    )
    return usage


@transaction.atomic
def redeem_terminal_employee_meal(*, order, program, program_line, employee, actor, idempotency_key):
    locked_order = POSOrder.objects.select_for_update().select_related("profile", "session").get(pk=order.pk)
    profile = locked_order.profile or locked_order.session.register.profile
    if not profile or not profile.allow_employee_meal:
        raise ValidationError("Employee meal is disabled for this POS profile.")
    employee = Employee.objects.get(pk=employee.pk, company_id=profile.company_id, status=Employee.Status.ACTIVE)
    program = EmployeeMealProgram.objects.get(pk=program.pk, company_id=profile.company_id, active=True)
    program_line = EmployeeMealProgramLine.objects.get(pk=program_line.pk, program=program)
    today = timezone.localdate()
    if today < program.valid_from or (program.valid_until and today > program.valid_until):
        raise ValidationError("The employee meal program is not valid today.")
    if program.profiles.exists() and not program.profiles.filter(pk=profile.pk).exists():
        raise ValidationError("The employee meal program is not enabled for this POS profile.")
    for line in locked_order.lines.select_related("product"):
        if program_line.eligible_menu_basis == "product" and not program_line.eligible_products.filter(pk=line.product_id).exists():
            raise ValidationError(f"{line.product.name} is not eligible for this employee meal.")
        if program_line.eligible_menu_basis == "category" and not program_line.eligible_categories.filter(pk__in=line.product.pos_categories.values("pk")).exists():
            raise ValidationError(f"{line.product.name} is not eligible for this employee meal.")
    payload_hash = hashlib.sha256(json.dumps({"order": locked_order.pk, "employee": employee.pk, "line": program_line.pk}, sort_keys=True).encode()).hexdigest()
    existing = EmployeeMealProgramRecord.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.payload_hash != payload_hash:
            raise ValidationError("The idempotency key was already used for a different meal redemption.")
        return existing
    total = locked_order.total
    if program_line.benefit_type == "full":
        covered = total
    elif program_line.benefit_type == "free_item":
        remaining_free = program_line.free_item_quantity
        covered = Decimal("0")
        for line in locked_order.lines.all():
            covered += line.unit_price * min(line.quantity, remaining_free)
            remaining_free = max(Decimal("0"), remaining_free - line.quantity)
    else:
        covered = min(total, program_line.budget_limit)
    covered = max(Decimal("0"), covered).quantize(MONEY_QUANTUM)
    record = EmployeeMealProgramRecord.objects.create(
        reference=f"MEAL-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        idempotency_key=idempotency_key, payload_hash=payload_hash, program=program,
        program_line=program_line, employee=employee, profile=profile, session=locked_order.session,
        order=locked_order, redeemed_by=actor, company_covered_amount=covered,
        employee_payable_amount=max(total - covered, Decimal("0")).quantize(MONEY_QUANTUM),
        actual_meal_cost=total,
        item_snapshot=[{"product_id": line.product_id, "quantity": str(line.quantity), "amount": str(line.subtotal)} for line in locked_order.lines.all()],
    )
    remaining = covered
    for sequence, line in enumerate(locked_order.lines.select_related("product"), start=1):
        line_amount = max(line.subtotal, Decimal("0"))
        line_covered = min(line_amount, remaining)
        remaining -= line_covered
        covered_qty = (line.quantity * line_covered / line_amount).quantize(QTY_QUANTUM) if line_amount else Decimal("0")
        EmployeeMealProgramRecordLine.objects.create(
            record=record, order_line=line, sequence=sequence, product_name_snapshot=line.product.name,
            ordered_quantity=line.quantity, covered_quantity=covered_qty, company_covered_amount=line_covered,
            employee_payable_amount=max(line_amount - line_covered, Decimal("0")).quantize(MONEY_QUANTUM),
            net_amount=line_amount, coverage_status="covered" if line_covered == line_amount else ("partial" if line_covered else "excluded"),
        )
    publish_pos_event(
        profile=profile, model_name="EmployeeMealProgramRecord", record_identifier=record.pk, operation="create",
        payload={"reference": record.reference, "order_id": locked_order.pk},
    )
    return record


@transaction.atomic
def create_central_kitchen_outlet_order(*, demand, central_warehouse, actor):
    locked_demand = POSStockDemand.objects.select_for_update().select_related("profile", "profile__warehouse", "company").get(pk=demand.pk)
    profile = locked_demand.profile
    if central_warehouse.company_id != locked_demand.company_id or central_warehouse.pk == profile.warehouse_id:
        raise ValidationError("Select a different central warehouse from the outlet warehouse.")
    reference = f"OO-{locked_demand.reference}"[:64]
    outlet_order, created = POSOutletOrder.objects.get_or_create(
        company_id=locked_demand.company_id, reference=reference,
        defaults={"profile": profile, "central_warehouse": central_warehouse, "status": POSOutletOrder.Status.SUBMITTED, "notes": f"From {locked_demand.reference}"},
    )
    if not created:
        return outlet_order
    for line in locked_demand.lines.select_related("product"):
        POSOutletOrderLine.objects.create(
            order=outlet_order, product=line.product, requested_quantity=line.demanded_quantity,
            unit=line.unit,
        )
    publish_pos_event(
        profile=profile, model_name="POSOutletOrder", record_identifier=outlet_order.pk, operation="create",
        payload={"reference": outlet_order.reference, "status": outlet_order.status},
    )
    return outlet_order


@transaction.atomic
def update_central_kitchen_flow(*, outlet_order, action, actor, received_lines=None, picked_lines=None, lot_serials=None, shortage_reason=""):
    locked = POSOutletOrder.objects.select_for_update().select_related("profile", "profile__warehouse").get(pk=outlet_order.pk)
    transitions = {
        "submit": (POSOutletOrder.Status.DRAFT, POSOutletOrder.Status.SUBMITTED),
        "approve": (POSOutletOrder.Status.SUBMITTED, POSOutletOrder.Status.APPROVED),
        "prepare": ({POSOutletOrder.Status.SUBMITTED, POSOutletOrder.Status.APPROVED}, POSOutletOrder.Status.PREPARING),
        "dispatch": (POSOutletOrder.Status.PREPARING, POSOutletOrder.Status.DISPATCHED),
        "receive": (POSOutletOrder.Status.DISPATCHED, POSOutletOrder.Status.RECEIVED),
        "cancel": ({POSOutletOrder.Status.DRAFT, POSOutletOrder.Status.SUBMITTED}, POSOutletOrder.Status.CANCELLED),
    }
    if action not in transitions:
        raise ValidationError("Unsupported central kitchen action.")
    allowed, target = transitions[action]
    if locked.status not in (allowed if isinstance(allowed, set) else {allowed}):
        raise ValidationError("That central kitchen action is not available for the current status.")
    if action == "prepare" and locked.requires_approval and not locked.approved_by_id:
        raise ValidationError("This central kitchen order requires approval before preparation.")
    if action == "approve":
        locked.approved_by = actor
        locked.approved_at = timezone.now()
        locked.approval_note = str(shortage_reason or "Approved from POS terminal")[:2000]
        locked.save(update_fields=["approved_by", "approved_at", "approval_note", "updated_at"])
    lines = list(locked.lines.select_for_update().all())
    if action == "prepare":
        for line in lines:
            picked = (picked_lines or {}).get(str(line.pk), line.requested_quantity)
            if isinstance(picked, dict):
                picked = picked.get("quantity", line.requested_quantity)
            line.prepared_quantity = _decimal(picked, field="prepared_quantity", minimum=Decimal("0"), quantum=QTY_QUANTUM)
            if line.prepared_quantity > line.requested_quantity:
                raise ValidationError("Prepared quantity cannot exceed requested quantity.")
            line.save(update_fields=["prepared_quantity", "updated_at"])
    if action == "dispatch":
        shortages = [line for line in lines if (line.prepared_quantity or 0) < line.requested_quantity]
        if shortages and not str(shortage_reason or "").strip():
            raise ValidationError("A shortage reason is required before dispatching a short-picked outlet order.")
        transfer, _ = POSInventoryTransfer.objects.get_or_create(
            company_id=locked.company_id, reference=f"TR-{locked.reference}"[:64],
            defaults={"source_warehouse": locked.central_warehouse, "destination_warehouse": locked.profile.warehouse, "notes": f"From {locked.reference}"},
        )
        for line in lines:
            quantity = line.prepared_quantity
            if quantity <= 0:
                continue
            transfer_line, _ = POSInventoryTransferLine.objects.get_or_create(
                transfer=transfer, product=line.product,
                defaults={"quantity": quantity, "unit": line.unit},
            )
            lot_serial = (lot_serials or {}).get(str(line.pk), "")
            if lot_serial:
                transfer_line.lot_serial = str(lot_serial)[:120]
                transfer_line.save(update_fields=["lot_serial", "updated_at"])
            _post_stock_move_once(
                product=line.product, warehouse=locked.central_warehouse, quantity=quantity,
                direction=StockMove.Direction.OUT, reference=f"{transfer.reference}-OUT-{line.product_id}",
                actor=actor, note=f"Central kitchen dispatch: {locked.reference}",
            )
        transfer.status = POSInventoryTransfer.Status.IN_TRANSIT
        transfer.dispatched_at = timezone.now()
        if shortages:
            locked.notes = f"{locked.notes}\nShortage: {str(shortage_reason)[:500]}".strip()
            locked.save(update_fields=["notes", "updated_at"])
        transfer.save(update_fields=["status", "dispatched_at", "updated_at"])
    if action == "receive":
        received_lines = received_lines or {}
        for line in lines:
            quantity = received_lines.get(str(line.pk), line.prepared_quantity)
            line.received_quantity = _decimal(quantity, field="received_quantity", minimum=Decimal("0"), quantum=QTY_QUANTUM)
            if line.received_quantity > line.prepared_quantity:
                raise ValidationError("Received quantity cannot exceed the dispatched quantity.")
            line.save(update_fields=["received_quantity", "updated_at"])
        transfer = POSInventoryTransfer.objects.filter(reference=f"TR-{locked.reference}"[:64]).first()
        if transfer:
            transfer.status = POSInventoryTransfer.Status.RECEIVED
            transfer.received_at = timezone.now()
            transfer.save(update_fields=["status", "received_at", "updated_at"])
            outlet_lines_by_product = {line.product_id: line for line in lines}
            for line in transfer.lines.all():
                outlet_line = outlet_lines_by_product.get(line.product_id)
                received = received_lines.get(
                    str(line.pk),
                    received_lines.get(str(outlet_line.pk), line.quantity) if outlet_line else line.quantity,
                )
                line.received_quantity = _decimal(received, field="received_quantity", minimum=Decimal("0"), quantum=QTY_QUANTUM)
                if line.received_quantity > line.quantity:
                    raise ValidationError("Received quantity cannot exceed the transferred quantity.")
                line.save(update_fields=["received_quantity", "updated_at"])
                _post_stock_move_once(
                    product=line.product, warehouse=locked.profile.warehouse, quantity=line.received_quantity,
                    direction=StockMove.Direction.IN, reference=f"{transfer.reference}-IN-{line.product_id}",
                    actor=actor, note=f"Central kitchen receive: {locked.reference}",
                )
    locked.status = target
    locked.save(update_fields=["status", "updated_at"])
    publish_pos_event(
        profile=locked.profile, model_name="POSOutletOrder", record_identifier=locked.pk, operation="update",
        payload={"reference": locked.reference, "status": locked.status},
    )
    return locked


@transaction.atomic
def split_terminal_order(*, order, line_quantities, actor):
    """Split selected quantities into a second open order without losing audit history."""
    locked = POSOrder.objects.select_for_update().select_related("session", "profile", "restaurant_table").get(pk=order.pk)
    if locked.status != POSOrder.Status.OPEN:
        raise ValidationError("Only open orders can be split.")
    if not line_quantities:
        raise ValidationError("Select at least one order line to split.")
    new_order = POSOrder.objects.create(
        session=locked.session, profile=locked.profile, number=_new_order_number(), customer_id=locked.customer_id,
        order_type=locked.order_type, restaurant_table=locked.restaurant_table,
        guest_display_name=locked.guest_display_name, pax=locked.pax, notes=f"Split from {locked.number}",
        queue_number=locked.queue_number,
    )
    moved = 0
    for line_id, raw_quantity in line_quantities.items():
        line = locked.lines.select_for_update().select_related("product").get(pk=line_id)
        quantity = _decimal(raw_quantity, field="quantity", minimum=QTY_QUANTUM, quantum=QTY_QUANTUM)
        if quantity > line.quantity:
            raise ValidationError("Split quantity cannot exceed the original line quantity.")
        POSOrderLine.objects.create(
            order=new_order, product=line.product, quantity=quantity, unit_price=line.unit_price,
            discount_percent=line.discount_percent, discount_amount=(line.discount_amount * quantity / line.quantity).quantize(MONEY_QUANTUM),
            tax_amount=(line.tax_amount * quantity / line.quantity).quantize(MONEY_QUANTUM),
            fnb_state=line.fnb_state, kitchen_station=line.kitchen_station, combo_snapshot=line.combo_snapshot, notes=line.notes,
        )
        line.quantity -= quantity
        if line.quantity <= 0:
            line.delete()
        else:
            line.save(update_fields=["quantity", "updated_at"])
        moved += 1
    if not moved:
        raise ValidationError("No order lines were split.")
    _apply_terminal_charges(new_order, locked.profile)
    locked.refresh_from_db()
    _apply_terminal_charges(locked, locked.profile)
    profile = locked.profile or locked.session.register.profile
    if profile:
        publish_pos_event(profile=profile, model_name="POSOrder", record_identifier=new_order.pk, operation="create", payload={"number": new_order.number, "status": new_order.status, "split_from": locked.number})
        publish_pos_event(profile=profile, model_name="POSOrder", record_identifier=locked.pk, operation="update", payload={"number": locked.number, "status": locked.status})
    return new_order


@transaction.atomic
def merge_terminal_orders(*, target_order, source_order, actor):
    """Merge two unpaid orders from the same register/table into the target order."""
    target = POSOrder.objects.select_for_update().select_related("session", "profile", "restaurant_table").get(pk=target_order.pk)
    source = POSOrder.objects.select_for_update().get(pk=source_order.pk)
    if target.pk == source.pk or target.status != POSOrder.Status.OPEN or source.status != POSOrder.Status.OPEN:
        raise ValidationError("Both orders must be different open orders.")
    if target.session_id != source.session_id or target.order_type != source.order_type or target.restaurant_table_id != source.restaurant_table_id:
        raise ValidationError("Orders must share the same session, order type, and table.")
    for line in source.lines.select_related("product"):
        POSOrderLine.objects.create(
            order=target, product=line.product, quantity=line.quantity, unit_price=line.unit_price,
            discount_percent=line.discount_percent, discount_amount=line.discount_amount, tax_amount=line.tax_amount,
            fnb_state=line.fnb_state, kitchen_station=line.kitchen_station, combo_snapshot=line.combo_snapshot, notes=line.notes,
        )
    source.lines.all().delete()
    source.status = POSOrder.Status.CANCELLED
    source.notes = f"Merged into {target.number}"
    source.save(update_fields=["status", "notes", "updated_at"])
    target.refresh_from_db()
    _apply_terminal_charges(target, target.profile)
    profile = target.profile or target.session.register.profile
    if profile:
        publish_pos_event(profile=profile, model_name="POSOrder", record_identifier=target.pk, operation="update", payload={"number": target.number, "status": target.status, "merged_from": source.number})
    return target
