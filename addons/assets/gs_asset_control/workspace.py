from modules.apphub.workspaces import (
    register_workspace_contribution,
    register_workspace_entities,
    register_workspace_feature,
)


ASSET_CONTROL_ENTITIES = [
    "asset-movements",
    "asset-movement-lines",
    "asset-usages",
    "asset-usage-lines",
    "asset-physical-verifications",
    "asset-physical-verification-lines",
    "asset-missing-histories",
    "employee-asset-requests",
    "employee-asset-request-lines",
    "employee-asset-returns",
    "employee-asset-return-lines",
]

ASSET_CONTROL_LABELS = {
    "asset-movements": "Asset Movements",
    "asset-movement-lines": "Movement Lines",
    "asset-usages": "Asset Usage",
    "asset-usage-lines": "Usage Lines",
    "asset-physical-verifications": "Physical Verification",
    "asset-physical-verification-lines": "Verification Lines",
    "asset-missing-histories": "Missing Asset History",
    "employee-asset-requests": "Employee Asset Requests",
    "employee-asset-request-lines": "Request Lines",
    "employee-asset-returns": "Employee Asset Returns",
    "employee-asset-return-lines": "Return Lines",
}


def register_asset_control_workspace():
    register_workspace_entities("assets", ASSET_CONTROL_ENTITIES, labels=ASSET_CONTROL_LABELS)
    register_workspace_contribution(
        "assets",
        group_label="Asset Control",
        group_icon="C",
        items=[
            {"label": "Asset Movements", "url": "/app/asset-movements/", "permission_entity": "asset-movements"},
            {"label": "Asset Usage", "url": "/app/asset-usages/", "permission_entity": "asset-usages"},
            {"label": "Physical Verification", "url": "/app/asset-physical-verifications/", "permission_entity": "asset-physical-verifications"},
            {"label": "Employee Asset Requests", "url": "/app/employee-asset-requests/", "permission_entity": "employee-asset-requests"},
            {"label": "Employee Asset Returns", "url": "/app/employee-asset-returns/", "permission_entity": "employee-asset-returns"},
            {"label": "Asset Control Reports", "url": "/apps/assets/control/reports/", "permission_entity": "asset-movements"},
        ],
    )
    register_workspace_feature(
        "assets",
        "control-reports",
        {"label": "Asset Control Reports", "url": "/apps/assets/control/reports/"},
    )
