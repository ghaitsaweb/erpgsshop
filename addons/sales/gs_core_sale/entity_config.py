from .models import DirectSale


def direct_sale_collection(*args, **kwargs):
    from .views import direct_sale_collection as handler

    return handler(*args, **kwargs)


def direct_sale_create(*args, **kwargs):
    from .views import direct_sale_create as handler

    return handler(*args, **kwargs)


def direct_sale_edit(*args, **kwargs):
    from .views import direct_sale_edit as handler

    return handler(*args, **kwargs)


ENTITY_CONFIG = {
    "direct-sales": {
        "model": DirectSale,
        "title": "Direct Sales",
        "singular": "Direct Sale",
        "columns": [
            ("sale_order", "Sales Order"),
            ("sale_order__customer", "Customer"),
            ("warehouse", "Warehouse"),
            ("status", "Status"),
            ("sale_order__total", "Total"),
        ],
        "search": ["sale_order__number", "sale_order__customer__name", "warehouse__name"],
        "select_related": ["sale_order", "sale_order__customer", "warehouse", "picking", "invoice"],
        "collection_handler": direct_sale_collection,
        "create_handler": direct_sale_create,
        "edit_handler": direct_sale_edit,
        "creatable": True,
        "editable": True,
        "deletable": False,
        "view_modes": ("list",),
        "page_size": 25,
    },
}
