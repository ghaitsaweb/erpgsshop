import base64
import hashlib
import hmac
import json
import os
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import csrf_exempt

from core.models import Contact, Employee, Product, Warehouse
from django.utils import timezone

from .access import can_pos_entity_action, scope_pos_queryset
from .models import KitchenTicket, POSOrder, POSSession, RestaurantTable
from .retail_models import (
    EmployeeMealProgram,
    EmployeeMealProgramLine,
    LoyaltyWallet,
    POSArea,
    POSCashDrawerLog,
    POSCombo,
    POSDevice,
    POSFNBSyncCommand,
    POSInternalConsumptionReason,
    POSInventoryTransfer,
    POSOmnichannelProductMapping,
    POSOutletOrder,
    POSPaymentMethod,
    POSProductAvailability,
    POSProductCategory,
    POSProfile,
    POSRealtimeChange,
    POSReservation,
    POSStockDemand,
)
from .terminal_services import (
    cancel_terminal_order,
    close_terminal_session,
    create_central_kitchen_outlet_order,
    create_terminal_internal_usage,
    create_terminal_stock_demand,
    convert_terminal_reservation,
    create_terminal_order,
    enroll_terminal_loyalty,
    expire_terminal_loyalty_wallet,
    pay_terminal_order,
    process_terminal_return,
    redeem_terminal_employee_meal,
    redeem_terminal_loyalty,
    refund_terminal_order,
    split_terminal_order,
    merge_terminal_orders,
    _terminal_unit_price,
    _active_pricelist,
    update_terminal_table_layout,
    update_terminal_kitchen_ticket,
    update_central_kitchen_flow,
)
from .hardware import customer_display_command, open_cash_drawer_command, receipt_command


def _error_messages(error):
    if hasattr(error, "message_dict"):
        return {key: [str(value) for value in values] for key, values in error.message_dict.items()}
    return {"__all__": [str(message) for message in getattr(error, "messages", [error])]}


def _payload(request):
    if request.content_type and "application/json" in request.content_type:
        try:
            return json.loads(request.body or "{}")
        except json.JSONDecodeError as exc:
            raise ValidationError("Invalid JSON payload.") from exc
    data = request.POST.dict()
    if data.get("items"):
        try:
            data["items"] = json.loads(data["items"])
        except json.JSONDecodeError as exc:
            raise ValidationError("Invalid items payload.") from exc
    return data


def _serialize_order(order, accounting=None, include_lines=False):
    payload = {
        "id": order.pk,
        "number": order.number,
        "status": order.status,
        "order_type": order.order_type,
        "total": str(order.total),
        "paid_amount": str(order.paid_amount),
        "remaining_amount": str(max(order.total - order.paid_amount, 0)),
        "subtotal": str(order.subtotal_amount),
        "discount_amount": str(order.discount_amount),
        "service_charge": str(order.service_charge_amount),
        "takeaway_fee": str(order.takeaway_fee_amount),
        "accounting_status": accounting.status if accounting else None,
        "restaurant_table_id": order.restaurant_table_id,
        "queue_number": order.queue_number,
        "guest_display_name": order.guest_display_name,
        "pax": order.pax,
        "is_preorder": order.is_preorder,
        "fulfillment_date": order.fulfillment_date.isoformat() if order.fulfillment_date else None,
        "fnb_state": order.fnb_state,
        "updated_at": order.updated_at.isoformat(),
    }
    if include_lines:
        payload["items"] = [
            {
                "product_id": line.product_id,
                "name": line.product.name,
                "quantity": str(line.quantity),
                "unit_price": str(line.unit_price),
                "notes": line.notes,
                "kitchen_station": line.kitchen_station,
                "combo_snapshot": line.combo_snapshot,
            }
            for line in order.lines.select_related("product").all()
        ]
        payload["return_lines"] = [
            {"id": line.pk, "reference": line.return_reference, "source_line_id": line.source_line_id,
             "quantity": str(line.quantity), "refund_amount": str(line.refund_amount), "return_type": line.return_type, "status": line.status}
            for line in order.return_lines.all()
        ]
    return payload


def _area_key(table):
    return f"area:{table.pos_area_id}" if table.pos_area_id else f"legacy:{table.area or 'Main'}"


def _serialize_table(table):
    return {
        "id": table.pk,
        "name": table.name,
        "area_key": _area_key(table),
        "area_name": table.pos_area.name if table.pos_area_id else (table.area or "Main"),
        "seats": table.seats,
        "shape": table.shape,
        "x": table.x_position,
        "y": table.y_position,
        "width": float(table.width),
        "height": float(table.height),
        "status": getattr(table, "terminal_status", table.status),
        "updated_at": table.updated_at.isoformat(),
    }


def _serialize_ticket(ticket):
    return {
        "id": ticket.pk,
        "reference": ticket.reference,
        "order_id": ticket.order_id,
        "order_number": ticket.order.number,
        "station": ticket.station,
        "status": ticket.status,
        "sent_at": ticket.sent_at.isoformat(),
        "updated_at": ticket.updated_at.isoformat(),
        "lines": [{"id": line.pk, "order_line_id": line.order_line_id, "product": line.order_line.product.name, "quantity": str(line.quantity), "status": line.status} for line in ticket.lines.select_related("order_line__product").all()],
    }


def _terminal_context(request):
    profiles = scope_pos_queryset(
        request.user, "pos-profiles", POSProfile.objects.filter(active=True).select_related("warehouse")
    )
    sessions = scope_pos_queryset(
        request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN, register__active=True)
    ).select_related("register__profile")
    requested_session = request.GET.get("session")
    session = sessions.filter(pk=requested_session).first() if requested_session else sessions.first()
    profile = session.register.profile if session and session.register.profile_id else profiles.first()
    if profile and session and session.register.profile_id != profile.pk:
        profile = session.register.profile
    company_id = profile.company_id if profile else None
    products = list(
        Product.objects.filter(company_id=company_id, active=True)
        .prefetch_related("pos_categories")
        .order_by("name")
        if company_id
        else []
    )
    if profile and profile.validate_product_availability:
        availability = {
            row.product_id: row
            for row in POSProductAvailability.objects.filter(
                profile_id=profile.pk,
                product_id__in=[product.pk for product in products],
            ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
        }
        products = [
            product for product in products
            if availability.get(product.pk) is None
            or availability[product.pk].status == "available"
            or (availability[product.pk].status == "sold_out" and profile.allow_oversell)
        ]
    if profile:
        pricelist = _active_pricelist(profile)
        combo_ids = dict(
            POSCombo.objects.filter(product_id__in=[product.pk for product in products], active=True)
            .values_list("product_id", "pk")
        )
        for product in products:
            product.terminal_price = _terminal_unit_price(profile, product, pricelist=pricelist)
            product.combo_id = combo_ids.get(product.pk)
    categories = list(POSProductCategory.objects.filter(company_id=company_id, active=True).order_by("sequence", "name") if company_id else [])
    payment_methods = []
    tables = []
    areas = []
    reservations = []
    if profile:
        configured = profile.payment_method_lines.filter(selected=True, payment_method__active=True).select_related("payment_method")
        if profile.payment_method_lines.exists():
            payment_methods = [
                line.payment_method
                for line in configured.order_by("sequence", "payment_method__name")
            ]
        else:
            payment_methods = list(
                POSPaymentMethod.objects.filter(company_id=profile.company_id, active=True)
                .order_by("sequence", "name")
            )
    if session and profile and profile.profile_type == POSProfile.ProfileType.FNB:
        tables = list(
            RestaurantTable.objects.filter(register=session.register)
            .select_related("pos_area")
            .order_by("area", "name")
        )
        areas = list(POSArea.objects.filter(company_id=profile.company_id, active=True).order_by("name"))
        reservations = list(
            POSReservation.objects.filter(
                profile=profile,
                state__in=[POSReservation.State.CONFIRMED, POSReservation.State.SEATED],
                converted_order__isnull=True,
            )
            .select_related("customer", "primary_table", "area")
            .order_by("reservation_date", "start_time")[:100]
        )
    return {
        "sessions": sessions,
        "session": session,
        "profile": profile,
        "products": products,
        "categories": categories,
        "payment_methods": payment_methods,
        "tables": tables,
        "areas": areas,
        "reservations": reservations,
    }


@login_required
def terminal(request):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    context = _terminal_context(request)
    return render(request, "pos/terminal.html", context)


@login_required
@require_POST
def terminal_order_create(request):
    if not can_pos_entity_action(request.user, "pos-orders", "add"):
        return JsonResponse({"error": "You do not have permission to create POS orders."}, status=403)
    try:
        data = _payload(request)
        sessions = scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN))
        session = get_object_or_404(sessions.select_related("register__profile"), pk=data.get("session_id"))
        profile = session.register.profile
        if profile is None:
            raise ValidationError("Assign a POS profile to this register first.")
        raw_items = data.get("items") or []
        product_ids = {int(item["product_id"]) for item in raw_items}
        products = Product.objects.filter(
            company_id=session.register.company_id, active=True, pk__in=product_ids
        ).prefetch_related("pos_categories").in_bulk()
        items = []
        for item in raw_items:
            product = products.get(int(item["product_id"]))
            if product is None:
                raise ValidationError("One or more products are not available for this company.")
            items.append({
                "product": product, "quantity": item.get("quantity", 1),
                "unit_price": item.get("unit_price", product.sale_price),
                "notes": item.get("notes", ""), "kitchen_station": item.get("kitchen_station", ""),
                "combo_snapshot": item.get("combo_snapshot"),
            })
        table = None
        if data.get("table_id"):
            table = get_object_or_404(RestaurantTable, pk=data["table_id"])
        customer = None
        if data.get("customer_id"):
            customer = get_object_or_404(Contact, pk=data["customer_id"], company_id=session.register.company_id)
        reservation = None
        if data.get("reservation_id"):
            reservation = get_object_or_404(
                scope_pos_queryset(request.user, "pos-reservations", POSReservation.objects.all()),
                pk=data["reservation_id"],
            )
            order = convert_terminal_reservation(
                reservation=reservation,
                session=session,
                profile=profile,
                actor=request.user,
                items=items or None,
            )
        else:
            order = create_terminal_order(
                session=session,
                profile=profile,
                items=items,
                order_type=data.get("order_type", POSOrder.OrderType.RETAIL),
                restaurant_table=table,
                customer=customer,
                notes=data.get("notes", ""),
                guest_display_name=data.get("guest_display_name", ""),
                pax=data.get("pax", 1),
                discount_amount=data.get("discount_amount", 0),
                is_preorder=bool(data.get("is_preorder")),
                fulfillment_date=data.get("fulfillment_date") or None,
                promotion_code=data.get("promotion_code", ""),
                client_request_id=data.get("client_request_id", ""),
                actor=request.user,
            )
        return JsonResponse({"order": _serialize_order(order), "message": "Order created."}, status=201)
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_order_pay(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to pay POS orders."}, status=403)
    try:
        data = _payload(request)
        orders = scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all())
        order = get_object_or_404(orders, pk=order_id)
        method = get_object_or_404(POSPaymentMethod, pk=data.get("payment_method_id"))
        paid_order, accounting = pay_terminal_order(
            order=order,
            payment_method=method,
            actor=request.user,
            amount=data.get("amount"),
            reference=data.get("reference", ""),
            approval_code=data.get("approval_code", ""),
            local_uuid=data.get("local_uuid", ""),
        )
        message = "Payment posted to accounting." if accounting else "Partial payment recorded."
        return JsonResponse({"order": _serialize_order(paid_order, accounting), "message": message})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_session_close(request, session_id):
    if not can_pos_entity_action(request.user, "pos-sessions", "change"):
        return JsonResponse({"error": "You do not have permission to close POS sessions."}, status=403)
    try:
        data = _payload(request)
        session = get_object_or_404(
            scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.all()), pk=session_id,
        )
        closed = close_terminal_session(
            session=session, actor=request.user, closing_cash=data.get("closing_cash", 0),
            variance_reason=data.get("variance_reason", ""), counted_denominations=data.get("counted_denominations") or {},
        )
        return JsonResponse({
            "session": {"id": closed.pk, "status": closed.status, "closing_cash": str(closed.closing_cash),
                        "expected_closing_cash": str(closed.expected_closing_cash), "variance_amount": str(closed.variance_amount)},
            "message": "POS session closed and reconciled.",
        })
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_order_loyalty(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to redeem loyalty points."}, status=403)
    try:
        data = _payload(request)
        order = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id)
        wallet = get_object_or_404(LoyaltyWallet.objects.filter(member_id=order.customer_id, active=True), pk=data.get("wallet_id"))
        updated, wallet, value = redeem_terminal_loyalty(
            order=order, wallet=wallet, points=data.get("points"), actor=request.user,
        )
        return JsonResponse({"order": _serialize_order(updated), "wallet": {"id": wallet.pk, "points_balance": str(wallet.points_balance)}, "redeemed_value": str(value)})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_loyalty_enroll(request):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to enroll loyalty members."}, status=403)
    try:
        data = _payload(request)
        session = get_object_or_404(
            scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN)).select_related("register__profile"),
            pk=data.get("session_id"),
        )
        customer = get_object_or_404(Contact, pk=data.get("customer_id"), company_id=session.register.company_id, active=True)
        wallet, created = enroll_terminal_loyalty(profile=session.register.profile, customer=customer)
        return JsonResponse({"wallet": {"id": wallet.pk, "program": wallet.program.name, "points_balance": str(wallet.points_balance), "lifetime_points": str(wallet.lifetime_points)}, "created": created})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_loyalty_expire(request, wallet_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to expire loyalty points."}, status=403)
    try:
        wallet = get_object_or_404(LoyaltyWallet, pk=wallet_id, active=True)
        expired = expire_terminal_loyalty_wallet(wallet=wallet, actor=request.user, reason=_payload(request).get("reason", "Manual expiry"))
        return JsonResponse({"wallet": {"id": expired.pk, "points_balance": str(expired.points_balance)}, "message": "Loyalty points expired."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_order_split(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to split POS orders."}, status=403)
    try:
        data = _payload(request)
        order = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id)
        quantities = data.get("line_quantities") or {}
        split = split_terminal_order(order=order, line_quantities=quantities, actor=request.user)
        return JsonResponse({"order": _serialize_order(split, include_lines=True), "message": "Order split."}, status=201)
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_order_merge(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to merge POS orders."}, status=403)
    try:
        data = _payload(request)
        target = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id)
        source = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=data.get("source_order_id"))
        merged = merge_terminal_orders(target_order=target, source_order=source, actor=request.user)
        return JsonResponse({"order": _serialize_order(merged, include_lines=True), "message": "Orders merged."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_internal_usage(request):
    if not can_pos_entity_action(request.user, "pos-internal-usages", "add"):
        return JsonResponse({"error": "You do not have permission to record internal consumption."}, status=403)
    try:
        data = _payload(request)
        session = get_object_or_404(
            scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN)).select_related("register__profile"),
            pk=data.get("session_id"),
        )
        profile = session.register.profile
        reason = get_object_or_404(POSInternalConsumptionReason, pk=data.get("reason_id"), company_id=session.register.company_id)
        raw_items = data.get("items") or []
        products = Product.objects.filter(company_id=session.register.company_id, active=True, pk__in=[item["product_id"] for item in raw_items]).in_bulk()
        items = [{"product": products[int(item["product_id"])], "quantity": item.get("quantity", 1), "note": item.get("note", "")} for item in raw_items if int(item["product_id"]) in products]
        if len(items) != len(raw_items):
            raise ValidationError("One or more products are not available for this company.")
        usage = create_terminal_internal_usage(session=session, profile=profile, reason=reason, items=items, actor=request.user, note=data.get("note", ""))
        return JsonResponse({"usage": {"id": usage.pk, "reference": usage.reference, "usage_type": usage.usage_type}, "message": "Internal consumption recorded."}, status=201)
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_employee_meal(request, order_id):
    if not can_pos_entity_action(request.user, "employee-meal-records", "add"):
        return JsonResponse({"error": "You do not have permission to redeem employee meals."}, status=403)
    try:
        data = _payload(request)
        order = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id)
        employee = get_object_or_404(Employee, pk=data.get("employee_id"))
        program = get_object_or_404(EmployeeMealProgram, pk=data.get("program_id"))
        program_line = get_object_or_404(EmployeeMealProgramLine, pk=data.get("program_line_id"))
        record = redeem_terminal_employee_meal(
            order=order, program=program, program_line=program_line, employee=employee,
            actor=request.user, idempotency_key=data.get("idempotency_key") or f"terminal-meal-{order.pk}-{employee.pk}",
        )
        return JsonResponse({"record": {"id": record.pk, "reference": record.reference, "covered": str(record.company_covered_amount), "payable": str(record.employee_payable_amount)}, "message": "Employee meal recorded."}, status=201)
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_outlet_order_from_demand(request, demand_id):
    if not can_pos_entity_action(request.user, "pos-outlet-orders", "add"):
        return JsonResponse({"error": "You do not have permission to create outlet orders."}, status=403)
    try:
        data = _payload(request)
        demand = get_object_or_404(scope_pos_queryset(request.user, "pos-stock-demands", POSStockDemand.objects.all()), pk=demand_id)
        central = get_object_or_404(Warehouse, pk=data.get("central_warehouse_id"), company_id=demand.company_id, active=True)
        outlet_order = create_central_kitchen_outlet_order(demand=demand, central_warehouse=central, actor=request.user)
        if data.get("requires_approval") and not outlet_order.requires_approval:
            outlet_order.requires_approval = True
            outlet_order.save(update_fields=["requires_approval", "updated_at"])
        return JsonResponse({"outlet_order": {"id": outlet_order.pk, "reference": outlet_order.reference, "status": outlet_order.status}, "message": "Outlet order sent to central kitchen flow."}, status=201)
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_outlet_order_action(request, outlet_order_id):
    if not can_pos_entity_action(request.user, "pos-outlet-orders", "change"):
        return JsonResponse({"error": "You do not have permission to update outlet orders."}, status=403)
    try:
        data = _payload(request)
        outlet_order = get_object_or_404(scope_pos_queryset(request.user, "pos-outlet-orders", POSOutletOrder.objects.all()), pk=outlet_order_id)
        updated = update_central_kitchen_flow(
            outlet_order=outlet_order, action=data.get("action"), actor=request.user,
            received_lines=data.get("received_lines"), picked_lines=data.get("picked_lines"),
            lot_serials=data.get("lot_serials"), shortage_reason=data.get("shortage_reason", ""),
        )
        return JsonResponse({"outlet_order": {"id": updated.pk, "reference": updated.reference, "status": updated.status}, "message": "Central kitchen flow updated."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_hardware_event(request):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    try:
        data = _payload(request)
        session = get_object_or_404(scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN)).select_related("register__profile"), pk=data.get("session_id"))
        profile = session.register.profile
        if profile is None:
            raise ValidationError("Assign a POS profile to the session first.")
        device = None
        if data.get("device_id"):
            device = get_object_or_404(POSDevice, pk=data["device_id"], profile=profile, active=True)
            device.last_seen_at = timezone.now()
            device.save(update_fields=["last_seen_at", "updated_at"])
        if data.get("action") == "open_cash_drawer":
            POSCashDrawerLog.objects.create(profile=profile, cashier=request.user, printer_name=data.get("printer_name", ""), trigger_type="manual")
        from .realtime import publish_pos_event
        publish_pos_event(profile=profile, model_name="POSHardware", record_identifier=device.pk if device else session.pk, operation="update", payload={"action": data.get("action", "display"), "device_id": device.pk if device else None, "payload": data.get("payload") or {}})
        return JsonResponse({"message": "Hardware event recorded."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_hardware_command(request):
    """Return an ESC/POS payload for a local bridge or browser hardware adapter."""
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    try:
        data = _payload(request)
        action = data.get("action", "customer_display")
        if action == "open_cash_drawer":
            command = open_cash_drawer_command()
        elif action == "receipt":
            order = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=data.get("order_id"))
            command = receipt_command(
                company_name=order.session.register.company.name,
                order_number=order.number,
                lines=[{"name": line.product.name, "quantity": line.quantity, "amount": line.subtotal} for line in order.lines.select_related("product")],
                total=order.total,
            )
        else:
            command = customer_display_command(data.get("line_one", ""), data.get("line_two", ""))
        return JsonResponse({"action": action, "encoding": "base64", "payload": base64.b64encode(command).decode("ascii")})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_omnichannel_sync(request):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to sync omnichannel orders."}, status=403)
    try:
        data = _payload(request)
        command_id = str(data.get("command_id") or "").strip()
        if not command_id:
            raise ValidationError("command_id is required for idempotent omnichannel sync.")
        existing_command = POSFNBSyncCommand.objects.select_related("order").filter(command_id=command_id).first()
        if existing_command:
            return JsonResponse({"command": {"id": existing_command.pk, "command_id": existing_command.command_id, "status": existing_command.status, "result": existing_command.result_json}, "message": "Omnichannel command already processed."})
        order = None
        if data.get("order_id"):
            order = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=data.get("order_id"))
        else:
            session = get_object_or_404(
                scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN)).select_related("register__profile"),
                pk=data.get("session_id"),
            )
            raw_items = data.get("items") or []
            products = Product.objects.filter(
                company_id=session.register.company_id, active=True,
                pk__in=[int(item["product_id"]) for item in raw_items],
            ).in_bulk()
            items = [{"product": products[int(item["product_id"])], "quantity": item.get("quantity", 1), "unit_price": item.get("unit_price", products[int(item["product_id"])].sale_price), "notes": item.get("notes", "")} for item in raw_items if int(item["product_id"]) in products]
            if len(items) != len(raw_items):
                raise ValidationError("One or more omnichannel products are not available for this company.")
            order = create_terminal_order(
                session=session, profile=session.register.profile, items=items,
                order_type=POSOrder.OrderType.DELIVERY, customer=None,
                notes=f"{data.get('provider', 'External')} {data.get('external_order_id', '')}"[:2000],
                client_request_id=hashlib.sha256(command_id.encode()).hexdigest()[:64],
                actor=request.user,
            )
        command, created = POSFNBSyncCommand.objects.get_or_create(
            command_id=command_id, defaults={"order": order, "sync_mode": data.get("sync_mode", "push"), "payload_hash": hashlib.sha256(json.dumps(data.get("payload") or {}, sort_keys=True).encode()).hexdigest()},
        )
        if not created and command.order_id != order.pk:
            raise ValidationError("command_id is already assigned to another order.")
        command.status = "processed"
        command.processed_at = timezone.now()
        command.result_json = {"provider": data.get("provider", "external"), "external_order_id": data.get("external_order_id", ""), "order_id": order.pk}
        command.save(update_fields=["status", "processed_at", "result_json", "updated_at"])
        return JsonResponse({"command": {"id": command.pk, "command_id": command.command_id, "status": command.status, "result": command.result_json}, "message": "Omnichannel sync command recorded."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@csrf_exempt
@require_POST
def terminal_omnichannel_webhook(request, provider, profile_id):
    """Secure provider-neutral order intake; vendor credentials stay in environment variables."""
    provider = str(provider).lower().strip()
    secret = os.getenv(f"POS_{provider.upper()}_WEBHOOK_SECRET", "")
    signature = request.headers.get("X-POS-Signature", "")
    expected = hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest() if secret else ""
    if not secret or not hmac.compare_digest(signature.removeprefix("sha256="), expected):
        return JsonResponse({"error": "Invalid omnichannel webhook signature."}, status=403)
    try:
        payload = json.loads(request.body or "{}")
        external_order_id = str(payload.get("external_order_id") or payload.get("order_id") or payload.get("orderId") or payload.get("code") or "").strip()
        if not external_order_id:
            raise ValidationError("The provider payload must contain an external order id.")
        command_id = f"{provider}:{external_order_id}"[:64]
        existing = POSFNBSyncCommand.objects.select_related("order").filter(command_id=command_id).first()
        if existing:
            return JsonResponse({"command_id": command_id, "order_id": existing.order_id, "status": existing.status, "duplicate": True})
        profile = get_object_or_404(POSProfile, pk=profile_id, active=True)
        session = POSSession.objects.filter(register__profile=profile, status=POSSession.Status.OPEN, register__active=True).select_related("register__profile").order_by("opened_at").first()
        if not session:
            raise ValidationError("No open POS session is available for this provider profile.")
        nested_order = payload.get("order") if isinstance(payload.get("order"), dict) else {}
        raw_items = payload.get("items") or nested_order.get("items") or []
        mapping_rows = POSOmnichannelProductMapping.objects.filter(
            profile=profile, provider=provider, active=True,
            external_product_id__in=[str(item.get("external_product_id") or item.get("product_id") or item.get("item_id") or item.get("id")) for item in raw_items],
        ).select_related("product")
        mappings = {row.external_product_id: row.product for row in mapping_rows}
        items = []
        for raw in raw_items:
            external_product_id = str(raw.get("external_product_id") or raw.get("product_id") or raw.get("item_id") or raw.get("id") or "")
            product = mappings.get(external_product_id)
            if not product:
                raise ValidationError(f"No POS product mapping exists for external product {external_product_id}.")
            items.append({"product": product, "quantity": raw.get("quantity", 1), "unit_price": product.sale_price, "notes": raw.get("notes", "")})
        if not items:
            raise ValidationError("The provider payload must contain at least one item.")
        order = create_terminal_order(
            session=session, profile=profile, items=items, order_type=POSOrder.OrderType.DELIVERY,
            notes=f"{provider} external order {external_order_id}"[:2000],
            client_request_id=hashlib.sha256(command_id.encode()).hexdigest()[:64], actor=None,
        )
        command = POSFNBSyncCommand.objects.create(
            command_id=command_id, order=order, sync_mode="push",
            payload_hash=hashlib.sha256(request.body).hexdigest(), status="processed",
            result_json={"provider": provider, "external_order_id": external_order_id, "order_id": order.pk},
            processed_at=timezone.now(),
        )
        return JsonResponse({"command_id": command.command_id, "order_id": order.pk, "status": command.status}, status=201)
    except (ValidationError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_GET
def terminal_customers(request):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    query = (request.GET.get("q") or "").strip()
    if len(query) < 2:
        return JsonResponse({"customers": []})
    sessions = scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN))
    session = sessions.filter(pk=request.GET.get("session_id")).select_related("register").first()
    if not session:
        return JsonResponse({"customers": []})
    customers = Contact.objects.filter(
        company_id=session.register.company_id,
        active=True,
        contact_type__in=[Contact.ContactType.CUSTOMER, Contact.ContactType.BOTH],
    ).filter(Q(name__icontains=query) | Q(code__icontains=query) | Q(phone__icontains=query) | Q(email__icontains=query)).order_by("name")[:25]
    return JsonResponse({
        "customers": [
            {"id": customer.pk, "code": customer.code, "name": customer.name, "phone": customer.phone}
            for customer in customers
        ]
    })


@login_required
@require_GET
def terminal_product_options(request, product_id):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    sessions = scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN))
    session = sessions.filter(pk=request.GET.get("session_id")).select_related("register").first()
    if not session:
        return JsonResponse({"combo": None})
    product = get_object_or_404(Product, pk=product_id, company_id=session.register.company_id, active=True)
    combo = (
        POSCombo.objects.filter(product=product, active=True)
        .prefetch_related("categories__lines__product")
        .first()
    )
    if not combo:
        return JsonResponse({"combo": None})
    return JsonResponse({
        "combo": {
            "id": combo.pk,
            "name": combo.name,
            "price": str(combo.price),
            "categories": [
                {
                    "id": category.pk,
                    "name": category.name,
                    "minimum_pick": category.minimum_pick,
                    "maximum_pick": category.maximum_pick,
                    "lines": [
                        {
                            "id": line.pk,
                            "name": line.product.name,
                            "additional_price": str(line.additional_price),
                            "default": line.default,
                        }
                        for line in category.lines.all()
                    ],
                }
                for category in combo.categories.all()
            ],
        }
    })


@login_required
@require_GET
def terminal_state(request):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    sessions = scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN))
    session = get_object_or_404(sessions.select_related("register__profile"), pk=request.GET.get("session_id"))
    tables = list(
        RestaurantTable.objects.filter(register=session.register)
        .select_related("pos_area")
        .order_by("area", "name")
    )
    table_ids = [table.pk for table in tables]
    active_reservations = set(
        POSReservation.objects.filter(
            primary_table_id__in=table_ids,
            state__in=[POSReservation.State.CONFIRMED, POSReservation.State.SEATED],
        ).values_list("primary_table_id", flat=True)
    )
    open_orders = set(
        POSOrder.objects.filter(
            restaurant_table_id__in=table_ids, status=POSOrder.Status.OPEN
        ).values_list("restaurant_table_id", flat=True)
    )
    for table in tables:
        if table.status == RestaurantTable.Status.CLEANING:
            table.terminal_status = table.status
        elif table.pk in open_orders:
            table.terminal_status = RestaurantTable.Status.OCCUPIED
        elif table.pk in active_reservations:
            table.terminal_status = RestaurantTable.Status.RESERVED
        else:
            table.terminal_status = table.status
    company_id = session.register.company_id
    profile = session.register.profile
    consumption_reasons = POSInternalConsumptionReason.objects.filter(company_id=company_id, active=True).order_by("consumption_type", "name")
    employees = Employee.objects.filter(company_id=company_id, status=Employee.Status.ACTIVE).order_by("name")[:200]
    meal_programs = list(
        EmployeeMealProgram.objects.filter(company_id=company_id, active=True)
        .prefetch_related("lines").order_by("name")
    )
    stock_demands = POSStockDemand.objects.filter(profile=profile, status__in=[POSStockDemand.Status.DRAFT, POSStockDemand.Status.CONFIRMED, POSStockDemand.Status.TRANSFERRED]).order_by("-updated_at")[:20] if profile else []
    outlet_orders = POSOutletOrder.objects.filter(profile=profile).exclude(status__in=[POSOutletOrder.Status.RECEIVED, POSOutletOrder.Status.CANCELLED]).prefetch_related("lines__product").order_by("-updated_at")[:20] if profile else []
    central_warehouses = Warehouse.objects.filter(company_id=company_id, active=True).exclude(pk=profile.warehouse_id if profile else None).order_by("name")
    orders = list(
        scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.filter(session=session))
        .filter(status__in=[POSOrder.Status.OPEN, POSOrder.Status.PAID])
        .select_related("restaurant_table")
        .order_by("-updated_at")[:50]
    )
    tickets = list(
        KitchenTicket.objects.filter(order__session=session)
        .select_related("order")
        .exclude(status=KitchenTicket.Status.CANCELLED)
        .order_by("-updated_at")[:50]
    )
    areas = list(POSArea.objects.filter(company_id=session.register.company_id, active=True).order_by("name"))
    area_payload = [{"key": f"area:{area.pk}", "name": area.name} for area in areas]
    known = {area["key"] for area in area_payload}
    for table in tables:
        key = _area_key(table)
        if key not in known:
            area_payload.append({"key": key, "name": table.pos_area.name if table.pos_area_id else (table.area or "Main")})
            known.add(key)
    return JsonResponse({
        "server_time": timezone.now().isoformat(),
        "areas": area_payload,
        "tables": [_serialize_table(table) for table in tables],
        "orders": [_serialize_order(order) for order in orders],
        "kitchen_tickets": [_serialize_ticket(ticket) for ticket in tickets],
        "operations": {
            "consumption_reasons": [{"id": reason.pk, "name": reason.name, "type": reason.consumption_type, "require_approval": reason.require_approval} for reason in consumption_reasons],
            "employees": [{"id": employee.pk, "name": employee.name, "employee_id": employee.employee_id} for employee in employees],
            "meal_programs": [{"id": program.pk, "name": program.name, "lines": [{"id": line.pk, "name": line.name, "code": line.code} for line in program.lines.all()]} for program in meal_programs],
            "stock_demands": [{"id": demand.pk, "reference": demand.reference, "status": demand.status} for demand in stock_demands],
            "central_warehouses": [{"id": warehouse.pk, "name": warehouse.name} for warehouse in central_warehouses],
            "outlet_orders": [{"id": outlet.pk, "reference": outlet.reference, "status": outlet.status, "requires_approval": outlet.requires_approval, "lines": [{"id": line.pk, "product": line.product.name, "requested": str(line.requested_quantity), "prepared": str(line.prepared_quantity), "received": str(line.received_quantity)} for line in outlet.lines.all()]} for outlet in outlet_orders],
        },
    })


@login_required
@require_GET
def terminal_realtime_changes(request):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    sessions = scope_pos_queryset(request.user, "pos-sessions", POSSession.objects.filter(status=POSSession.Status.OPEN)).select_related("register__profile")
    session = get_object_or_404(sessions, pk=request.GET.get("session_id"))
    after = int(request.GET.get("after", 0) or 0)
    changes = POSRealtimeChange.objects.filter(
        profile_id=session.register.profile_id, sequence__gt=after,
    ).order_by("sequence")[:200]
    change_rows = list(changes)
    return JsonResponse({
        "changes": [{"sequence": row.sequence, "model_name": row.model_name, "record_identifier": row.record_identifier, "operation": row.operation, "payload": row.payload} for row in change_rows],
        "next": change_rows[-1].sequence if change_rows else after,
    })


@login_required
@require_GET
def terminal_order_detail(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    order = get_object_or_404(
        scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all())
        .select_related("restaurant_table"),
        pk=order_id,
    )
    return JsonResponse({"order": _serialize_order(order, include_lines=True)})


@login_required
@require_POST
def terminal_order_cancel(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to cancel POS orders."}, status=403)
    try:
        order = get_object_or_404(
            scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id
        )
        cancelled = cancel_terminal_order(order=order, actor=request.user)
        return JsonResponse({"order": _serialize_order(cancelled), "message": "Order cancelled."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_order_refund(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to refund POS orders."}, status=403)
    try:
        order = get_object_or_404(
            scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id
        )
        refunded = refund_terminal_order(order=order, actor=request.user)
        return JsonResponse({"order": _serialize_order(refunded), "message": "Order refunded and accounting reversed."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_order_return(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "change"):
        return JsonResponse({"error": "You do not have permission to process POS returns."}, status=403)
    try:
        data = _payload(request)
        order = get_object_or_404(scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id)
        replacement_items = []
        raw_replacements = data.get("replacement_items") or []
        if raw_replacements:
            products = Product.objects.filter(
                company_id=order.session.register.company_id, active=True,
                pk__in=[int(item["product_id"]) for item in raw_replacements],
            ).in_bulk()
            replacement_items = [
                {"product": products[int(item["product_id"])], "quantity": item.get("quantity", 1), "unit_price": item.get("unit_price", products[int(item["product_id"])].sale_price), "notes": item.get("notes", "")}
                for item in raw_replacements if int(item["product_id"]) in products
            ]
            if len(replacement_items) != len(raw_replacements):
                raise ValidationError("One or more replacement products are not available.")
        updated, return_reference, refund_total, replacement_order = process_terminal_return(
            order=order, action=data.get("action", "authorize"),
            return_type=data.get("return_type", "return"), actor=request.user,
            line_quantities=data.get("line_quantities"), return_reference=data.get("return_reference", ""),
            replacement_items=replacement_items,
        )
        return JsonResponse({"order": _serialize_order(updated), "replacement_order": _serialize_order(replacement_order) if replacement_order else None, "return_reference": return_reference, "refund_total": str(refund_total), "message": "Return step completed."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_order_stock_demand(request, order_id):
    if not can_pos_entity_action(request.user, "pos-stock-demands", "add"):
        return JsonResponse({"error": "You do not have permission to create stock demand."}, status=403)
    try:
        order = get_object_or_404(
            scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all()), pk=order_id
        )
        demand = create_terminal_stock_demand(order=order, actor=request.user)
        return JsonResponse({"stock_demand": {"id": demand.pk, "reference": demand.reference, "status": demand.status}, "message": "Stock demand prepared."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_GET
def terminal_order_receipt(request, order_id):
    if not can_pos_entity_action(request.user, "pos-orders", "view"):
        return JsonResponse({"error": "You do not have POS terminal access."}, status=403)
    order = get_object_or_404(
        scope_pos_queryset(request.user, "pos-orders", POSOrder.objects.all())
        .select_related("session__register", "customer", "restaurant_table"),
        pk=order_id,
    )
    from .retail_models import POSReceiptPrintLog

    POSReceiptPrintLog.objects.create(
        order=order,
        session=order.session,
        profile=order.profile or order.session.register.profile,
        printed_by=request.user,
    )
    return render(request, "pos/receipt.html", {"order": order, "lines": order.lines.select_related("product").all()})


@login_required
@require_POST
def terminal_table_layout(request, table_id):
    if not can_pos_entity_action(request.user, "restaurant-tables", "change"):
        return JsonResponse({"error": "You do not have permission to manage table layout."}, status=403)
    try:
        data = _payload(request)
        tables = scope_pos_queryset(request.user, "restaurant-tables", RestaurantTable.objects.all())
        table = get_object_or_404(tables, pk=table_id)
        updated = update_terminal_table_layout(
            table=table,
            x_position=data.get("x_position"),
            y_position=data.get("y_position"),
            width=data.get("width"),
            height=data.get("height"),
            shape=data.get("shape"),
        )
        return JsonResponse({"table": _serialize_table(updated), "message": "Table layout saved."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)


@login_required
@require_POST
def terminal_kitchen_action(request, ticket_id):
    if not can_pos_entity_action(request.user, "kitchen-tickets", "change"):
        return JsonResponse({"error": "You do not have permission to update kitchen tickets."}, status=403)
    try:
        data = _payload(request)
        tickets = (
            KitchenTicket.objects.all()
            if request.user.is_superuser
            else scope_pos_queryset(request.user, "kitchen-tickets", KitchenTicket.objects.all())
        )
        ticket = get_object_or_404(tickets, pk=ticket_id)
        updated = update_terminal_kitchen_ticket(ticket=ticket, action=data.get("action"), actor=request.user, line_ids=data.get("line_ids"))
        return JsonResponse({"ticket": _serialize_ticket(updated), "message": "Kitchen ticket updated."})
    except (ValidationError, ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": _error_messages(exc)}, status=400)
