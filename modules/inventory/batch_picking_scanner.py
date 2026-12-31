"""Multi-document Picking/Batch Packing choreography adapted from HMX."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from uuid import uuid4

from .models import (
    InventoryPicking,
    InventoryPickingBatch,
    InventoryPickingValidationJob,
    InventoryPickingScanEvent,
    InventoryPickingScanMove,
)
from .picking_scanner import import_inventory_picking_barcodes, undo_inventory_picking_scan
from .services import (
    check_inventory_picking_availability,
    set_inventory_picking_done_quantities,
    validate_inventory_picking,
)


MAX_BATCH_PICKINGS = 100
MAX_BATCH_SCANS = 1000


def _require_operator(actor):
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise ValidationError("An authenticated operator is required to scan a Picking Batch.")


def _wizard_bool(options, key, default):
    value = options.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in {0, 1}:
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in {"true", "1", "yes", "y", "on"}:
        return True
    if isinstance(value, str) and value.strip().lower() in {"false", "0", "no", "n", "off"}:
        return False
    raise ValidationError(f"Wizard option '{key}' must be boolean.")


def normalize_inventory_picking_batch_wizard(options=None):
    options = options if isinstance(options, dict) else {}
    package_policy = str(options.get("package_policy") or "preserve").strip().lower()
    route_policy = str(options.get("route_policy") or "native").strip().lower()
    if package_policy not in {"preserve", "require_packed", "skip"}:
        raise ValidationError("package_policy must be preserve, require_packed, or skip.")
    if route_policy not in {"native", "defer"}:
        raise ValidationError("route_policy must be native or defer.")
    return {
        "immediate_transfer": _wizard_bool(options, "immediate_transfer", False),
        "create_backorder": _wizard_bool(options, "create_backorder", True),
        "package_policy": package_policy,
        "route_policy": route_policy,
    }


def _locked_batch(batch):
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(
        pk=getattr(batch, "pk", batch)
    )
    if locked.status not in {
        InventoryPickingBatch.Status.CONFIRMED,
        InventoryPickingBatch.Status.READY,
    }:
        raise ValidationError("Batch scanning is only available on a Confirmed or Ready Picking Batch.")
    return locked


@transaction.atomic
def import_inventory_picking_batch_barcodes(batch, scans, *, actor):
    """Route each scan to the first eligible member Picking in deterministic order."""
    _require_operator(actor)
    if not isinstance(scans, list) or not scans:
        raise ValidationError("No items scanned. Please scan at least one barcode before importing.")
    if len(scans) > MAX_BATCH_SCANS:
        raise ValidationError(f"A Picking Batch import supports at most {MAX_BATCH_SCANS} scans.")
    locked_batch = _locked_batch(batch)
    picking_ids = list(
        locked_batch.pickings.order_by("reference", "pk")
        .values_list("pk", flat=True)[: MAX_BATCH_PICKINGS + 1]
    )
    if not picking_ids:
        raise ValidationError("The Picking Batch has no member Pickings.")
    if len(picking_ids) > MAX_BATCH_PICKINGS:
        raise ValidationError(f"A Picking Batch supports at most {MAX_BATCH_PICKINGS} Pickings.")
    pickings = list(
        InventoryPicking.objects.filter(pk__in=picking_ids)
        .order_by("reference", "pk")
    )
    results = []
    for item in scans:
        target_id = (
            (item.get("picking_id") or item.get("transfer_id") or item.get("active_transfer_id"))
            if isinstance(item, dict)
            else None
        )
        candidate_pickings = pickings
        if target_id not in (None, ""):
            try:
                target_id = int(target_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Picking ID is invalid.") from exc
            candidate_pickings = [picking for picking in pickings if picking.pk == target_id]
            if not candidate_pickings:
                raise ValidationError("The selected Picking is not a member of this Batch Operation.")
        last_error = None
        accepted = None
        for picking in candidate_pickings:
            try:
                # Each rejected member attempt rolls back to its own savepoint;
                # the first accepted member owns the event and Done quantity.
                with transaction.atomic():
                    accepted = import_inventory_picking_barcodes(
                        picking,
                        [item],
                        actor=actor,
                        batch=locked_batch,
                    )[0]
                break
            except ValidationError as exc:
                last_error = exc
        if accepted is None:
            if last_error is not None:
                raise last_error
            raise ValidationError("The scanned item is not expected in this Picking Batch.")
        results.append(accepted)
    return results


@transaction.atomic
def undo_inventory_picking_batch_scan(batch, payload, *, actor):
    """Undo one batch scan using the same record-id/latest-scan contract as HMX mobile."""
    _require_operator(actor)
    locked_batch = _locked_batch(batch)
    payload = payload if isinstance(payload, dict) else {}
    record_id = payload.get("record_id") or payload.get("event_id")
    try:
        record_id = int(record_id) if record_id not in (None, "") else None
    except (TypeError, ValueError) as exc:
        raise ValidationError("Scan record ID is invalid.") from exc

    events = InventoryPickingScanEvent.objects.filter(
        batch=locked_batch,
        is_undone=False,
    ).select_related("picking", "picking_line", "product")
    if record_id:
        event = events.filter(pk=record_id).first()
    else:
        picking_id = payload.get("picking_id") or payload.get("transfer_id")
        events = events.filter(operator=actor)
        if picking_id not in (None, ""):
            try:
                events = events.filter(picking_id=int(picking_id))
            except (TypeError, ValueError) as exc:
                raise ValidationError("Picking ID is invalid.") from exc
        event = events.order_by("-scanned_at", "-pk").first()
    if event is None:
        raise ValidationError("There is no scan to undo.")
    return undo_inventory_picking_scan(
        event,
        actor,
        reason=str(payload.get("reason") or "").strip(),
        undo_request_id=str(payload.get("undo_request_id") or "").strip(),
    )


def _batch_members(batch):
    members = list(
        batch.pickings.select_for_update(of=("self",))
        .order_by("reference", "pk")[: MAX_BATCH_PICKINGS + 1]
    )
    if not members:
        raise ValidationError("The Picking Batch has no member Pickings.")
    if len(members) > MAX_BATCH_PICKINGS:
        raise ValidationError(f"A Picking Batch supports at most {MAX_BATCH_PICKINGS} Pickings.")
    if any(
        picking.company_id != batch.company_id or picking.warehouse_id != batch.warehouse_id
        for picking in members
    ):
        raise ValidationError("Batch members must use the same company and warehouse.")
    return members


@transaction.atomic
def confirm_inventory_picking_batch(batch, actor):
    _require_operator(actor)
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(pk=getattr(batch, "pk", batch))
    if locked.status != InventoryPickingBatch.Status.DRAFT:
        raise ValidationError("Only Draft Picking Batches can be confirmed.")
    if locked.approval_status != InventoryPickingBatch.ApprovalStatus.APPROVED:
        raise ValidationError("Picking Batch approval is required before confirmation.")
    members = _batch_members(locked)
    if any(picking.status not in {InventoryPicking.Status.PARTIAL, InventoryPicking.Status.READY} for picking in members):
        raise ValidationError("Only Partially Available or Ready Pickings can enter a Picking Batch.")
    locked.status = InventoryPickingBatch.Status.CONFIRMED
    locked.confirmed_by = actor
    locked.confirmed_at = timezone.now()
    locked.save(update_fields=["status", "confirmed_by", "confirmed_at", "updated_at"])
    return locked


@transaction.atomic
def ready_inventory_picking_batch(batch, actor):
    _require_operator(actor)
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(pk=getattr(batch, "pk", batch))
    if locked.status != InventoryPickingBatch.Status.CONFIRMED:
        raise ValidationError("Only Confirmed Picking Batches can be marked Ready.")
    _batch_members(locked)
    locked.status = InventoryPickingBatch.Status.READY
    locked.save(update_fields=["status", "updated_at"])
    return locked


@transaction.atomic
def check_inventory_picking_batch_availability(batch, actor):
    """Run the native bounded reservation check for Batch members that still need it."""
    _require_operator(actor)
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(pk=getattr(batch, "pk", batch))
    if locked.status != InventoryPickingBatch.Status.CONFIRMED:
        raise ValidationError("Only Confirmed Picking Batches can check availability.")
    members = _batch_members(locked)
    for picking in members:
        if picking.status in {InventoryPicking.Status.CONFIRMED, InventoryPicking.Status.PARTIAL}:
            check_inventory_picking_availability(picking.pk, actor)
    members = list(
        InventoryPicking.objects.filter(pk__in=[picking.pk for picking in members]).order_by("pk")
    )
    if members and all(picking.status == InventoryPicking.Status.READY for picking in members):
        locked.status = InventoryPickingBatch.Status.READY
        locked.save(update_fields=["status", "updated_at"])
    return locked


@transaction.atomic
def complete_inventory_picking_batch(batch, actor):
    _require_operator(actor)
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(pk=getattr(batch, "pk", batch))
    if locked.status != InventoryPickingBatch.Status.READY:
        raise ValidationError("Only Ready Picking Batches can be completed.")
    members = _batch_members(locked)
    if any(picking.status != InventoryPicking.Status.DONE for picking in members):
        raise ValidationError("Validate every member Picking before completing the Batch.")
    locked.status = InventoryPickingBatch.Status.DONE
    locked.completed_by = actor
    locked.completed_at = timezone.now()
    locked.save(update_fields=["status", "completed_by", "completed_at", "updated_at"])
    return locked


@transaction.atomic
def validate_inventory_picking_batch(batch, actor, *, wizard_options=None):
    """Validate every scannable member and close the Batch Operation atomically."""
    _require_operator(actor)
    options = normalize_inventory_picking_batch_wizard(wizard_options)
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(pk=getattr(batch, "pk", batch))
    if locked.status not in {InventoryPickingBatch.Status.READY, InventoryPickingBatch.Status.VALIDATING}:
        raise ValidationError("Only Ready or Validating Picking Batches can be validated.")
    members = _batch_members(locked)
    if options["immediate_transfer"]:
        for picking in members:
            if picking.status in {InventoryPicking.Status.PARTIAL, InventoryPicking.Status.READY}:
                set_inventory_picking_done_quantities(picking.pk, actor)
        members = list(
            InventoryPicking.objects.filter(pk__in=[picking.pk for picking in members]).order_by("pk")
        )
    for picking in members:
        if picking.status in {InventoryPicking.Status.PARTIAL, InventoryPicking.Status.READY}:
            validate_inventory_picking(
                picking.pk,
                actor,
                create_backorder=options["create_backorder"],
                package_policy=options["package_policy"],
                route_policy=options["route_policy"],
            )
        elif picking.status != InventoryPicking.Status.DONE:
            raise ValidationError("Every member Picking must be Partially Available or Ready before Validate.")
    members = list(InventoryPicking.objects.filter(pk__in=[picking.pk for picking in members]))
    if any(picking.status != InventoryPicking.Status.DONE for picking in members):
        raise ValidationError("Validate did not complete every member Picking.")
    now = timezone.now()
    locked.status = InventoryPickingBatch.Status.DONE
    locked.completed_by = actor
    locked.completed_at = now
    locked.save(update_fields=["status", "completed_by", "completed_at", "updated_at"])
    locked._validation_result = {
        "validated_picking_ids": [picking.pk for picking in members],
        "wizard_options": options,
        "backorder_ids": list(
            InventoryPicking.objects.filter(backorder_of_id__in=[picking.pk for picking in members])
            .order_by("pk")
            .values_list("pk", flat=True)
        ) if options["create_backorder"] else [],
    }
    return locked


@transaction.atomic
def cancel_inventory_picking_batch(batch, actor):
    _require_operator(actor)
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(pk=getattr(batch, "pk", batch))
    if locked.status not in {
        InventoryPickingBatch.Status.DRAFT,
        InventoryPickingBatch.Status.CONFIRMED,
        InventoryPickingBatch.Status.READY,
        InventoryPickingBatch.Status.FAILED,
    }:
        raise ValidationError("This Picking Batch can no longer be cancelled.")
    locked.status = InventoryPickingBatch.Status.CANCELLED
    InventoryPickingScanMove.objects.filter(
        batch=locked,
        status=InventoryPickingScanMove.Status.OPEN,
    ).update(
        status=InventoryPickingScanMove.Status.CANCELLED,
        updated_at=timezone.now(),
    )
    locked.cancelled_by = actor
    locked.cancelled_at = timezone.now()
    locked.save(update_fields=["status", "cancelled_by", "cancelled_at", "updated_at"])
    return locked


def confirm_inventory_picking_batch_action(instance, actor):
    return confirm_inventory_picking_batch(instance.pk, actor)


def ready_inventory_picking_batch_action(instance, actor):
    return ready_inventory_picking_batch(instance.pk, actor)


def complete_inventory_picking_batch_action(instance, actor):
    return complete_inventory_picking_batch(instance.pk, actor)


def validate_inventory_picking_batch_action(instance, actor):
    return validate_inventory_picking_batch(instance.pk, actor)


@transaction.atomic
def queue_inventory_picking_batch_validation(
    batch,
    actor,
    *,
    wizard_options=None,
    client_request_id="",
):
    """Queue one idempotent background Validate job for a Batch Operation."""
    _require_operator(actor)
    options = normalize_inventory_picking_batch_wizard(wizard_options)
    locked = InventoryPickingBatch.objects.select_for_update(of=("self",)).get(pk=getattr(batch, "pk", batch))
    request_id = str(client_request_id or "").strip()[:128]
    if request_id:
        prior = (
            InventoryPickingValidationJob.objects.filter(batch=locked, client_request_id=request_id)
            .order_by("-pk")
            .first()
        )
        if prior:
            return prior
    active = (
        InventoryPickingValidationJob.objects.filter(
            batch=locked,
            status__in=(InventoryPickingValidationJob.Status.QUEUED, InventoryPickingValidationJob.Status.RUNNING),
        )
        .order_by("-pk")
        .first()
    )
    if active:
        return active
    if locked.status not in {InventoryPickingBatch.Status.READY, InventoryPickingBatch.Status.FAILED}:
        raise ValidationError("Only Ready or Failed Picking Batches can be queued for Validate.")
    task_id = uuid4().hex
    job = InventoryPickingValidationJob.objects.create(
        batch=locked,
        requested_by=actor,
        status=InventoryPickingValidationJob.Status.QUEUED,
        client_request_id=request_id,
        celery_task_id=task_id,
        wizard_options=options,
    )
    locked.status = InventoryPickingBatch.Status.VALIDATING
    locked.save(update_fields=["status", "updated_at"])
    from .tasks import validate_inventory_picking_batch_task

    transaction.on_commit(
        lambda job_id=job.pk, celery_id=task_id: validate_inventory_picking_batch_task.apply_async(
            args=[job_id],
            task_id=celery_id,
        )
    )
    return job


def queue_inventory_picking_batch_validation_action(instance, actor):
    queue_inventory_picking_batch_validation(instance, actor)
    instance.refresh_from_db()
    return instance


@transaction.atomic
def run_inventory_picking_batch_validation(job_id):
    """Worker body; failures are persisted as a Batch FAILED state."""
    job = (
        InventoryPickingValidationJob.objects.select_for_update()
        .select_related("batch", "requested_by")
        .get(pk=job_id)
    )
    if job.status == InventoryPickingValidationJob.Status.DONE:
        return job
    if job.status == InventoryPickingValidationJob.Status.CANCELLED:
        return job
    job.status = InventoryPickingValidationJob.Status.RUNNING
    job.attempt_count += 1
    job.started_at = job.started_at or timezone.now()
    job.save(update_fields=["status", "attempt_count", "started_at", "updated_at"])
    try:
        batch = validate_inventory_picking_batch(
            job.batch,
            job.requested_by,
            wizard_options=job.wizard_options,
        )
    except Exception as exc:
        now = timezone.now()
        job.status = InventoryPickingValidationJob.Status.FAILED
        job.error_message = str(exc)[:2000]
        job.finished_at = now
        job.save(update_fields=["status", "error_message", "finished_at", "updated_at"])
        InventoryPickingBatch.objects.filter(
            pk=job.batch_id,
            status=InventoryPickingBatch.Status.VALIDATING,
        ).update(status=InventoryPickingBatch.Status.FAILED, updated_at=now)
        return job
    now = timezone.now()
    job.status = InventoryPickingValidationJob.Status.DONE
    job.result = getattr(batch, "_validation_result", {})
    job.finished_at = now
    job.error_message = ""
    job.save(update_fields=["status", "result", "finished_at", "error_message", "updated_at"])
    return job


def cancel_inventory_picking_batch_action(instance, actor):
    return cancel_inventory_picking_batch(instance.pk, actor)
