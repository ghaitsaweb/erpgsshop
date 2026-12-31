"""Inventory adapters for the shared Approval Workflow engine."""

from modules.approval_workflow.adapters import register_approval_adapter

from .services import (
    inventory_approval_lifecycle,
    inventory_approval_result,
    submit_inventory_approval,
)


def register_inventory_approval_adapters():
    for model_label in (
        "gsshop_inventory.inventorytransfer",
        "gsshop_inventory.inventorylandedcost",
        "gsshop_inventory.inventoryrouteexecution",
        "gsshop_inventory.inventorypickingbatch",
    ):
        register_approval_adapter(
            model_label,
            submit=submit_inventory_approval,
            lifecycle=inventory_approval_lifecycle,
            result=inventory_approval_result,
        )
