from core.document_registry import register_document_action, register_document_tab

from .services import (
    assignment_href,
    pricelist_href,
    promotion_href,
    register_master_sale_workflow_hooks,
)


def register_master_sale_extensions():
    register_master_sale_workflow_hooks()
    register_document_action(
        "sales", "apply-pricelist",
        {"label": "Apply Pricelist", "from": ["draft"], "to": "draft", "href_builder": pricelist_href},
    )
    register_document_action(
        "sales", "apply-promotion",
        {"label": "Apply Promotion", "from": ["draft"], "to": "draft", "href_builder": promotion_href},
    )
    register_document_tab(
        "sales", "sales-team",
        {
            "label": "Sales Team",
            "template": "gs_master_sale/sales_team_tab.html",
            "requires_object": True,
            "captures": ["sales_team_assignments"],
            "is_visible": lambda instance, _user: bool(instance),
        },
    )
