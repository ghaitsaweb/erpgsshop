from modules.apphub.workspaces import (
    register_workspace_contribution,
    register_workspace_entities,
    register_workspace_feature,
)


def register_assets_workspace():
    register_workspace_entities(
        "assets",
        ["assets", "asset-categories", "facility-areas", "asset-images", "asset-documents", "asset-state-logs"],
        labels={
            "assets": "Assets",
            "asset-categories": "Asset Categories",
            "facility-areas": "Facility Areas",
            "asset-images": "Asset Images",
            "asset-documents": "Asset Documents",
            "asset-state-logs": "Asset State Log",
        },
    )
    register_workspace_contribution(
        "assets",
        group_label="Asset Register",
        group_icon="A",
        items=[
            {"label": "Assets", "url": "/app/assets/", "permission_entity": "assets"},
            {"label": "Asset Categories", "url": "/app/asset-categories/", "permission_entity": "asset-categories"},
            {"label": "Facility Areas", "url": "/app/facility-areas/", "permission_entity": "facility-areas"},
            {"label": "Asset State Log", "url": "/app/asset-state-logs/", "permission_entity": "asset-state-logs"},
            {"label": "Asset Dashboard", "url": "/apps/assets/dashboard/", "permission_entity": "assets"},
            {"label": "Barcode Labels", "url": "/apps/assets/barcodes/", "permission_entity": "assets"},
            {"label": "Mobile Asset Shell", "url": "/mobile/assets/", "permission_entity": "assets"},
        ],
    )
    register_workspace_feature(
        "assets",
        "dashboard",
        {"label": "Asset Dashboard", "url": "/apps/assets/dashboard/"},
    )
    register_workspace_feature(
        "assets",
        "mobile",
        {"label": "Mobile Asset Shell", "url": "/mobile/assets/"},
    )
    register_workspace_feature(
        "assets",
        "barcodes",
        {"label": "Barcode Labels", "url": "/apps/assets/barcodes/"},
    )
