"""Native POS realtime event publication and WebSocket payload helpers."""

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.utils import timezone

from .retail_models import POSRealtimeChange


def publish_pos_event(*, profile, model_name, record_identifier, operation, payload):
    """Persist an ordered change and best-effort publish it to connected POS clients."""
    if profile is None:
        return None
    with transaction.atomic():
        locked = type(profile).objects.select_for_update().get(pk=profile.pk)
        last = (
            POSRealtimeChange.objects.filter(profile_id=locked.pk)
            .order_by("-sequence")
            .values_list("sequence", flat=True)
            .first()
            or 0
        )
        change = POSRealtimeChange.objects.create(
            profile=locked,
            model_name=model_name,
            record_identifier=str(record_identifier),
            operation=operation,
            payload=payload or {},
            sequence=last + 1,
            published_at=timezone.now(),
        )
    event = {
        "type": "pos.change",
        "profile_id": locked.pk,
        "sequence": change.sequence,
        "model_name": model_name,
        "record_identifier": str(record_identifier),
        "operation": operation,
        "payload": payload or {},
    }
    try:
        channel_layer = get_channel_layer()
        async_to_sync(channel_layer.group_send)(f"pos_profile_{locked.pk}", event)
    except Exception:
        # The database feed remains authoritative when Redis/WebSocket is offline.
        pass
    return change
