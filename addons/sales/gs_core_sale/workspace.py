from modules.apphub.workspaces import register_workspace_contribution, register_workspace_entities


def register_sale_workspace():
    register_workspace_entities(
        "sales",
        ["direct-sales"],
        labels={"direct-sales": "Direct Sales"},
    )
    register_workspace_contribution(
        "sales",
        group_label="Sales",
        group_icon="S",
        items=[
            {
                "label": "Quotations",
                "url": "/app/sales/?sales_view=quotations",
                "permission_entity": "sales",
            },
            {
                "label": "Sales Orders",
                "url": "/app/sales/?sales_view=orders",
                "permission_entity": "sales",
            },
            {
                "label": "Direct Sales",
                "entity": "direct-sales",
                "permission_entity": "direct-sales",
            }
        ],
    )
    register_workspace_contribution(
        "sales",
        group_label="Dashboard",
        group_icon="D",
        items=[
            {
                "label": "Sales Flow",
                "feature": "sales-flow",
                "feature_url_name": "sales_feature",
                "permission_entity": "sales",
            },
            {
                "label": "Sales Intelligence",
                "feature": "sales-intelligence",
                "feature_url_name": "sales_feature",
                "permission_entity": "sales",
            },
        ],
    )
