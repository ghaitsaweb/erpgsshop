from core.document_registry import register_document_action, register_document_tab

from .services import confirm_direct_sale_action, direct_sale_is_confirmable


def register_sale_extensions():
    register_document_action(
        "sales",
        "direct-confirm",
        {
            "label": "Confirm Direct Sale",
            "from": ["draft", "sent"],
            "to": "sale",
            "primary": True,
            "handler": confirm_direct_sale_action,
            "is_available": direct_sale_is_confirmable,
        },
    )
    register_document_tab(
        "sales",
        "direct-fulfillment",
        {
            "label": "Direct Fulfillment",
            "template": "gs_core_sale/direct_fulfillment.html",
            "requires_object": True,
            "captures": ["direct_fulfillment"],
            "is_visible": lambda instance, _user: hasattr(instance, "direct_sale"),
        },
    )
