"""Transactional Asset Control workflows.

The services update the Asset Register through explicit custody/location
effects. They never import or post Finance Asset Accounting documents.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from addons.assets.gs_assets.models import Asset, AssetCustodyHistory

from .models import (
    AssetMissingHistory,
    AssetMovement,
    AssetPhysicalVerification,
    AssetPhysicalVerificationLine,
    AssetUsage,
    EmployeeAssetRequest,
    EmployeeAssetRequestLine,
    EmployeeAssetReturn,
)


def _set_status(instance, status, fields=("status", "updated_at")):
    instance.status = status
    instance.save(update_fields=list(fields))
    return instance


def _movement_lines(instance):
    lines = list(instance.lines.select_related("asset", "from_facility_area", "to_facility_area"))
    if not lines:
        raise ValidationError("Add at least one asset to the movement.")
    return lines


@transaction.atomic
def submit_asset_movement(movement, actor=None):
    if movement.status != AssetMovement.Status.DRAFT:
        raise ValidationError("Only draft movements can be submitted.")
    _movement_lines(movement)
    return _set_status(movement, AssetMovement.Status.WAITING_APPROVAL)


@transaction.atomic
def approve_asset_movement(movement, actor=None):
    if movement.status != AssetMovement.Status.WAITING_APPROVAL:
        raise ValidationError("Only movements waiting for approval can be approved.")
    return _set_status(movement, AssetMovement.Status.READY)


@transaction.atomic
def start_asset_movement(movement, actor=None):
    if movement.status != AssetMovement.Status.READY:
        raise ValidationError("Only ready movements can be started.")
    _movement_lines(movement)
    movement.status = AssetMovement.Status.IN_PROGRESS
    movement.start_date = timezone.localdate()
    movement.save(update_fields=["status", "start_date", "updated_at"])
    return movement


@transaction.atomic
def complete_asset_movement(movement, actor=None):
    if movement.status != AssetMovement.Status.IN_PROGRESS:
        raise ValidationError("Only in-progress movements can be completed.")
    lines = _movement_lines(movement)
    asset_ids = [line.asset_id for line in lines]
    assets = list(Asset.objects.select_for_update().filter(pk__in=asset_ids))
    assets_by_id = {asset.pk: asset for asset in assets}
    histories = []
    changed_at = timezone.now()
    for line in lines:
        asset = assets_by_id.get(line.asset_id)
        if asset is None:
            raise ValidationError("One or more movement assets no longer exist.")
        if asset.company_id != movement.company_id:
            raise ValidationError("Movement assets must belong to the movement company.")
        if asset.facility_area_id != line.from_facility_area_id:
            raise ValidationError(f"Asset {asset.code} is no longer in the movement source area.")
        histories.append(
            AssetCustodyHistory(
                asset=asset,
                previous_facility_area_id=asset.facility_area_id,
                new_facility_area_id=line.to_facility_area_id,
                effective_date=timezone.localdate(),
                source="asset_movement",
                reason=movement.reason,
            )
        )
        asset.facility_area_id = line.to_facility_area_id
        asset.updated_at = changed_at
    Asset.objects.bulk_update(assets, ["facility_area", "updated_at"], batch_size=500)
    AssetCustodyHistory.objects.bulk_create(histories, batch_size=500)
    movement.status = AssetMovement.Status.DONE
    movement.end_date = timezone.localdate()
    movement.save(update_fields=["status", "end_date", "updated_at"])
    return movement


@transaction.atomic
def cancel_asset_movement(movement, actor=None):
    if movement.status in {AssetMovement.Status.DONE, AssetMovement.Status.CANCELLED}:
        raise ValidationError("This movement is already closed.")
    return _set_status(movement, AssetMovement.Status.CANCELLED)


@transaction.atomic
def submit_asset_usage(usage, actor=None):
    if usage.status != AssetUsage.Status.DRAFT:
        raise ValidationError("Only draft usage records can be submitted.")
    usage.full_clean()
    return _set_status(usage, AssetUsage.Status.WAITING_APPROVAL)


@transaction.atomic
def approve_asset_usage(usage, actor=None):
    if usage.status != AssetUsage.Status.WAITING_APPROVAL:
        raise ValidationError("Only usage records waiting for approval can be approved.")
    return _set_status(usage, AssetUsage.Status.APPROVED)


@transaction.atomic
def complete_asset_usage(usage, actor=None):
    if usage.status not in {AssetUsage.Status.APPROVED, AssetUsage.Status.WAITING_APPROVAL}:
        raise ValidationError("Only approved usage records can be completed.")
    usage.full_clean()
    usage.status = AssetUsage.Status.DONE
    usage.end_date = usage.end_date or timezone.now()
    usage.save(update_fields=["status", "end_date", "updated_at"])
    return usage


@transaction.atomic
def cancel_asset_usage(usage, actor=None):
    if usage.status == AssetUsage.Status.DONE:
        raise ValidationError("Completed usage records cannot be cancelled.")
    return _set_status(usage, AssetUsage.Status.CANCELLED)


@transaction.atomic
def start_asset_verification(verification, actor=None):
    if verification.status != AssetPhysicalVerification.Status.DRAFT:
        raise ValidationError("Only draft physical verifications can be started.")
    if not verification.lines.exists():
        assets = Asset.objects.filter(company_id=verification.company_id, active=True)
        if verification.facility_area_id:
            assets = assets.filter(facility_area_id=verification.facility_area_id)
        lines = [
            AssetPhysicalVerificationLine(
                verification=verification,
                asset=asset,
                current_facility_area_id=asset.facility_area_id,
            )
            for asset in assets.only("pk", "facility_area_id").iterator(chunk_size=500)
        ]
        if lines:
            AssetPhysicalVerificationLine.objects.bulk_create(lines, batch_size=500)
    return _set_status(verification, AssetPhysicalVerification.Status.IN_PROGRESS)


@transaction.atomic
def validate_asset_verification(verification, actor=None):
    if verification.status != AssetPhysicalVerification.Status.IN_PROGRESS:
        raise ValidationError("Only in-progress physical verifications can be validated.")
    lines = list(verification.lines.select_related("asset"))
    if not lines:
        raise ValidationError("Add at least one asset to the physical verification.")
    missing = [line for line in lines if line.result == line.Result.MISSING]
    found = [line for line in lines if line.result == line.Result.FOUND]
    if any(line.result == line.Result.PENDING for line in lines):
        raise ValidationError("Every physical verification line must be Found or Missing.")
    asset_ids = [line.asset_id for line in lines]
    assets = list(Asset.objects.select_for_update().filter(pk__in=asset_ids))
    assets_by_id = {asset.pk: asset for asset in assets}
    histories = []
    changed_at = timezone.now()
    for line in lines:
        asset = assets_by_id.get(line.asset_id)
        if asset is None or asset.company_id != verification.company_id:
            raise ValidationError("Every verification asset must belong to the verification company.")
        if line.result == line.Result.MISSING:
            asset.active = False
        else:
            asset.active = True
            if line.found_facility_area_id:
                if line.found_facility_area.company_id != verification.company_id:
                    raise ValidationError("Found facility area must belong to the verification company.")
                if asset.facility_area_id != line.found_facility_area_id:
                    histories.append(
                        AssetCustodyHistory(
                            asset=asset,
                            previous_facility_area_id=asset.facility_area_id,
                            new_facility_area_id=line.found_facility_area_id,
                            effective_date=timezone.localdate(),
                            source="physical_verification",
                            reason=line.notes,
                        )
                    )
                    asset.facility_area_id = line.found_facility_area_id
        asset.updated_at = changed_at
    Asset.objects.bulk_update(assets, ["active", "facility_area", "updated_at"], batch_size=500)
    if histories:
        AssetCustodyHistory.objects.bulk_create(histories, batch_size=500)
    missing_ids = [line.asset_id for line in missing]
    if missing_ids:
        AssetMissingHistory.objects.bulk_create(
            [AssetMissingHistory(asset_id=asset_id, verification=verification, notes="Marked missing during physical verification.") for asset_id in missing_ids],
            batch_size=500,
        )
    verification.status = AssetPhysicalVerification.Status.VALIDATED
    verification.end_date = timezone.localdate()
    verification.save(update_fields=["status", "end_date", "updated_at"])
    return verification


@transaction.atomic
def cancel_asset_verification(verification, actor=None):
    if verification.status == AssetPhysicalVerification.Status.VALIDATED:
        raise ValidationError("Validated physical verifications cannot be cancelled.")
    return _set_status(verification, AssetPhysicalVerification.Status.CANCELLED)


@transaction.atomic
def submit_employee_asset_request(request, actor=None):
    if request.status != EmployeeAssetRequest.Status.DRAFT:
        raise ValidationError("Only draft asset requests can be submitted.")
    if not request.lines.exists():
        raise ValidationError("Add at least one asset to the request.")
    request.full_clean()
    request.lines.filter(state=EmployeeAssetRequestLine.State.DRAFT).update(
        state=EmployeeAssetRequestLine.State.PENDING,
        updated_at=timezone.now(),
    )
    return _set_status(request, EmployeeAssetRequest.Status.WAITING_APPROVAL)


@transaction.atomic
def approve_employee_asset_request(request, actor=None):
    if request.status != EmployeeAssetRequest.Status.WAITING_APPROVAL:
        raise ValidationError("Only requests waiting for approval can be approved.")
    return _set_status(request, EmployeeAssetRequest.Status.APPROVED)


@transaction.atomic
def reject_employee_asset_request(request, actor=None):
    if request.status != EmployeeAssetRequest.Status.WAITING_APPROVAL:
        raise ValidationError("Only requests waiting for approval can be rejected.")
    request.lines.update(state=EmployeeAssetRequestLine.State.CANCELLED, updated_at=timezone.now())
    return _set_status(request, EmployeeAssetRequest.Status.REJECTED)


@transaction.atomic
def handover_employee_asset_request(request, actor=None):
    if request.status != EmployeeAssetRequest.Status.APPROVED:
        raise ValidationError("Only approved requests can be handed over.")
    lines = list(request.lines.select_for_update().select_related("asset"))
    if not lines:
        raise ValidationError("Add at least one asset to the request.")
    assets = list(Asset.objects.select_for_update().filter(pk__in=[line.asset_id for line in lines]))
    assets_by_id = {asset.pk: asset for asset in assets}
    histories = []
    changed_at = timezone.now()
    for line in lines:
        asset = assets_by_id.get(line.asset_id)
        if asset is None or asset.company_id != request.company_id:
            raise ValidationError("Every requested asset must belong to the request company.")
        if asset.state != Asset.State.OPERATIONAL:
            raise ValidationError(f"Asset {asset.code} must be Operational before handover.")
        if asset.held_by_id and asset.held_by_id != request.requester_id:
            raise ValidationError(f"Asset {asset.code} is already held by another employee.")
        line.previous_pic_id = asset.pic_id
        line.previous_held_by_id = asset.held_by_id
        line.state = EmployeeAssetRequestLine.State.HANDED_OVER
        line.return_status = "not_returned"
        line.timestamp = timezone.now()
        asset.pic_id = request.requester_id
        asset.held_by_id = request.requester_id
        asset.updated_at = changed_at
        histories.append(
            AssetCustodyHistory(
                asset=asset,
                previous_pic_id=line.previous_pic_id,
                new_pic_id=request.requester_id,
                previous_held_by_id=line.previous_held_by_id,
                new_held_by_id=request.requester_id,
                effective_date=timezone.localdate(),
                source="employee_asset_handover",
                reason=request.purpose,
            )
        )
    EmployeeAssetRequestLine.objects.bulk_update(
        lines, ["previous_pic", "previous_held_by", "state", "return_status", "timestamp", "updated_at"], batch_size=500
    )
    Asset.objects.bulk_update(assets, ["pic", "held_by", "updated_at"], batch_size=500)
    AssetCustodyHistory.objects.bulk_create(histories, batch_size=500)
    request.status = EmployeeAssetRequest.Status.HANDED_OVER
    request.save(update_fields=["status", "updated_at"])
    return request


@transaction.atomic
def cancel_employee_asset_request(request, actor=None):
    if request.status in {EmployeeAssetRequest.Status.HANDED_OVER, EmployeeAssetRequest.Status.RETURNED}:
        raise ValidationError("A handed-over request cannot be cancelled; use Asset Return.")
    return _set_status(request, EmployeeAssetRequest.Status.CANCELLED)


@transaction.atomic
def submit_employee_asset_return(document, actor=None):
    if document.status != document.Status.DRAFT:
        raise ValidationError("Only draft asset returns can be submitted.")
    if not document.lines.exists():
        raise ValidationError("Add at least one asset to the return.")
    if document.request.status not in {
        EmployeeAssetRequest.Status.HANDED_OVER,
        EmployeeAssetRequest.Status.PARTIALLY_RETURNED,
    }:
        raise ValidationError("Only handed-over employee requests can be returned.")
    request_asset_ids = set(document.request.lines.values_list("asset_id", flat=True))
    if any(asset_id not in request_asset_ids for asset_id in document.lines.values_list("asset_id", flat=True)):
        raise ValidationError("Every return asset must belong to the source request.")
    return _set_status(document, document.Status.WAITING_APPROVAL)


@transaction.atomic
def confirm_employee_asset_return(document, actor=None):
    if document.status != document.Status.WAITING_APPROVAL:
        raise ValidationError("Only returns waiting for approval can be confirmed.")
    if document.employee_id != document.request.requester_id:
        raise ValidationError("Return employee must match the source asset request employee.")
    lines = list(document.lines.select_for_update().select_related("asset"))
    request_lines = {
        line.asset_id: line
        for line in document.request.lines.select_for_update()
    }
    assets = list(Asset.objects.select_for_update().filter(pk__in=[line.asset_id for line in lines]))
    assets_by_id = {asset.pk: asset for asset in assets}
    histories = []
    changed_at = timezone.now()
    for line in lines:
        request_line = request_lines.get(line.asset_id)
        asset = assets_by_id.get(line.asset_id)
        if request_line is None or request_line.state != EmployeeAssetRequestLine.State.HANDED_OVER:
            raise ValidationError(f"Asset {line.asset.code} is not pending return from this request.")
        if asset is None or asset.held_by_id not in {None, document.employee_id}:
            raise ValidationError(f"Asset {line.asset.code} is held by another employee.")
        asset.pic_id = request_line.previous_pic_id
        asset.held_by_id = request_line.previous_held_by_id
        if line.condition_in == "missing":
            asset.active = False
        asset.updated_at = changed_at
        request_line.state = EmployeeAssetRequestLine.State.RETURNED
        request_line.return_status = "returned"
        request_line.timestamp = timezone.now()
        histories.append(
            AssetCustodyHistory(
                asset=asset,
                previous_pic_id=document.employee_id,
                new_pic_id=asset.pic_id,
                previous_held_by_id=document.employee_id,
                new_held_by_id=asset.held_by_id,
                effective_date=timezone.localdate(),
                source="employee_asset_return",
                reason=line.reason,
            )
        )
    EmployeeAssetRequestLine.objects.bulk_update(list(request_lines.values()), ["state", "return_status", "timestamp", "updated_at"], batch_size=500)
    Asset.objects.bulk_update(assets, ["pic", "held_by", "active", "updated_at"], batch_size=500)
    AssetCustodyHistory.objects.bulk_create(histories, batch_size=500)
    remaining = document.request.lines.filter(state=EmployeeAssetRequestLine.State.HANDED_OVER).exists()
    document.request.status = (
        EmployeeAssetRequest.Status.PARTIALLY_RETURNED if remaining else EmployeeAssetRequest.Status.RETURNED
    )
    document.request.save(update_fields=["status", "updated_at"])
    document.status = document.Status.CONFIRMED
    document.actual_return_date = timezone.localdate()
    document.save(update_fields=["status", "actual_return_date", "updated_at"])
    return document


@transaction.atomic
def cancel_employee_asset_return(document, actor=None):
    if document.status == document.Status.CONFIRMED:
        raise ValidationError("A confirmed asset return cannot be cancelled.")
    return _set_status(document, document.Status.CANCELLED)
