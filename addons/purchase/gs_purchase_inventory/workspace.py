from modules.apphub.workspaces import register_workspace_contribution


def register_purchase_inventory_workspace():
    register_workspace_contribution(
        "purchase",
        group_label="Configuration",
        group_icon="C",
        items=[
            {
                "label": "Purchase Inventory Settings",
                "url": "/app/purchase-inventory/settings/",
                "permission_entity": "purchase-settings",
            }
        ],
    )
