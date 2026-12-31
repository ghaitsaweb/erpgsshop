from django.urls import reverse

from core.entity_detail_extensions import register_entity_detail_extension


def _edit(entity, instance):
    return {"url": reverse("entity_edit", kwargs={"entity": entity, "pk": instance.pk}), "label": str(instance)}


def _promotion(request, obj, context):
    criteria = obj.criteria.filter(active=True).select_related("product", "product_category", "customer_segment", "loyalty_tier")
    rewards = obj.rewards.filter(active=True).select_related("free_product")
    vouchers = obj.vouchers.order_by("code")[:50]
    return {
        "record_links": [
            {"label": "Voucher Batches", "url": reverse("entity_list", kwargs={"entity": "sales-promotion-voucher-batches"}) + f"?promotion={obj.pk}"},
            {"label": "Promotion Vouchers", "url": reverse("entity_list", kwargs={"entity": "sales-promotion-vouchers"}) + f"?promotion={obj.pk}"},
        ],
        "detail_sections": [{"title": "Promotion Engine", "rows": [
            ("State", obj.get_state_display()), ("Customer Target", obj.get_customer_target_display()),
            ("Quantity Basis", obj.get_quantity_basis_display()), ("Reward", obj.get_reward_type_display()),
            ("Usage", f"{obj.used_count}/{obj.usage_limit or '∞'}"),
        ]}],
        "detail_tables": [
            {"title": "Criteria", "headers": ["Sequence", "Type", "Operator", "Value", "Scope"], "rows": [
                [criterion.sequence, criterion.get_criterion_type_display(), criterion.operator,
                 criterion.amount or criterion.quantity or "—",
                 criterion.product or criterion.product_category or criterion.customer_segment or criterion.loyalty_tier or "—"]
                for criterion in criteria
            ], "empty": "No advanced criteria configured."},
            {"title": "Rewards", "headers": ["Sequence", "Type", "Apply On", "Value", "Free Product"], "rows": [
                [reward.sequence, reward.get_reward_type_display(), reward.get_apply_on_display(), reward.value or reward.points, reward.free_product or "—"]
                for reward in rewards
            ], "empty": "Using the promotion legacy reward fields."},
            {"title": "Voucher Inventory", "headers": ["Code", "Customer", "State", "Used", "Valid To"], "rows": [
                [voucher.code, voucher.customer or "Any Customer", voucher.get_state_display(), f"{voucher.used_count}/{voucher.usage_limit}", voucher.valid_to or "—"]
                for voucher in vouchers
            ], "empty": "No vouchers generated."},
        ],
    }


def _loyalty_account(request, obj, context):
    transactions = obj.transactions.select_related("order").order_by("-created_at")[:50]
    return {
        "record_links": [{"label": "Redeem Reward", "url": reverse("gs_sales_loyalty_redeem", kwargs={"pk": obj.pk}), "primary": True}],
        "detail_sections": [{"title": "Loyalty Wallet", "rows": [
            ("Program", obj.program), ("Tier", obj.tier or "—"), ("Points Balance", obj.points_balance),
            ("Lifetime Points", obj.lifetime_points), ("Expiry", obj.points_expiry_date or "Never"),
        ]}],
        "detail_tables": [{"title": "Point Ledger", "headers": ["Date", "Type", "Points", "Remaining", "Sales Order", "Description"], "rows": [
            [tx.created_at.strftime("%Y-%m-%d %H:%M"), tx.get_transaction_type_display(), tx.points, tx.points_remaining, tx.order or "—", tx.description]
            for tx in transactions
        ], "empty": "No loyalty transactions recorded."}],
    }


def _commission_plan(request, obj, context):
    lines = obj.lines.select_related("salesperson", "team").filter(active=True)
    tiers = obj.tiers.filter(active=True)
    entries = obj.entries.select_related("order", "salesperson").order_by("-created_at")[:50]
    return {
        "detail_sections": [{"title": "Commission Rule", "rows": [
            ("Target For", obj.get_target_for_display()), ("Based On", obj.get_based_on_display()),
            ("Reward", obj.get_reward_type_display()), ("Mode", obj.get_commission_mode_display()),
            ("Scope", obj.get_scope_type_display()), ("State", obj.get_state_display()),
        ]}],
        "detail_tables": [
            {"title": "Assigned Salespeople / Teams", "headers": ["Salesperson", "Team", "Rate", "Active"], "rows": [
                [line.salesperson or "—", line.team or "—", line.rate_percent or obj.rate_percent, "Yes"] for line in lines
            ], "empty": "The plan uses the order assignment and default rate."},
            {"title": "Achievement Tiers", "headers": ["Threshold", "Reward", "Type"], "rows": [
                [tier.threshold, tier.reward_value, tier.get_reward_type_display() or obj.get_reward_type_display()] for tier in tiers
            ], "empty": "No tier override configured."},
            {"title": "Commission Ledger", "headers": ["Order", "Salesperson", "Source", "Base", "Commission", "Status"], "rows": [
                [entry.order, entry.salesperson, entry.source_type, entry.base_amount, entry.commission_amount, entry.get_status_display()] for entry in entries
            ], "empty": "No commission entries recorded."},
        ],
    }


def _customer_target(request, obj, context):
    return {"detail_sections": [{"title": "Target Progress", "rows": [
        ("State", obj.get_state_display()), ("Period", f"{obj.period_start} → {obj.period_end}"),
        ("Measure", obj.get_achievement_measure_display()), ("Target", obj.target_amount),
        ("Achieved Amount", obj.achieved_amount), ("Achieved Quantity", obj.achieved_quantity),
        ("Reward", obj.reward_amount or obj.reward_voucher_code or "—"),
    ]}]}


def _blanket(request, obj, context):
    lines = obj.lines.select_related("product").order_by("pk")
    releases = obj.releases.select_related("sale_order", "released_by").order_by("-created_at")
    return {
        "record_links": [
            {"label": "Release Remaining", "url": reverse("gs_sales_blanket_release", kwargs={"pk": obj.pk}), "primary": True},
            {"label": "Release History", "url": reverse("entity_list", kwargs={"entity": "sales-blanket-releases"}) + f"?blanket_order={obj.pk}"},
        ],
        "detail_sections": [{"title": "Blanket Control", "rows": [
            ("Status", obj.get_status_display()), ("Period", f"{obj.date_start} → {obj.date_end or 'Open ended'}"),
            ("Quantity Control", obj.get_quantity_control_display()), ("Released Orders", releases.count()),
            ("Grand Total", obj.grand_total),
        ]}],
        "detail_tables": [
            {"title": "Release Lines", "headers": ["Product", "Ordered", "Released", "Remaining", "Unit Price"], "rows": [
                [line.product, line.quantity, line.released_quantity, line.quantity - line.released_quantity, line.unit_price] for line in lines
            ], "empty": "No blanket lines recorded."},
            {"title": "Release Audit", "headers": ["Sales Order", "Released By", "Date", "Status"], "rows": [
                [release.sale_order or "—", release.released_by or "—", release.released_at or "—", release.get_status_display()] for release in releases
            ], "empty": "No releases recorded."},
        ],
    }


def _service_order(request, obj, context):
    phases = obj.phases.select_related("assigned_to").order_by("sequence", "pk")
    return {
        "record_links": [{"label": "Service Phases", "url": reverse("entity_list", kwargs={"entity": "sales-service-phases"}) + f"?service_order={obj.pk}"}],
        "detail_sections": [{"title": "Service Delivery", "rows": [
            ("Status", obj.get_status_display()), ("Priority", obj.get_priority_display()),
            ("Phase Progress", f"{obj.completed_phase_count}/{obj.phase_count} · {obj.phase_completion_percent}%"),
            ("Payment Progress", f"{obj.payment_percent}%"), ("Scheduled", obj.scheduled_date or "—"),
        ]}],
        "detail_tables": [{"title": "Service Phases", "headers": ["Seq", "Phase", "Status", "Assigned To", "Planned", "Completed"], "rows": [
            [
                {"url": reverse("entity_edit", kwargs={"entity": "sales-service-phases", "pk": phase.pk}), "label": phase.name},
                phase.get_status_display(), phase.assigned_to or "—", phase.planned_date or "—", phase.completed_date or "—",
            ] for phase in phases
        ], "empty": "No service phases configured."}],
    }


def register_master_sale_ui():
    register_entity_detail_extension("gs-master-sale", "sales-promotions", _promotion, sequence=80)
    register_entity_detail_extension("gs-master-sale", "sales-loyalty-accounts", _loyalty_account, sequence=80)
    register_entity_detail_extension("gs-master-sale", "sales-commission-plans", _commission_plan, sequence=80)
    register_entity_detail_extension("gs-master-sale", "sales-customer-targets", _customer_target, sequence=80)
    register_entity_detail_extension("gs-master-sale", "sales-blanket-orders", _blanket, sequence=80)
    register_entity_detail_extension("gs-master-sale", "sales-service-orders", _service_order, sequence=80)
