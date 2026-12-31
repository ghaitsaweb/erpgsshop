from django.urls import reverse

from core.document_registry import register_document_action


def register_intercompany_purchase_extensions():
    register_document_action(
        "sales",
        "intercompany-purchase",
        {
            "label": "Create Intercompany Purchase",
            "from": ["sale", "closed"],
            "to": "sale",
            "preserve_status": True,
            "href_builder": lambda order: reverse(
                "gs_intercompany_purchase_create",
                kwargs={"pk": order.pk},
            ),
        },
    )
    register_document_action(
        "purchases",
        "intercompany-sale",
        {
            "label": "Create Intercompany Sale",
            "from": ["confirmed", "completed", "closed"],
            "to": "confirmed",
            "preserve_status": True,
            "href_builder": lambda order: reverse(
                "gs_intercompany_sale_create",
                kwargs={"pk": order.pk},
            ),
        },
    )
