from modules.apphub.workspaces import register_workspace_contribution, register_workspace_entities


def register_master_sale_workspace():
    entities = [
        "sales-pricelists", "sales-pricelist-items", "sales-promotions",
        "sales-promotion-rules", "sales-promotion-criteria", "sales-promotion-rewards", "sales-promotion-vouchers", "sales-promotion-voucher-batches", "sales-promotion-voucher-usages",
        "sales-loyalty-programs", "sales-loyalty-rules", "sales-loyalty-tiers", "sales-loyalty-rewards", "sales-loyalty-accounts", "sales-loyalty-transactions", "sales-teams",
        "sales-team-members", "sales-order-salespersons", "sales-credit-limits",
        "sales-customer-targets", "sales-customer-segments", "sales-product-categories", "sales-commission-plans", "sales-commission-plan-lines", "sales-commission-tiers", "sales-commission-entries",
        "sales-blanket-orders", "sales-blanket-order-lines", "sales-blanket-releases", "sales-service-orders", "sales-service-phases",
    ]
    register_workspace_entities("sales", entities)
    register_workspace_contribution(
        "sales", group_label="Master Data", group_icon="M",
        items=[
            {"label": "Pricelists", "entity": "sales-pricelists"},
            {"label": "Pricelist Items", "entity": "sales-pricelist-items"},
            {"label": "Promotions", "entity": "sales-promotions"},
            {"label": "Promotion Rules", "entity": "sales-promotion-rules"},
            {"label": "Promotion Criteria", "entity": "sales-promotion-criteria"},
            {"label": "Promotion Rewards", "entity": "sales-promotion-rewards"},
            {"label": "Promotion Vouchers", "entity": "sales-promotion-vouchers"},
            {"label": "Voucher Batches", "entity": "sales-promotion-voucher-batches"},
            {"label": "Voucher Usages", "entity": "sales-promotion-voucher-usages"},
            {"label": "Loyalty Programs", "entity": "sales-loyalty-programs"},
            {"label": "Loyalty Rules", "entity": "sales-loyalty-rules"},
            {"label": "Loyalty Tiers", "entity": "sales-loyalty-tiers"},
            {"label": "Loyalty Rewards", "entity": "sales-loyalty-rewards"},
            {"label": "Loyalty Accounts", "entity": "sales-loyalty-accounts"},
            {"label": "Loyalty Transactions", "entity": "sales-loyalty-transactions"},
            {"label": "Credit Limits", "entity": "sales-credit-limits"},
            {"label": "Customer Targets", "entity": "sales-customer-targets"},
            {"label": "Customer Segments", "entity": "sales-customer-segments"},
            {"label": "Product Categories", "entity": "sales-product-categories"},
        ],
    )
    register_workspace_contribution(
        "sales", group_label="Sales Team Management", group_icon="T",
        items=[
            {"label": "Sales Teams", "entity": "sales-teams"},
            {"label": "Team Members", "entity": "sales-team-members"},
            {"label": "Order Salespersons", "entity": "sales-order-salespersons"},
            {"label": "Commission Plans", "entity": "sales-commission-plans"},
            {"label": "Commission Plan Lines", "entity": "sales-commission-plan-lines"},
            {"label": "Commission Tiers", "entity": "sales-commission-tiers"},
            {"label": "Commission Entries", "entity": "sales-commission-entries"},
        ],
    )
    register_workspace_contribution(
        "sales", group_label="Agreement", group_icon="A",
        items=[
            {"label": "Blanket Orders", "entity": "sales-blanket-orders"},
            {"label": "Blanket Order Lines", "entity": "sales-blanket-order-lines"},
            {"label": "Blanket Releases", "entity": "sales-blanket-releases"},
        ],
    )
    register_workspace_contribution(
        "sales", group_label="Service", group_icon="V",
        items=[
            {"label": "Service Orders", "entity": "sales-service-orders"},
            {"label": "Service Phases", "entity": "sales-service-phases"},
        ],
    )
