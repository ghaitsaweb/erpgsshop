from modules.apphub.workspaces import (
    register_workspace_contribution,
    register_workspace_entities,
    register_workspace_feature,
)


MANUFACTURING_ENTITIES = [
    "boms",
    "manufacturing-orders",
    "manufacturing-work-centers",
    "manufacturing-work-center-groups",
    "manufacturing-labor",
    "manufacturing-work-center-schedules",
    "manufacturing-plans",
    "manufacturing-plan-lines",
    "manufacturing-master-schedules",
    "manufacturing-cost-actualizations",
    "manufacturing-job-order-splits",
    "manufacturing-operations",
    "manufacturing-byproducts",
    "manufacturing-job-orders",
    "manufacturing-records",
    "manufacturing-outputs",
    "manufacturing-material-consumptions",
    "manufacturing-scrap",
    "manufacturing-unbuild-orders",
    "manufacturing-unbuild-moves",
    "manufacturing-rework-orders",
    "manufacturing-rework-materials",
]

MANUFACTURING_LABELS = {
    "boms": "Bills of Material",
    "manufacturing-orders": "Manufacturing Orders",
    "manufacturing-work-centers": "Manufacturing Work Centers",
    "manufacturing-work-center-groups": "Work Center Groups",
    "manufacturing-labor": "Manufacturing Labor",
    "manufacturing-work-center-schedules": "Work Center Schedule",
    "manufacturing-plans": "MRP Plans",
    "manufacturing-plan-lines": "MRP Plan Lines",
    "manufacturing-master-schedules": "Master Production Schedule",
    "manufacturing-cost-actualizations": "Cost Actualization",
    "manufacturing-job-order-splits": "Split Job Orders",
    "manufacturing-operations": "Manufacturing Operations",
    "manufacturing-byproducts": "Manufacturing Byproducts",
    "manufacturing-job-orders": "Manufacturing Job Orders",
    "manufacturing-records": "Manufacturing Records",
    "manufacturing-outputs": "Manufacturing Output History",
    "manufacturing-material-consumptions": "Material Consumption History",
    "manufacturing-scrap": "Manufacturing Scrap",
    "manufacturing-unbuild-orders": "Unbuild Orders",
    "manufacturing-unbuild-moves": "Unbuild Stock Evidence",
    "manufacturing-rework-orders": "Rework Orders",
    "manufacturing-rework-materials": "Rework Material Consumption",
}


def register_manufacturing_workspace():
    register_workspace_entities("manufacturing", MANUFACTURING_ENTITIES, labels=MANUFACTURING_LABELS)
    register_workspace_feature(
        "manufacturing",
        "schedule-gantt",
        {"label": "Work Center Gantt", "url": "/apps/manufacturing/schedule-gantt/"},
    )
    register_workspace_feature(
        "manufacturing",
        "reports",
        {"label": "Manufacturing Reports", "url": "/apps/manufacturing/reports/"},
    )
    register_workspace_contribution(
        "manufacturing",
        group_label="Operator & Control",
        group_icon="O",
        items=[
            {
                "label": "Operator Kiosk",
                "url": "/apps/manufacturing/kiosk/",
                "permission_entity": "manufacturing-job-orders",
            },
            {
                "label": "Work Center Gantt",
                "url": "/apps/manufacturing/schedule-gantt/",
                "permission_entity": "manufacturing-work-center-schedules",
            },
            {
                "label": "Manufacturing Reports",
                "url": "/apps/manufacturing/reports/",
                "permission_entity": "manufacturing-orders",
            },
        ],
    )
