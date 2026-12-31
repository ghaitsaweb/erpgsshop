from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from modules.purchase.access import can_purchase_entity_action, scope_purchase_queryset
from modules.purchase.models import GoodsReceipt, PurchaseQuotation, PurchaseRequest, PurchaseStockDemand
from core.models import PurchaseOrder


ENTITY_MODELS = {
    "purchase-requests": PurchaseRequest,
    "purchase-quotations": PurchaseQuotation,
    "purchases": PurchaseOrder,
    "goods-receipts": GoodsReceipt,
    "purchase-stock-demands": PurchaseStockDemand,
}

ENTITY_FIELDS = {
    "purchase-requests": ("id", "number", "company_id", "status", "request_date", "required_date"),
    "purchase-quotations": ("id", "number", "company_id", "status", "issue_date", "quoted_amount"),
    "purchases": ("id", "number", "company_id", "status", "order_date", "total", "currency"),
    "goods-receipts": ("id", "number", "company_id", "status", "receipt_date", "order_id", "warehouse_id"),
    "purchase-stock-demands": (
        "id",
        "request_line_id",
        "warehouse_id",
        "required_date",
        "demanded_quantity",
        "fulfilled_quantity",
        "status",
    ),
}


@login_required
@require_GET
def purchase_mcp_catalog(request):
    del request
    return JsonResponse(
        {
            "module": "purchase",
            "version": "1.0",
            "operations": [
                {
                    "name": "purchase.snapshot",
                    "method": "GET",
                    "path": "/api/mcp/purchase/snapshot/",
                    "entities": sorted(ENTITY_MODELS),
                    "max_rows": 100,
                    "authorization": "ERP login + Purchase company scope",
                }
            ],
            "writes": "disabled; use the governed ERP workflow or explicit MCP adapter",
        }
    )


@login_required
@require_GET
def purchase_mcp_snapshot(request):
    entity = request.GET.get("entity", "purchases").strip()
    model = ENTITY_MODELS.get(entity)
    if model is None:
        return JsonResponse({"detail": "Unsupported Purchase entity."}, status=400)
    if not can_purchase_entity_action(request.user, entity, "view"):
        return JsonResponse({"detail": "Purchase entity is outside your access scope."}, status=403)
    try:
        limit = min(max(int(request.GET.get("limit", "50")), 1), 100)
    except (TypeError, ValueError):
        return JsonResponse({"detail": "limit must be an integer between 1 and 100."}, status=400)
    queryset = scope_purchase_queryset(request.user, entity, model.objects.all())
    search = request.GET.get("q", "").strip()
    if search and entity in {"purchase-requests", "purchase-quotations", "purchases", "goods-receipts"}:
        queryset = queryset.filter(number__icontains=search)
    rows = list(
        queryset.order_by("-pk")
        .values(*ENTITY_FIELDS[entity])[:limit]
    )
    return JsonResponse(
        {
            "module": "purchase",
            "entity": entity,
            "count": len(rows),
            "limit": limit,
            "truncated": len(rows) == limit,
            "rows": rows,
        }
    )
