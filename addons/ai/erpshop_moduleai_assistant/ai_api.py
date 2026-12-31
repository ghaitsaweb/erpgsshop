"""Small HMX-compatible AI API surface backed by the native GS AI runtime."""

import json
from functools import wraps

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from .models import AIHashyInteractionSignalOutbox, AssistantMessage, AssistantSession
from .services import AssistantProviderError, request_completion
from .views import APP_SLUG, _active_company, _configuration
from modules.apphub.models import ERPApp


def _json_body(request):
    if len(request.body or b"") > 64 * 1024:
        raise ValueError("Request data must be at most 64 KB.")
    try:
        payload = json.loads(request.body or b"{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Request data must be a JSON object.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Request data must be a JSON object.")
    return payload


def _api_access(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"status": False, "message": "Authentication required."}, status=401)
        if not ERPApp.objects.filter(slug=APP_SLUG, enabled=True).exists():
            return JsonResponse({"status": False, "message": "GashyAI is not enabled."}, status=404)
        try:
            _active_company(request)
        except PermissionError as exc:
            return JsonResponse({"status": False, "message": str(exc)}, status=400)
        return view(request, *args, **kwargs)

    return wrapped


@require_POST
@_api_access
def contextual_action(request):
    try:
        payload = _json_body(request)
        page_context = payload.get("page_context")
        widgets = payload.get("widgets") or (payload.get("analytics_context") or {}).get("widgets")
        if not isinstance(page_context, dict) or not page_context:
            return JsonResponse({"status": False, "message": "page_context is required", "code": "INVALID_PAGE_CONTEXT"}, status=400)
        if not isinstance(widgets, list) or not widgets or any(not isinstance(widget, dict) for widget in widgets):
            return JsonResponse({"status": False, "message": "widgets must contain object payloads", "code": "INVALID_WIDGETS"}, status=400)
        configuration = _configuration(_active_company(request))
        result = request_completion(
            configuration,
            [
                {"role": "system", "content": "Provide one concise, permission-aware ERP insight. Do not invent records or execute actions."},
                {"role": "user", "content": json.dumps({"page_context": page_context, "widgets": widgets, "filters": payload.get("filters") or {}}, ensure_ascii=False)[:50_000]},
            ],
            user_agent="ERP-GSSHOP-HMX-AI-Contextual-Action/1.0",
        )
        return JsonResponse({"status": True, "data": result, "message": result.get("content", "")})
    except (ValueError, AssistantProviderError) as exc:
        return JsonResponse({"status": False, "message": str(exc), "code": "CONTEXTUAL_ACTION_ERROR"}, status=400)


@require_POST
@_api_access
def hashy_interaction_signal(request):
    try:
        payload = _json_body(request)
        action = payload.get("action") or {}
        if not isinstance(action, dict):
            raise ValueError("action must be an object.")
        company_id = _active_company(request)
        session = None
        session_id = payload.get("session_id")
        if session_id:
            session = AssistantSession.objects.filter(pk=session_id, company_id=company_id, user=request.user).first()
            if session is None:
                raise ValueError("session_id is outside the active AI scope.")
        signal = AIHashyInteractionSignalOutbox.objects.create(
            company_id=company_id,
            actor=request.user,
            session=session,
            event_type=str(payload.get("event_type") or "contextual_suggestion_selected")[:64],
            payload={
                "page_context": payload.get("page_context") if isinstance(payload.get("page_context"), dict) else {},
                "action_type": str(action.get("action_type") or "")[:64],
                "label": str(action.get("label") or "")[:160],
                "assistant_message_id": str(payload.get("assistant_message_id") or "")[:64],
            },
        )
        return JsonResponse({"status": True, "ok": True, "created": True, "event_id": signal.event_id})
    except ValueError as exc:
        return JsonResponse({"status": False, "message": str(exc), "code": "INVALID_HASHY_INTERACTION_SIGNAL"}, status=400)
