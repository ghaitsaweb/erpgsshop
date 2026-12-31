import calendar
from uuid import uuid4
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Q, Sum
from django.urls import reverse
from django.utils import timezone

from core.models import Invoice, SaleOrder, SaleOrderLine
from core.sales import recalculate_sale_order_totals
from modules.apphub.workflow_hooks import register_before_workflow_hook
from modules.apphub.access import is_app_enabled

from .models import (
    SalesBlanketOrder,
    SalesBlanketOrderLine,
    SalesCommissionEntry,
    SalesCommissionPlan,
    SalesCommissionPlanLine,
    SalesCommissionTier,
    SalesCreditLimit,
    SalesCustomerTarget,
    SalesLoyaltyAccount,
    SalesLoyaltyProgram,
    SalesLoyaltyRule,
    SalesLoyaltyReward,
    SalesLoyaltyTransaction,
    SalesOrderSalesperson,
    SalesPricelist,
    SalesPricelistItem,
    SalesPromotion,
    SalesPromotionCriterion,
    SalesPromotionReward,
    SalesPromotionRule,
    SalesPromotionVoucher,
    SalesPromotionVoucherBatch,
    SalesPromotionVoucherUsage,
    SalesBlanketRelease,
    SalesServicePhase,
)


def _locked_order(order):
    return SaleOrder.objects.select_for_update().get(pk=order.pk)


def can_manage_sales_team(user, team):
    """Apply the HMX team boundary to assignment and team-maintenance actions."""
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if team is None:
        return False
    group_names = set(user.groups.values_list("name", flat=True))
    return bool(
        team.leader_id == user.pk
        or team.members.filter(salesperson_id=user.pk, active=True).exists()
        or (team.access_group and team.access_group in group_names)
        or "Sales Manager" in group_names
        or "Sales Administrator" in group_names
    )


@transaction.atomic
def apply_sales_pricelist(order, pricelist, actor=None):
    locked = _locked_order(order)
    if locked.status != SaleOrder.Status.DRAFT:
        raise ValidationError("A Pricelist can only be applied to a Draft quotation.")
    if pricelist.company_id != locked.company_id or not pricelist.active or pricelist.status != SalesPricelist.Status.APPROVED:
        raise ValidationError("Select an active Pricelist from the Sales Order company.")
    if pricelist.customers.exists() and not pricelist.customers.filter(pk=locked.customer_id).exists():
        raise ValidationError("This Pricelist is not assigned to the Sales Order customer.")
    if (
        pricelist.customer_segments.exists()
        and not pricelist.customer_segments.filter(customers=locked.customer_id).exists()
    ):
        raise ValidationError("This Pricelist is not assigned to the Sales Order customer segment.")
    if (
        pricelist.loyalty_tiers.exists()
        and not SalesLoyaltyAccount.objects.filter(
            customer_id=locked.customer_id,
            tier__in=pricelist.loyalty_tiers.all(),
            active=True,
        ).exists()
    ):
        raise ValidationError("This Pricelist is not assigned to the Sales Order customer loyalty tier.")
    today = timezone.localdate()
    if pricelist.start_date and pricelist.start_date > today:
        raise ValidationError("This Pricelist is not valid yet.")
    if pricelist.end_date and pricelist.end_date < today:
        raise ValidationError("This Pricelist has expired.")
    lines = list(locked.lines.select_related("product").filter(display_type="").order_by("pk")[:501])
    if len(lines) > 500:
        raise ValidationError("A Sales Order supports at most 500 lines.")
    product_ids = {line.product_id for line in lines if line.product_id}
    configured_product_ids = set(pricelist.products.values_list("pk", flat=True))
    configured_product_ids.update(pricelist.product_categories.values_list("products__pk", flat=True))
    if configured_product_ids and not product_ids.intersection(configured_product_ids):
        raise ValidationError("This Pricelist does not apply to the Sales Order products.")
    items = list(
        SalesPricelistItem.objects.filter(
            pricelist_id=pricelist.pk,
            product_id__in=product_ids,
            active=True,
            min_quantity__lte=Decimal("1000000000000000"),
        ).order_by("product_id", "-min_quantity", "pk")
    )
    item_by_product = {}
    for item in items:
        if item.product_id not in item_by_product:
            item_by_product[item.product_id] = item
    changed = []
    for line in lines:
        if configured_product_ids and line.product_id not in configured_product_ids:
            continue
        item = item_by_product.get(line.product_id)
        if item is None or item.min_quantity > line.quantity:
            if not configured_product_ids and pricelist.product_selection != SalesPricelist.ProductSelection.ALL:
                continue
            if pricelist.based_on == SalesPricelist.BasedOn.SALES:
                base_price = line.product.sale_price
            elif pricelist.based_on == SalesPricelist.BasedOn.COST:
                base_price = line.product.purchase_price
            else:
                base_price = pricelist.fixed_price or pricelist.price
            if base_price is None:
                continue
            line.unit_price = base_price
            line.updated_at = timezone.now()
            changed.append(line)
            continue
        line.unit_price = item.unit_price
        line.discount_percent = item.discount_percent
        line.updated_at = timezone.now()
        changed.append(line)
    if changed:
        SaleOrderLine.objects.bulk_update(
            changed,
            ["unit_price", "discount_percent", "updated_at"],
            batch_size=500,
        )
    locked.price_list = pricelist.name
    locked.save(update_fields=["price_list", "updated_at"])
    recalculate_sale_order_totals(locked)
    return locked


@transaction.atomic
def apply_sales_promotion(order, promotion, actor=None, voucher_code=""):
    locked = _locked_order(order)
    promotion = SalesPromotion.objects.select_for_update().get(pk=promotion.pk)
    if locked.status != SaleOrder.Status.DRAFT:
        raise ValidationError("A Promotion can only be applied to a Draft quotation.")
    if f"Promotion: {promotion.code}" in (locked.notes or ""):
        raise ValidationError("This Promotion has already been applied to the Sales Order.")
    line_quantity = locked.lines.filter(display_type="").aggregate(value=Sum("quantity")).get("value") or Decimal("0")
    product_ids = tuple(locked.lines.filter(display_type="").exclude(product_id=None).values_list("product_id", flat=True))
    if promotion.company_id != locked.company_id or not promotion.is_available(
        locked.subtotal_amount,
        customer=locked.customer,
        quantity=line_quantity,
        product_ids=product_ids,
    ):
        raise ValidationError("This Promotion is not available for the Sales Order.")
    def rule_matches(rule):
        if rule.rule_type == "minimum_amount":
            return locked.subtotal_amount >= rule.minimum_amount
        if rule.rule_type == "minimum_quantity":
            return line_quantity >= rule.minimum_quantity
        if rule.rule_type == "product":
            return bool(rule.product_id and rule.product_id in product_ids)
        if rule.rule_type == "customer_segment":
            return bool(rule.customer_segment_id and rule.customer_segment.customers.filter(pk=locked.customer_id).exists())
        if rule.rule_type == "loyalty_tier":
            return bool(rule.loyalty_tier_id and SalesLoyaltyAccount.objects.filter(customer_id=locked.customer_id, tier_id=rule.loyalty_tier_id, active=True).exists())
        return True

    rules = list(promotion.rules.filter(active=True).select_related("product", "customer_segment", "loyalty_tier"))
    if rules:
        matched = [rule_matches(rule) for rule in rules]
        if any(rule.operator == SalesPromotionRule.Operator.ANY for rule in rules):
            rules_ok = any(matched)
        else:
            rules_ok = all(matched)
        if not rules_ok:
            raise ValidationError("The Sales Order does not meet the Promotion rule set.")
    criteria = list(
        promotion.criteria.filter(active=True).select_related(
            "product", "product_category", "customer", "customer_segment", "loyalty_tier"
        )
    )
    if criteria:
        def criterion_matches(criterion):
            if criterion.criterion_type == SalesPromotionCriterion.CriterionType.AMOUNT:
                if criterion.operator == "lte":
                    return locked.subtotal_amount <= criterion.amount
                return locked.subtotal_amount >= criterion.amount
            if criterion.criterion_type == SalesPromotionCriterion.CriterionType.QUANTITY:
                if criterion.operator == "lte":
                    return line_quantity <= criterion.quantity
                return line_quantity >= criterion.quantity
            if criterion.criterion_type == SalesPromotionCriterion.CriterionType.PRODUCT:
                return bool(criterion.product_id and criterion.product_id in product_ids)
            if criterion.criterion_type == SalesPromotionCriterion.CriterionType.CATEGORY:
                return bool(criterion.product_category_id and criterion.product_category.products.filter(pk__in=product_ids).exists())
            if criterion.criterion_type == SalesPromotionCriterion.CriterionType.CUSTOMER:
                return bool(criterion.customer_id == locked.customer_id)
            if criterion.criterion_type == SalesPromotionCriterion.CriterionType.SEGMENT:
                return bool(criterion.customer_segment_id and criterion.customer_segment.customers.filter(pk=locked.customer_id).exists())
            if criterion.criterion_type == SalesPromotionCriterion.CriterionType.TIER:
                return bool(criterion.loyalty_tier_id and SalesLoyaltyAccount.objects.filter(customer_id=locked.customer_id, tier_id=criterion.loyalty_tier_id, active=True).exists())
            return True

        if not all(criterion_matches(criterion) for criterion in criteria):
            raise ValidationError("The Sales Order does not meet the Promotion criteria.")
    voucher = None
    voucher_code = (voucher_code or promotion.voucher_code or "").strip()
    if promotion.voucher_required or voucher_code:
        if not voucher_code:
            raise ValidationError("A Promotion voucher code is required.")
        voucher = SalesPromotionVoucher.objects.select_for_update().filter(
            promotion_id=promotion.pk,
            code=voucher_code,
        ).first()
        if voucher is None or not voucher.is_available(locked.customer):
            raise ValidationError("This Promotion voucher is not available for the Sales Order customer.")
    reward = promotion.rewards.filter(active=True).order_by("sequence", "pk").first()
    reward_type = reward.reward_type if reward else promotion.reward_type
    if reward_type != SalesPromotionReward.RewardType.DISCOUNT:
        free_product = reward.free_product if reward else promotion.free_product
        free_quantity = reward.free_quantity if reward else Decimal("1")
        if reward_type == SalesPromotionReward.RewardType.FREE_PRODUCT:
            if free_product is None:
                raise ValidationError("This Promotion needs a reward product before it can be applied.")
            SaleOrderLine.objects.create(
                order=locked,
                product=free_product,
                description=f"Free product reward · {promotion.name}",
                quantity=free_quantity,
                uom=free_product.unit,
                unit_price=0,
                discount_percent=0,
                tax_percent=0,
            )
        locked.notes = (locked.notes + f"\nPromotion: {promotion.code}").strip()
        locked.save(update_fields=["notes", "updated_at"])
        promotion.used_count += 1
        promotion.save(update_fields=["used_count", "updated_at"])
        if voucher:
            voucher.used_count += 1
            if voucher.used_count >= voucher.usage_limit:
                voucher.state = SalesPromotionVoucher.State.USED
            voucher.save(update_fields=["used_count", "state", "updated_at"])
            SalesPromotionVoucherUsage.objects.create(voucher=voucher, order=locked, customer=locked.customer, notes=f"Promotion {promotion.code}")
        return locked
    discount_type = reward.discount_type if reward else promotion.discount_type
    discount_value = reward.value if reward else promotion.value
    if discount_type == SalesPromotion.DiscountType.PERCENT:
        discount_percent = min(discount_value, Decimal("100"))
    else:
        discount_percent = (
            min(discount_value / locked.subtotal_amount * Decimal("100"), Decimal("100"))
            if locked.subtotal_amount
            else Decimal("0")
        )
    max_discount = reward.max_discount_amount if reward else None
    apply_on = reward.apply_on if reward else SalesPromotionReward.ApplyOn.WHOLE_ORDER
    if max_discount is not None and locked.subtotal_amount:
        discount_percent = min(discount_percent, max_discount / locked.subtotal_amount * Decimal("100"))
    if apply_on == SalesPromotionReward.ApplyOn.WHOLE_ORDER:
        locked.global_discount_percent = min(discount_percent, Decimal("100"))
    else:
        lines = list(locked.lines.filter(display_type="").select_related("product").order_by("pk"))
        if apply_on == SalesPromotionReward.ApplyOn.SPECIFIC and reward:
            scoped_ids = set(reward.products.values_list("pk", flat=True))
            lines = [line for line in lines if line.product_id in scoped_ids]
        elif apply_on == SalesPromotionReward.ApplyOn.CHEAPEST and lines:
            lines = [min(lines, key=lambda line: line.quantity * line.unit_price)]
        for line in lines:
            line.discount_percent = min(Decimal("100"), line.discount_percent + discount_percent)
        SaleOrderLine.objects.bulk_update(lines, ["discount_percent", "updated_at"], batch_size=500)
    locked.notes = (locked.notes + f"\nPromotion: {promotion.code}").strip()
    locked.save(update_fields=["global_discount_percent", "notes", "updated_at"])
    SalesPromotion.objects.filter(pk=promotion.pk).update(
        used_count=F("used_count") + 1,
        updated_at=timezone.now(),
    )
    if voucher:
        voucher.used_count += 1
        if voucher.used_count >= voucher.usage_limit:
            voucher.state = SalesPromotionVoucher.State.USED
        voucher.save(update_fields=["used_count", "state", "updated_at"])
        SalesPromotionVoucherUsage.objects.create(voucher=voucher, order=locked, customer=locked.customer, notes=f"Promotion {promotion.code}")
    recalculate_sale_order_totals(locked)
    return locked


@transaction.atomic
def generate_promotion_voucher_batch(batch, actor=None):
    """Generate a bounded HMX-style voucher batch with deterministic unique codes."""
    locked = SalesPromotionVoucherBatch.objects.select_for_update().select_related("promotion").get(pk=batch.pk)
    if not locked.active or locked.state not in {SalesPromotionVoucherBatch.State.DRAFT, SalesPromotionVoucherBatch.State.ACTIVE}:
        raise ValidationError("Only an active Draft or Active voucher batch can generate codes.")
    remaining = max(locked.quantity - locked.generated_count, 0)
    if not remaining:
        locked.state = SalesPromotionVoucherBatch.State.CLOSED
        locked.save(update_fields=["state", "updated_at"])
        return []
    count = min(remaining, 500)
    vouchers = [
        SalesPromotionVoucher(
            promotion=locked.promotion,
            batch=locked,
            code=f"{locked.code_prefix}-{locked.pk:05d}-{locked.generated_count + index + 1:06d}",
            state=SalesPromotionVoucher.State.ACTIVE,
            valid_from=locked.valid_from,
            valid_to=locked.valid_to,
            usage_limit=locked.usage_limit,
            active=True,
        )
        for index in range(count)
    ]
    SalesPromotionVoucher.objects.bulk_create(vouchers, batch_size=500)
    locked.generated_count += count
    locked.state = SalesPromotionVoucherBatch.State.CLOSED if locked.generated_count >= locked.quantity else SalesPromotionVoucherBatch.State.ACTIVE
    locked.save(update_fields=["generated_count", "state", "updated_at"])
    return vouchers


def _credit_limit_check(order):
    credit = SalesCreditLimit.objects.filter(
        company_id=order.company_id,
        customer_id=order.customer_id,
    ).first()
    if credit is None:
        return
    if credit.credit_hold:
        raise ValidationError(f"Customer {order.customer} is on Sales credit hold.")
    outstanding = (
        Invoice.objects.filter(
            company_id=order.company_id,
            partner_id=order.customer_id,
            invoice_type=Invoice.InvoiceType.CUSTOMER,
            status=Invoice.Status.POSTED,
        )
        .aggregate(value=Sum(F("total") - F("paid_amount")))
        .get("value")
        or Decimal("0")
    )
    if outstanding + order.total > credit.credit_limit:
        raise ValidationError(
            f"Customer credit limit exceeded. Outstanding {outstanding}, order {order.total}, limit {credit.credit_limit}."
        )


def _loyalty_expiry(program, today):
    if program.expiry_type == "end_of_year":
        return date(today.year + max(program.expiry_year_count, 0), 12, 31)
    if program.expiry_type == "specific_date":
        return program.expiry_fixed_date
    days = program.expiry_days or program.expiry_duration_value
    if program.expiry_type == "fixed_days" and days:
        if program.expiry_duration_value and program.expiry_duration_unit == "months":
            month = today.month - 1 + program.expiry_duration_value
            year = today.year + month // 12
            month = month % 12 + 1
            return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
        if program.expiry_duration_value and program.expiry_duration_unit == "quarters":
            month = today.month - 1 + (program.expiry_duration_value * 3)
            year = today.year + month // 12
            month = month % 12 + 1
            return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
        if program.expiry_duration_value and program.expiry_duration_unit == "years":
            year = today.year + program.expiry_duration_value
            return date(year, today.month, min(today.day, calendar.monthrange(year, today.month)[1]))
        if program.expiry_duration_value and program.expiry_duration_unit == "weeks":
            return today + timedelta(weeks=program.expiry_duration_value)
        return today + timedelta(days=days)
    return None


def _award_loyalty(order):
    today = timezone.localdate()
    programs = SalesLoyaltyProgram.objects.filter(company_id=order.company_id, active=True).prefetch_related("rules", "tiers")
    lines = list(order.lines.filter(display_type="").only("product_id", "quantity"))
    for program in programs:
        account, _created = SalesLoyaltyAccount.objects.select_for_update().get_or_create(
            program=program,
            customer_id=order.customer_id,
            defaults={"active": True},
        )
        if not account.active or SalesLoyaltyTransaction.objects.filter(
            account=account, order_id=order.pk, transaction_type=SalesLoyaltyTransaction.TransactionType.EARN
        ).exists():
            continue
        rules = list(program.rules.filter(active=True, is_current=True).order_by("sequence", "pk"))
        applicable = []
        for rule in rules:
            if order.total < rule.min_order_amount:
                continue
            if rule.trigger == SalesLoyaltyRule.Trigger.PRODUCT_CATEGORY:
                category_products = set(rule.category.products.values_list("pk", flat=True)) if rule.category_id else set()
                if not any(line.product_id in category_products for line in lines):
                    continue
            if rule.trigger == SalesLoyaltyRule.Trigger.SPECIFIC_PRODUCT and not any(line.product_id == rule.product_id for line in lines):
                continue
            applicable.append(rule)
        rule = applicable[0] if applicable else None
        points_rate = rule.points_per_amount if rule and rule.points_per_amount > 0 else program.points_per_currency
        points = (order.total * points_rate).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
        if rule and rule.spend_amount > 0 and rule.spend_points > 0:
            points += ((order.total / rule.spend_amount).to_integral_value(rounding=ROUND_FLOOR) * rule.spend_points).quantize(Decimal("0.01"))
        if rule:
            points += rule.points_bonus
        current_tier = account.tier or program.tiers.filter(
            active=True, minimum_lifetime_points__lte=account.lifetime_points
        ).order_by("-minimum_lifetime_points", "pk").first()
        if current_tier:
            points = (points * current_tier.points_multiplier).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
        if points <= 0:
            continue
        expiry = _loyalty_expiry(program, today)
        account.points_balance += points
        account.lifetime_points += points
        account.points_expiry_date = expiry
        account.tier = program.tiers.filter(
            active=True,
            minimum_lifetime_points__lte=account.lifetime_points,
        ).order_by("-minimum_lifetime_points", "pk").first()
        account.save(update_fields=["points_balance", "lifetime_points", "points_expiry_date", "tier", "updated_at"])
        SalesLoyaltyTransaction.objects.create(
            account=account,
            order=order,
            transaction_type=SalesLoyaltyTransaction.TransactionType.EARN,
            points=points,
            points_remaining=points,
            expires_at=account.points_expiry_date,
            description=f"Earned from Sales Order {order.number}",
        )


@transaction.atomic
def redeem_loyalty_reward(account, reward, actor=None, order=None):
    locked = SalesLoyaltyAccount.objects.select_for_update().select_related("program").get(pk=account.pk)
    reward = SalesLoyaltyReward.objects.select_related("program", "tier").get(pk=reward.pk)
    if not locked.active or not reward.active or locked.program_id != reward.program_id:
        raise ValidationError("This Loyalty Reward is not available for the selected account.")
    if reward.tier_id and locked.tier_id != reward.tier_id:
        raise ValidationError("This Loyalty Reward is restricted to another Loyalty tier.")
    reward_points = reward.points_required or reward.points_cost
    if order and SalesLoyaltyTransaction.objects.filter(
        account=locked, order_id=order.pk, transaction_type=SalesLoyaltyTransaction.TransactionType.REDEEM,
        description__contains=f"reward:{reward.pk}",
    ).exists():
        return locked, ""
    today = timezone.localdate()
    expired = list(locked.transactions.select_for_update().filter(
        transaction_type=SalesLoyaltyTransaction.TransactionType.EARN,
        points_remaining__gt=0, expires_at__lt=today,
    ))
    expired_points = sum((tx.points_remaining for tx in expired), Decimal("0"))
    for tx in expired:
        tx.points_remaining = Decimal("0")
        tx.save(update_fields=["points_remaining", "updated_at"])
    if expired_points:
        SalesLoyaltyTransaction.objects.create(
            account=locked, transaction_type=SalesLoyaltyTransaction.TransactionType.EXPIRE,
            points=-expired_points, points_remaining=Decimal("0"), expires_at=today,
            description="Expired Loyalty points",
        )
    locked.points_balance = max(Decimal("0"), locked.points_balance - expired_points)
    if locked.points_balance < reward_points:
        raise ValidationError("The Loyalty Account does not have enough points for this reward.")
    remaining = reward_points
    batches = locked.transactions.select_for_update().filter(
        transaction_type=SalesLoyaltyTransaction.TransactionType.EARN,
        expires_at__isnull=True,
    ) | locked.transactions.select_for_update().filter(
        transaction_type=SalesLoyaltyTransaction.TransactionType.EARN,
        expires_at__gte=today,
    )
    for batch in batches.order_by("created_at", "pk"):
        available = batch.points_remaining or max(batch.points, Decimal("0"))
        if available <= 0:
            continue
        consumed = min(available, remaining)
        batch.points_remaining = available - consumed
        batch.save(update_fields=["points_remaining", "updated_at"])
        remaining -= consumed
        if remaining <= 0:
            break
    locked.points_balance = max(Decimal("0"), locked.points_balance - reward_points)
    locked.save(update_fields=["points_balance", "points_expiry_date", "updated_at"])
    if order is not None:
        order_locked = SaleOrder.objects.select_for_update().get(pk=order.pk)
        if order_locked.status != SaleOrder.Status.DRAFT or order_locked.customer_id != locked.customer_id:
            raise ValidationError("A Loyalty Reward can only be applied to a Draft Sales Order for the same customer.")
        if reward.reward_type == SalesLoyaltyReward.RewardType.DISCOUNT:
            discount_amount = reward.discount_amount or reward.value
            if reward.max_discount_cap is not None:
                discount_amount = min(discount_amount, reward.max_discount_cap)
            discount_percent = (
                min(Decimal("100"), discount_amount / order_locked.subtotal_amount * Decimal("100"))
                if order_locked.subtotal_amount else Decimal("0")
            )
            order_locked.global_discount_percent = max(order_locked.global_discount_percent, discount_percent)
        elif reward.reward_type == SalesLoyaltyReward.RewardType.FREE_PRODUCT and reward.product_id:
            SaleOrderLine.objects.create(
                order=order_locked,
                product=reward.product,
                description=f"Loyalty reward · {reward.name}",
                quantity=1,
                uom=reward.product.unit,
                unit_price=0,
                discount_percent=0,
                tax_percent=0,
            )
        order_locked.notes = (order_locked.notes + f"\nLoyalty Reward: {reward.name}").strip()
        order_locked.save(update_fields=["global_discount_percent", "notes", "updated_at"])
        recalculate_sale_order_totals(order_locked)
    voucher = ""
    if reward.reward_type == SalesLoyaltyReward.RewardType.VOUCHER:
        voucher = f"{reward.voucher_prefix or 'LOY'}-{uuid4().hex[:12].upper()}"
    SalesLoyaltyTransaction.objects.create(
        account=locked,
        order=order,
        transaction_type=SalesLoyaltyTransaction.TransactionType.REDEEM,
        points=-reward_points,
        points_remaining=Decimal("0"),
        description=f"reward:{reward.pk} Redeemed reward {reward.name}{f' ({voucher})' if voucher else ''}",
    )
    return locked, voucher


@transaction.atomic
def expire_loyalty_points(today=None):
    """Batch-safe expiry job entrypoint for the HMX loyalty expiry scheduler."""
    today = today or timezone.localdate()
    expired_total = Decimal("0")
    accounts = SalesLoyaltyAccount.objects.select_for_update().filter(active=True, points_balance__gt=0, points_expiry_date__lt=today)
    for account in accounts:
        batches = list(account.transactions.select_for_update().filter(
            transaction_type=SalesLoyaltyTransaction.TransactionType.EARN,
            points_remaining__gt=0, expires_at__lt=today,
        ))
        amount = sum((batch.points_remaining for batch in batches), Decimal("0"))
        if not amount:
            continue
        for batch in batches:
            batch.points_remaining = Decimal("0")
            batch.save(update_fields=["points_remaining", "updated_at"])
        account.points_balance = max(Decimal("0"), account.points_balance - amount)
        account.points_expiry_date = None
        account.save(update_fields=["points_balance", "points_expiry_date", "updated_at"])
        SalesLoyaltyTransaction.objects.create(
            account=account, transaction_type=SalesLoyaltyTransaction.TransactionType.EXPIRE,
            points=-amount, points_remaining=Decimal("0"), expires_at=today,
            description="Batch expiry of Loyalty points",
        )
        expired_total += amount
    return expired_total


def _update_customer_targets(order):
    targets = SalesCustomerTarget.objects.filter(
        company_id=order.company_id,
        period_start__lte=order.order_date,
        period_end__gte=order.order_date,
        active=True,
        state__in=[SalesCustomerTarget.State.CONFIRMED, SalesCustomerTarget.State.RUNNING],
    ).filter(
        Q(customer_id=order.customer_id)
        | Q(applied_to="all")
        | Q(customers=order.customer_id)
        | Q(customer_segments__customers=order.customer_id)
    ).distinct()
    lines = list(order.lines.filter(display_type="").only("product_id", "quantity"))
    for target in targets:
        if target.product_scope != "all" and (target.products.exists() or target.product_categories.exists()):
            scoped_product_ids = set(target.products.values_list("pk", flat=True))
            scoped_product_ids.update(target.product_categories.values_list("products__pk", flat=True))
            lines_for_target = [line for line in lines if line.product_id in scoped_product_ids]
        else:
            lines_for_target = lines
        quantity = sum((line.quantity for line in lines_for_target), Decimal("0"))
        if target.achievement_measure == "quantity":
            SalesCustomerTarget.objects.filter(pk=target.pk).update(
                achieved_quantity=F("achieved_quantity") + quantity,
                updated_at=timezone.now(),
            )
        else:
            SalesCustomerTarget.objects.filter(pk=target.pk).update(
                achieved_amount=F("achieved_amount") + order.total,
                updated_at=timezone.now(),
            )


def _create_commissions(order, *, source_type="sale_order", source_id=None, basis_override=None):
    assignments = list(order.sales_assignments.select_related("salesperson", "team").order_by("pk"))
    if not assignments:
        return
    today = order.order_date or timezone.localdate()
    plans = SalesCommissionPlan.objects.filter(
        company_id=order.company_id,
        active=True,
        state__in=[SalesCommissionPlan.State.DRAFT, SalesCommissionPlan.State.ACTIVE],
    ).filter(Q(start_date__isnull=True) | Q(start_date__lte=today)).filter(
        Q(end_date__isnull=True) | Q(end_date__gte=today)
    ).prefetch_related("products", "product_categories", "lines", "tiers")
    lines = list(order.lines.filter(display_type="").select_related("product"))
    for plan in plans:
        scoped_lines = lines
        if plan.scope_type != SalesCommissionPlan.ScopeType.ALL:
            product_ids = set(plan.products.values_list("pk", flat=True))
            product_ids.update(plan.product_categories.values_list("products__pk", flat=True))
            scoped_lines = [line for line in lines if line.product_id in product_ids]
        if not scoped_lines:
            continue
        eligible = assignments
        if plan.salesperson_id:
            eligible = [assignment for assignment in eligible if assignment.salesperson_id == plan.salesperson_id]
        if plan.team_id:
            eligible = [assignment for assignment in eligible if assignment.team_id == plan.team_id]
        if not eligible:
            continue
        total_weight = sum((assignment.weightage for assignment in eligible), Decimal("0")) or Decimal("1")
        revenue = sum((line.quantity * line.unit_price for line in scoped_lines), Decimal("0"))
        units = sum((line.quantity for line in scoped_lines), Decimal("0"))
        if basis_override is not None and plan.based_on in {SalesCommissionPlan.BasedOn.REVENUE, SalesCommissionPlan.BasedOn.COLLECTION}:
            basis = Decimal(str(basis_override))
        elif plan.based_on == SalesCommissionPlan.BasedOn.UNITS:
            basis = units
        elif plan.based_on == SalesCommissionPlan.BasedOn.VOLUME:
            basis = units
        elif plan.based_on == SalesCommissionPlan.BasedOn.MARGIN:
            basis = sum((line.quantity * (line.unit_price - (line.product.purchase_price or Decimal("0"))) for line in scoped_lines), Decimal("0"))
        else:
            basis = revenue
        tier = plan.tiers.filter(active=True, threshold__lte=basis).order_by("-threshold", "-pk").first()
        for assignment in eligible:
            split_basis = (basis * assignment.weightage / total_weight).quantize(Decimal("0.01"))
            line = plan.lines.filter(active=True).filter(Q(salesperson_id=assignment.salesperson_id) | Q(team_id=assignment.team_id)).order_by("-salesperson_id", "-team_id", "pk").first()
            rate = line.rate_percent if line and line.rate_percent is not None else plan.rate_percent
            if tier and tier.reward_value:
                rate = tier.reward_value
            source_id = source_id or order.pk
            key = f"{source_type}:{source_id}:plan:{plan.pk}:salesperson:{assignment.salesperson_id}"
            entry, _created = SalesCommissionEntry.objects.get_or_create(
                order_id=order.pk,
                salesperson_id=assignment.salesperson_id,
                plan_id=plan.pk,
                defaults={
                    "source_type": source_type,
                    "source_id": source_id,
                    "idempotency_key": key,
                    "based_on": plan.based_on,
                    "reward_rate": rate,
                    "base_amount": split_basis,
                },
            )
            entry.source_type = source_type
            entry.source_id = source_id
            entry.idempotency_key = key
            entry.based_on = plan.based_on
            entry.reward_rate = rate
            entry.base_amount = split_basis
            entry.save(update_fields=["source_type", "source_id", "idempotency_key", "based_on", "reward_rate", "base_amount", "commission_amount", "updated_at"])
            if plan.reward_type == SalesCommissionPlan.RewardType.FIXED:
                amount = tier.reward_value if tier else plan.rate_percent
            elif plan.reward_type == SalesCommissionPlan.RewardType.PER_UNIT:
                amount = (units * rate).quantize(Decimal("0.01"))
            else:
                amount = (split_basis * rate / Decimal("100")).quantize(Decimal("0.01"))
            SalesCommissionEntry.objects.filter(pk=entry.pk).update(commission_amount=amount, updated_at=timezone.now())


def process_sales_invoice_posted(invoice, actor=None):
    """Create an idempotent invoice-posted commission from Sales invoice provenance."""
    try:
        order = invoice.sales_provenance.order_accounting.order
    except (AttributeError, Invoice.DoesNotExist):
        return None
    _create_commissions(order, source_type="invoice_posted", source_id=invoice.pk, basis_override=invoice.total)
    return order


def process_sales_payment_collection(order, amount, collection_id=None, actor=None):
    """Entry point for payment/reconciliation modules to award collection commissions."""
    amount = Decimal(str(amount or 0))
    if amount <= 0:
        return []
    before = set(order.commission_entries.filter(source_type="collection").values_list("pk", flat=True))
    _create_commissions(order, source_type="collection", source_id=collection_id or order.pk, basis_override=amount)
    return list(order.commission_entries.filter(source_type="collection").exclude(pk__in=before))


@transaction.atomic
def reverse_sales_commissions(order, actor=None, reason=""):
    """Compensate all non-reversed commission entries for a cancelled/reversed order."""
    entries = list(order.commission_entries.select_for_update().exclude(status=SalesCommissionEntry.Status.REVERSED))
    now = timezone.now()
    for entry in entries:
        entry.status = SalesCommissionEntry.Status.REVERSED
        entry.reversed_at = now
        entry.notes = (entry.notes + f"\nReversed: {reason or 'Sales Order reversal'}").strip()
        entry.save(update_fields=["status", "reversed_at", "notes", "updated_at"])
        compensation, _created = SalesCommissionEntry.objects.get_or_create(
            order_id=order.pk,
            salesperson_id=entry.salesperson_id,
            plan_id=entry.plan_id,
            source_type="reversal",
            source_id=order.pk,
            defaults={
                "idempotency_key": f"reversal:{order.pk}:plan:{entry.plan_id}:salesperson:{entry.salesperson_id}",
                "based_on": entry.based_on,
                "reward_rate": entry.reward_rate,
                "base_amount": Decimal("0"),
                "status": SalesCommissionEntry.Status.APPROVED,
                "notes": reason or "Sales Order reversal compensation",
            },
        )
        SalesCommissionEntry.objects.filter(pk=compensation.pk).update(
            commission_amount=-abs(entry.commission_amount), updated_at=now
        )
    return entries


@transaction.atomic
def settle_commission_period(plan, period_start, period_end, actor=None):
    """Approve one idempotent commission period, matching HMX period settlement."""
    entries = list(
        SalesCommissionEntry.objects.select_for_update().filter(
            plan_id=plan.pk,
            status=SalesCommissionEntry.Status.DRAFT,
            order__order_date__gte=period_start,
            order__order_date__lte=period_end,
        )
    )
    now = timezone.now()
    for entry in entries:
        entry.status = SalesCommissionEntry.Status.APPROVED
        entry.settled_at = now
        entry.save(update_fields=["status", "settled_at", "updated_at"])
    return entries


def sales_invoice_posted_observer(*, invoice, entry, actor=None):
    if is_app_enabled("gs-master-sale") and invoice.invoice_type == Invoice.InvoiceType.CUSTOMER:
        process_sales_invoice_posted(invoice, actor)


def sales_invoice_paid_observer(sender, instance, created=False, **kwargs):
    if not is_app_enabled("gs-master-sale") or instance.invoice_type != Invoice.InvoiceType.CUSTOMER:
        return
    if instance.status != Invoice.Status.PAID:
        return
    try:
        order = instance.sales_provenance.order_accounting.order
    except (AttributeError, Invoice.DoesNotExist):
        return
    process_sales_payment_collection(order, instance.paid_amount, collection_id=instance.pk)


def sales_confirm_hook(*, instance, action, actor):
    """HMX-style commercial controls executed before quotation confirmation."""
    if action != "confirm" or not is_app_enabled("gs-master-sale"):
        return
    order = instance
    _credit_limit_check(order)
    _award_loyalty(order)
    _update_customer_targets(order)
    _create_commissions(order)


def sales_cancel_hook(*, instance, action, actor):
    if action == "cancel" and is_app_enabled("gs-master-sale"):
        reverse_sales_commissions(instance, actor, "Sales Order cancelled")


def sales_blanket_workflow_hook(*, instance, action, actor):
    if not is_app_enabled("gs-master-sale"):
        return
    if action == "confirm" and not instance.lines.filter(quantity__gt=0).exists():
        raise ValidationError("A Blanket Order must contain at least one positive-quantity line before confirmation.")
    if action == "confirm":
        instance.confirmed_at = timezone.now()
        instance.confirmed_by = actor
        instance.save(update_fields=["code", "name", "confirmed_at", "confirmed_by", "updated_at"])
    elif action == "reject":
        instance.rejected_at = timezone.now()
        instance.rejected_by = actor
        instance.save(update_fields=["rejected_at", "rejected_by", "updated_at"])


@transaction.atomic
def release_blanket_order_action(blanket, actor, quantities=None):
    blanket = (
        SalesBlanketOrder.objects.select_for_update()
        .select_related("customer", "order_type")
        .get(pk=blanket.pk)
    )
    if blanket.status != SalesBlanketOrder.Status.RUNNING:
        raise ValidationError("Only a Running Blanket Order can release quantities.")
    lines = list(blanket.lines.select_for_update().select_related("product").order_by("pk")[:501])
    if len(lines) > 500:
        raise ValidationError("A Blanket Order supports at most 500 lines per release.")
    selected = {}
    for line in lines:
        remaining = line.quantity - line.released_quantity
        requested = remaining if quantities is None else quantities.get(line.pk, Decimal("0"))
        requested = Decimal(str(requested or 0))
        if requested < 0 or requested > remaining:
            raise ValidationError(f"Release quantity for {line.product} must be between 0 and {remaining}.")
        if requested:
            selected[line.pk] = requested
    releasable = [line for line in lines if line.pk in selected]
    if not releasable:
        raise ValidationError("There is no remaining quantity to release from this Blanket Order.")
    order = SaleOrder.objects.create(
        company_id=blanket.company_id,
        customer_id=blanket.customer_id,
        order_type_id=blanket.order_type_id,
        currency=blanket.currency,
        price_list=blanket.pricelist.name if blanket.pricelist_id else blanket.currency,
        payment_terms=blanket.payment_terms,
        notes=f"Released from Blanket Order {blanket.code}.",
    )
    release = SalesBlanketRelease.objects.create(
        blanket_order=blanket,
        sale_order=order,
        released_by=actor if getattr(actor, "pk", None) else None,
        released_at=timezone.now(),
        status=SalesBlanketRelease.Status.RELEASED,
        notes=f"Released {len(releasable)} blanket line(s).",
    )
    order_lines = []
    now = timezone.now()
    for line in releasable:
        quantity = selected[line.pk]
        order_lines.append(
            SaleOrderLine(
                order=order,
                product_id=line.product_id,
                description=line.description or line.product.name,
                quantity=quantity,
                uom=line.product.unit,
                unit_price=line.unit_price,
                discount_percent=line.discount_percent,
                tax_percent=line.tax_percent,
            )
        )
        line.released_quantity += quantity
        line.updated_at = now
    SaleOrderLine.objects.bulk_create(order_lines, batch_size=500)
    SalesBlanketOrderLine.objects.bulk_update(releasable, ["released_quantity", "updated_at"], batch_size=500)
    recalculate_sale_order_totals(order)
    subtotal = sum((line.quantity * line.unit_price for line in lines), Decimal("0"))
    discount = sum((line.quantity * line.unit_price * line.discount_percent / Decimal("100") for line in lines), Decimal("0"))
    untaxed = subtotal - discount
    tax = sum(((line.quantity * line.unit_price - line.quantity * line.unit_price * line.discount_percent / Decimal("100")) * line.tax_percent / Decimal("100") for line in lines), Decimal("0"))
    blanket.subtotal = subtotal
    blanket.discount_amount = discount
    blanket.untaxed_amount = untaxed
    blanket.tax_amount = tax
    blanket.grand_total = untaxed + tax
    blanket.save(update_fields=["subtotal", "discount_amount", "untaxed_amount", "tax_amount", "grand_total", "updated_at"])
    blanket._released_order_id = order.pk
    blanket._release_id = release.pk
    return blanket


def sales_service_workflow_hook(*, instance, action, actor):
    if not is_app_enabled("gs-master-sale"):
        return
    if action in {"start", "complete"} and not instance.sale_order_id:
        raise ValidationError("A Service Order must be linked to a Sales Order.")
    if action == "complete":
        pending = instance.phases.exclude(
            status__in=[SalesServicePhase.Status.DONE, SalesServicePhase.Status.CANCELLED]
        ).exists()
        if pending:
            raise ValidationError("All active Service Order phases must be completed before the Service Order is done.")


def sales_service_phase_workflow_hook(*, instance, action, actor):
    if not is_app_enabled("gs-master-sale"):
        return
    if action == "start":
        instance.started_date = timezone.localdate()
        instance.save(update_fields=["started_date", "updated_at"])
    if action == "complete":
        instance.completed_date = timezone.localdate()
        instance.save(update_fields=["completed_date", "updated_at"])


def sales_pricelist_workflow_hook(*, instance, action, actor):
    if not is_app_enabled("gs-master-sale"):
        return
    if action in {"submit", "confirm"} and not instance.items.filter(active=True).exists() and instance.product_selection != SalesPricelist.ProductSelection.ALL:
        raise ValidationError("A Pricelist must contain at least one active product item before approval.")
    if action == "confirm" and instance.status == SalesPricelist.Status.DRAFT:
        instance.status = SalesPricelist.Status.APPROVED
    if action == "cancel" and instance.active:
        instance.active = False
        instance.save(update_fields=["active", "updated_at"])


def sales_promotion_workflow_hook(*, instance, action, actor):
    if not is_app_enabled("gs-master-sale"):
        return
    if action == "confirm" and instance.value <= 0 and instance.reward_value <= 0:
        raise ValidationError("A Promotion must define a positive discount or reward value before confirmation.")
    if action == "activate":
        instance.active = True
        instance.save(update_fields=["active", "updated_at"])
    elif action in {"expire", "cancel"}:
        instance.active = False
        instance.save(update_fields=["active", "updated_at"])


def sales_customer_target_workflow_hook(*, instance, action, actor):
    if not is_app_enabled("gs-master-sale"):
        return
    if action in {"confirm", "start"} and instance.target_amount <= 0:
        raise ValidationError("A Customer Target must have a positive target amount.")
    if action == "close":
        instance.closed_at = timezone.now()
        instance.save(update_fields=["closed_at", "updated_at"])
    elif action == "reward":
        instance.active = False
        instance.save(update_fields=["active", "updated_at"])


def register_master_sale_workflow_hooks():
    register_before_workflow_hook("core.saleorder", "confirm", sales_confirm_hook)
    register_before_workflow_hook("core.saleorder", "cancel", sales_cancel_hook)
    try:
        from modules.finance.invoice_posting import register_invoice_post_observer
        register_invoice_post_observer(sales_invoice_posted_observer)
    except ImportError:
        pass
    for action in ("submit", "confirm", "start", "close", "cancel", "reject"):
        register_before_workflow_hook("gs_master_sale.salesblanketorder", action, sales_blanket_workflow_hook)
    for action in ("start", "complete", "cancel"):
        register_before_workflow_hook("gs_master_sale.salesserviceorder", action, sales_service_workflow_hook)
    for action in ("start", "complete", "cancel"):
        register_before_workflow_hook("gs_master_sale.salesservicephase", action, sales_service_phase_workflow_hook)
    for action in ("submit", "confirm", "reject", "cancel"):
        register_before_workflow_hook("gs_master_sale.salespricelist", action, sales_pricelist_workflow_hook)
    for action in ("confirm", "activate", "expire", "cancel"):
        register_before_workflow_hook("gs_master_sale.salespromotion", action, sales_promotion_workflow_hook)
    for action in ("confirm", "start", "close", "reward", "cancel"):
        register_before_workflow_hook("gs_master_sale.salescustomertarget", action, sales_customer_target_workflow_hook)


def pricelist_href(order):
    return reverse("gs_sales_apply_pricelist", kwargs={"pk": order.pk})


def promotion_href(order):
    return reverse("gs_sales_apply_promotion", kwargs={"pk": order.pk})


def assignment_href(order):
    return reverse("gs_sales_assignments", kwargs={"pk": order.pk})
