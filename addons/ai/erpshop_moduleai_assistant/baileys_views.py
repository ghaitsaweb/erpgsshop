import hashlib
import hmac
import json
import logging
import os

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .baileys import (
    BaileysError,
    ensure_whatsapp_session,
    generate_hashy_sales_digest,
    ingest_baileys_gateway_event,
    refresh_session_status,
    request_pairing,
)
from .models import AIBaileysConversation, AIBaileysMessage, AIBaileysSalesDigest, AIBaileysSalesPerson
from .views import _active_company, _can_configure, assistant_access_required


logger = logging.getLogger(__name__)


def _scoped_sales_people(request):
    queryset = AIBaileysSalesPerson.objects.filter(company_id=_active_company(request), active=True).select_related("owner_user")
    if not request.user.is_superuser:
        queryset = queryset.filter(owner_user=request.user)
    return queryset.order_by("name", "pk")


def _scoped_conversation(request, conversation_id):
    queryset = AIBaileysConversation.objects.filter(company_id=_active_company(request)).select_related("sales_person", "customer", "latest_digest")
    if not request.user.is_superuser:
        queryset = queryset.filter(sales_person__owner_user=request.user)
    return get_object_or_404(queryset, pk=conversation_id)


@assistant_access_required
@require_GET
def baileys_home(request):
    company_id = _active_company(request)
    sales_people = _scoped_sales_people(request)
    conversations = AIBaileysConversation.objects.filter(company_id=company_id).select_related("sales_person", "customer", "latest_digest")
    if not request.user.is_superuser:
        conversations = conversations.filter(sales_person__owner_user=request.user)
    conversations = conversations.order_by("-last_message_at", "-pk")[:100]
    digests = AIBaileysSalesDigest.objects.filter(company_id=company_id).select_related("conversation", "customer").order_by("-created_at", "-pk")[:50]
    return render(
        request,
        "erpshop_moduleai_assistant/baileys.html",
        {
            "sales_people": sales_people,
            "conversations": conversations,
            "digests": digests,
            "can_configure": _can_configure(request.user),
            "counts": {
                "connected": AIBaileysSalesPerson.objects.filter(company_id=company_id, status=AIBaileysSalesPerson.Status.CONNECTED).count(),
                "ready": conversations.filter(digest_status=AIBaileysConversation.DigestStatus.READY).count(),
                "errors": conversations.filter(digest_status=AIBaileysConversation.DigestStatus.ERROR).count(),
            },
        },
    )


@require_POST
@assistant_access_required
def create_baileys_sales_person(request):
    if not _can_configure(request.user):
        messages.error(request, "Only an AI administrator can add a WhatsApp account.")
        return redirect("erpshop_moduleai_assistant:baileys_home")
    company_id = _active_company(request)
    name = request.POST.get("name", "").strip()[:160]
    if not name:
        messages.error(request, "Sales person name is required.")
    else:
        AIBaileysSalesPerson.objects.create(
            company_id=company_id,
            name=name,
            owner_user_id=request.POST.get("owner_user") or None,
            company_ref=request.POST.get("company_ref", "").strip()[:128],
        )
        messages.success(request, "WhatsApp sales account created.")
    return redirect("erpshop_moduleai_assistant:baileys_home")


@require_POST
@assistant_access_required
def baileys_pair(request, sales_person_id):
    if not _can_configure(request.user):
        return JsonResponse({"error": True, "message": "Not authorized."}, status=403)
    sales_person = get_object_or_404(AIBaileysSalesPerson, pk=sales_person_id, company_id=_active_company(request), active=True)
    try:
        response = request_pairing(sales_person)
    except BaileysError as exc:
        sales_person.status = AIBaileysSalesPerson.Status.ERROR
        sales_person.last_error = str(exc)[:1000]
        sales_person.save(update_fields=["status", "last_error", "updated_at"])
        return JsonResponse({"error": True, "message": str(exc)}, status=502)
    wizard = sales_person.qr_wizards.order_by("-pk").first()
    return JsonResponse(
        {
            "error": False,
            "data": response,
            "qr_code_data_uri": wizard.qr_code_data_uri if wizard else "",
            "pairing_instruction": wizard.pairing_instruction if wizard else "",
        }
    )


@require_POST
@assistant_access_required
def baileys_status(request, sales_person_id):
    sales_person = _scoped_sales_people(request).filter(pk=sales_person_id).first()
    if sales_person is None:
        return JsonResponse({"error": True, "message": "Not found."}, status=404)
    try:
        response = refresh_session_status(sales_person)
    except BaileysError as exc:
        sales_person.status = AIBaileysSalesPerson.Status.ERROR
        sales_person.last_error = str(exc)[:1000]
        sales_person.save(update_fields=["status", "last_error", "updated_at"])
        return JsonResponse({"error": True, "message": str(exc)}, status=502)
    return JsonResponse({"error": False, "data": response, "status": sales_person.status})


@require_POST
@assistant_access_required
def baileys_validate_customer(request, conversation_id):
    conversation = _scoped_conversation(request, conversation_id)
    normalized = conversation.normalize_phone(conversation.chat_phone_number or conversation.chat_ref)
    from .baileys import _customer_for_phone

    customer = _customer_for_phone(conversation.company, normalized)
    conversation.normalized_chat_phone_number = normalized
    conversation.customer = customer
    conversation.customer_validation_status = (
        AIBaileysConversation.CustomerValidationStatus.VALID_CUSTOMER
        if customer
        else AIBaileysConversation.CustomerValidationStatus.UNKNOWN_PHONE
        if not normalized
        else AIBaileysConversation.CustomerValidationStatus.NOT_CUSTOMER
    )
    conversation.digest_status = AIBaileysConversation.DigestStatus.READY if customer else AIBaileysConversation.DigestStatus.IGNORED
    conversation.save(update_fields=["normalized_chat_phone_number", "customer", "customer_validation_status", "digest_status", "updated_at"])
    return redirect("erpshop_moduleai_assistant:baileys_home")


@require_POST
@assistant_access_required
def baileys_generate_digest(request, conversation_id):
    conversation = _scoped_conversation(request, conversation_id)
    try:
        digest = generate_hashy_sales_digest(conversation.pk, login=request.user.get_username())
    except BaileysError as exc:
        messages.error(request, str(exc))
    else:
        if digest:
            messages.success(request, "Hashy sales digest generated.")
        else:
            messages.warning(request, "Conversation is not eligible for digest.")
    return redirect("erpshop_moduleai_assistant:baileys_home")


@assistant_access_required
@require_GET
def baileys_conversation_detail(request, conversation_id):
    conversation = _scoped_conversation(request, conversation_id)
    rows = conversation.messages.order_by("message_timestamp", "pk")[:500]
    return render(request, "erpshop_moduleai_assistant/baileys_conversation.html", {"conversation": conversation, "messages": rows})


def _machine_secret():
    return os.getenv("AI_BAILEYS_GATEWAY_SECRET") or os.getenv("BAILEYS_HMX_MACHINE_SECRET") or os.getenv("HMX_MACHINE_SECRET") or ""


def _machine_secret_version():
    return os.getenv("AI_BAILEYS_GATEWAY_SECRET_VERSION") or os.getenv("BAILEYS_HMX_SECRET_VERSION") or os.getenv("HMX_SECRET_VERSION") or "v1"


def _verify_callback(request, body):
    secret = _machine_secret()
    required = ("X-HM-Timestamp", "X-HM-Nonce", "X-HM-Secret-Version", "X-HM-Signature")
    if not secret or any(not request.headers.get(name) for name in required):
        return False
    if not hmac.compare_digest(request.headers.get("X-HM-Secret-Version", ""), _machine_secret_version()):
        return False
    timestamp = request.headers.get("X-HM-Timestamp", "")
    nonce = request.headers.get("X-HM-Nonce", "")
    canonical = "\n".join(["POST", request.get_full_path(), timestamp, nonce, hashlib.sha256(body).hexdigest()])
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, request.headers.get("X-HM-Signature", ""))


@csrf_exempt
@require_POST
def baileys_whatsapp_events(request):
    body = request.body or b""
    if not _verify_callback(request, body):
        return JsonResponse({"error": True, "message": "Invalid HMAC signature."}, status=401)
    try:
        payload = json.loads(body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": True, "message": "Invalid JSON callback payload."}, status=400)
    try:
        result = ingest_baileys_gateway_event(payload)
    except Exception as exc:
        logger.exception("Baileys callback ingest failed")
        return JsonResponse({"error": True, "message": "Unable to persist WhatsApp event."}, status=500)
    return JsonResponse({"error": False, "data": result})
