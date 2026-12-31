"""Authentication boundary for Inventory mobile APIs."""

from functools import wraps

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt, csrf_protect

from .models import InventoryScannerDevice


def inventory_api_auth_required(view):
    """Accept a normal session or a scoped Inventory scanner bearer token.

    Device-token requests do not have a browser session and are deliberately
    CSRF-exempt because the bearer token is the credential. Session requests
    still pass through Django's CSRF protection inside this wrapper.
    """

    protected_session_view = csrf_protect(view)

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        authorization = (request.headers.get("Authorization") or "").strip()
        if authorization.lower().startswith("bearer "):
            device = InventoryScannerDevice.authenticate_token(authorization[7:].strip())
            if device is None:
                return JsonResponse(
                    {
                        "status": "error",
                        "message": "Inventory scanner token is invalid or inactive.",
                    },
                    status=401,
                )
            request.inventory_device = device
            request.inventory_actor = device.operator
            return view(request, *args, **kwargs)

        if getattr(request.user, "is_authenticated", False):
            request.inventory_actor = request.user
            return protected_session_view(request, *args, **kwargs)

        return JsonResponse(
            {"status": "error", "message": "Inventory API authentication is required."},
            status=401,
        )

    return csrf_exempt(wrapped)


def inventory_api_actor(request):
    return getattr(request, "inventory_actor", None) or request.user

