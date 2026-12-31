from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from modules.apphub.access import can_access_app, enabled_app_required
from modules.apphub.models import ERPApp
from .models import (
    ManufacturingCostActualization,
    ManufacturingJobOrder,
    ManufacturingOrder,
    ManufacturingOutput,
    ManufacturingPlanLine,
    ManufacturingRecord,
    ManufacturingScrap,
    ManufacturingWorkCenter,
    ManufacturingWorkCenterSchedule,
)
from .services import (
    complete_manufacturing_job_order,
    confirm_manufacturing_record,
    pause_manufacturing_job_order,
    start_manufacturing_job_order,
)
from modules.organization.context import scope_queryset


def _deny(request):
    messages.error(request, "You do not have access to Manufacturing.")
    return redirect("dashboard")


def _manufacturing_access(request):
    return can_access_app(request.user, "manufacturing")


@login_required
@enabled_app_required("gs-manuf")
def manufacturing_kiosk(request):
    if not _manufacturing_access(request):
        return _deny(request)
    app = ERPApp.objects.filter(slug="manufacturing").first()
    work_center_id = request.GET.get("work_center", "").strip()
    jobs = scope_queryset(
        ManufacturingJobOrder.objects.select_related(
            "manufacturing_order", "manufacturing_order__bom__product", "operation", "work_center", "operator"
        ).filter(
            status__in=[
                ManufacturingJobOrder.Status.PLANNED,
                ManufacturingJobOrder.Status.READY,
                ManufacturingJobOrder.Status.IN_PROGRESS,
                ManufacturingJobOrder.Status.PAUSED,
                ManufacturingJobOrder.Status.PARTIAL,
            ]
        ).order_by("work_center__code", "sequence", "pk")
    )
    if work_center_id.isdigit():
        jobs = jobs.filter(work_center_id=int(work_center_id))
    work_centers = scope_queryset(ManufacturingWorkCenter.objects.filter(active=True).order_by("code"))
    return render(
        request,
        "gs_manuf/manufacturing_kiosk.html",
        {"app": app, "jobs": jobs, "work_centers": work_centers, "selected_work_center": work_center_id},
    )


@require_POST
@login_required
@enabled_app_required("gs-manuf")
def manufacturing_kiosk_action(request):
    if not _manufacturing_access(request):
        return _deny(request)
    action = request.POST.get("action", "").strip()
    job_id = request.POST.get("job_id", "").strip()
    handlers = {
        "start": start_manufacturing_job_order,
        "pause": pause_manufacturing_job_order,
        "complete": complete_manufacturing_job_order,
    }
    if action == "record":
        handler = None
    else:
        handler = handlers.get(action)
    if not job_id.isdigit():
        messages.error(request, "Kiosk action is invalid.")
        return redirect("gs_manuf_kiosk")
    job = get_object_or_404(scope_queryset(ManufacturingJobOrder.objects.all()), pk=int(job_id))
    try:
        if action == "record":
            quantity = Decimal(str(request.POST.get("quantity", "0") or 0)).quantize(Decimal("0.001"))
            if quantity <= 0:
                raise ValidationError("Output quantity must be positive.")
            record = ManufacturingRecord.objects.create(
                job_order=job,
                name=f"KIOSK-{job.pk}-{timezone.now():%Y%m%d%H%M%S%f}"[:80],
                processed_quantity=quantity,
                operator=request.user,
                notes="Recorded from Manufacturing Operator Kiosk.",
            )
            confirm_manufacturing_record(record, request.user)
        elif handler is None:
            raise ValidationError("Kiosk action is invalid.")
        else:
            handler(job, request.user)
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    else:
        messages.success(request, f"Job Order {job.name} updated.")
    return redirect("gs_manuf_kiosk")


@login_required
@enabled_app_required("gs-manuf")
def manufacturing_schedule_gantt(request):
    if not _manufacturing_access(request):
        return _deny(request)
    start_date = timezone.localdate()
    schedules = list(
        scope_queryset(
            ManufacturingWorkCenterSchedule.objects.select_related("work_center", "job_order", "job_order__manufacturing_order")
            .filter(planned_end__date__gte=start_date)
            .exclude(status=ManufacturingWorkCenterSchedule.Status.CANCELLED)
            .order_by("work_center__code", "planned_start", "pk")
        )[:250]
    )
    return render(request, "gs_manuf/manufacturing_schedule_gantt.html", {"schedules": schedules, "start_date": start_date})


@login_required
@enabled_app_required("gs-manuf")
def manufacturing_reports(request):
    if not _manufacturing_access(request):
        return _deny(request)
    orders = scope_queryset(ManufacturingOrder.objects.all())
    plans = scope_queryset(ManufacturingPlanLine.objects.all())
    scraps = scope_queryset(ManufacturingScrap.objects.filter(status=ManufacturingScrap.Status.POSTED))
    costs = scope_queryset(ManufacturingCostActualization.objects.filter(status=ManufacturingCostActualization.Status.POSTED))
    order_summary = orders.values("status").annotate(total=Count("pk"), quantity=Sum("quantity")).order_by("status")
    recent_orders = list(orders.select_related("bom__product", "warehouse").order_by("-planned_start", "-pk")[:30])
    output_trend = list(
        scope_queryset(ManufacturingOutput.objects.all())
        .values("produced_at__date")
        .annotate(quantity=Sum("quantity"), runs=Count("pk"))
        .order_by("-produced_at__date")[:30]
    )
    context = {
        "metrics": [
            ("Orders", orders.count()),
            ("Planned Units", orders.aggregate(total=Sum("quantity"))["total"] or Decimal("0")),
            ("MRP Shortage", plans.aggregate(total=Sum("shortage_quantity"))["total"] or Decimal("0")),
            ("Scrap Units", scraps.aggregate(total=Sum("quantity"))["total"] or Decimal("0")),
            ("Posted Cost", costs.aggregate(total=Sum("total_cost"))["total"] or Decimal("0")),
        ],
        "order_summary": order_summary,
        "recent_orders": recent_orders,
        "output_trend": output_trend,
        "report_links": {
            "orders": reverse("entity_list", args=["manufacturing-orders"]),
            "plans": reverse("entity_list", args=["manufacturing-plans"]),
            "costs": reverse("entity_list", args=["manufacturing-cost-actualizations"]),
        },
    }
    return render(request, "gs_manuf/manufacturing_reports.html", context)
