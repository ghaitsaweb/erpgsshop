from core.document_registry import register_document_action, register_document_tab

from .services import (
    apply_recommended_quantities_action,
    check_stock_action,
    is_po_stock_check_available,
    is_pr_stock_check_available,
    register_purchase_inventory_workflow_hooks,
)


def register_purchase_inventory_extensions():
    register_purchase_inventory_workflow_hooks()

    register_document_action(
        "purchase-requests",
        "check-stock",
        {
            "label": "Check Stock",
            "from": ["draft", "pending", "partial_approved"],
            "to": None,
            "preserve_status": True,
            "handler": check_stock_action,
            "is_available": is_pr_stock_check_available,
        },
    )
    register_document_action(
        "purchases",
        "check-stock",
        {
            "label": "Check Stock",
            "from": ["draft", "sent"],
            "to": None,
            "preserve_status": True,
            "handler": check_stock_action,
            "is_available": is_po_stock_check_available,
        },
    )
    register_document_action(
        "purchase-quotations",
        "check-stock",
        {
            "label": "Check Stock",
            "from": ["draft", "sent"],
            "to": None,
            "preserve_status": True,
            "handler": check_stock_action,
            "is_available": is_po_stock_check_available,
        },
    )
    register_document_action(
        "purchase-quotations",
        "use-recommended-qty",
        {
            "label": "Use Recommended Qty",
            "from": ["draft", "sent"],
            "to": None,
            "preserve_status": True,
            "handler": apply_recommended_quantities_action,
            "is_available": is_po_stock_check_available,
        },
    )
    register_document_action(
        "purchases",
        "use-recommended-qty",
        {
            "label": "Use Recommended Qty",
            "from": ["draft", "sent"],
            "to": None,
            "preserve_status": True,
            "handler": apply_recommended_quantities_action,
            "is_available": is_po_stock_check_available,
        },
    )
    register_document_tab(
        "purchase-requests",
        "stock-check",
        {
            "label": "Stock Check",
            "template": "purchase_inventory/purchase_request_stock_check.html",
            "requires_object": True,
            "captures": ["purchase_inventory_stock_check"],
            "is_visible": lambda instance, user: is_pr_stock_check_available(instance),
        },
    )
    register_document_tab(
        "purchases",
        "stock-check",
        {
            "label": "Stock Check",
            "template": "purchase_inventory/purchase_order_stock_check.html",
            "requires_object": True,
            "captures": ["purchase_inventory_stock_check"],
            "is_visible": lambda instance, user: is_po_stock_check_available(instance),
        },
    )
    register_document_tab(
        "purchase-quotations",
        "stock-check",
        {
            "label": "Stock Check",
            "template": "purchase_inventory/purchase_quotation_stock_check.html",
            "requires_object": True,
            "captures": ["purchase_inventory_stock_check"],
            "is_visible": lambda instance, user: is_po_stock_check_available(instance),
        },
    )
