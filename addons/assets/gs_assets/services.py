"""Asset Register lifecycle services.

Accounting posting and maintenance work orders remain in their own domains.
"""

from io import BytesIO
from uuid import uuid4

from django.core.files.base import ContentFile
from django.db import transaction

from .models import Asset


def regenerate_asset_identifiers(asset, actor=None):
    """Keep a stable QR token and regenerate its QR image when available."""
    asset.qr_token = asset.qr_token or str(uuid4())
    try:
        import qrcode

        image = qrcode.make(asset.qr_token)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        asset.qr_code.save(
            f"asset_{asset.code}_qr.png",
            ContentFile(buffer.getvalue()),
            save=False,
        )
    except (ImportError, OSError, ValueError):
        # The token remains usable even when optional image generation is not
        # available in a minimal worker environment.
        pass
    asset.save(update_fields=["qr_token", "qr_code", "updated_at"])
    return asset


def confirm_asset(asset, actor=None):
    asset = asset.transition_state(Asset.State.OPERATIONAL, actor=actor, source="asset_confirm")
    return regenerate_asset_identifiers(asset, actor)


def cancel_asset(asset, actor=None):
    return asset.transition_state(Asset.State.CANCELLED, actor=actor, source="asset_cancel")


def reset_asset_to_draft(asset, actor=None):
    return asset.transition_state(Asset.State.DRAFT, actor=actor, source="asset_reset_draft")


def set_asset_breakdown(asset, actor=None):
    return asset.transition_state(Asset.State.BREAKDOWN, actor=actor, source="maintenance_breakdown")


def set_asset_maintenance(asset, actor=None):
    return asset.transition_state(Asset.State.MAINTENANCE, actor=actor, source="maintenance_start")


def set_asset_operational(asset, actor=None):
    return asset.transition_state(Asset.State.OPERATIONAL, actor=actor, source="maintenance_complete")


