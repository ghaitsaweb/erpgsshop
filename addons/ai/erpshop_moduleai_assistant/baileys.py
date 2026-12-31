"""Baileys WhatsApp Sales parity layer for the GS AI module.

The gateway and Hashy credentials are intentionally environment-only.  This
module owns the local, company-scoped conversation projection and keeps the
machine callback separate from browser-facing AI sessions.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import time
import base64
from io import BytesIO
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Company, Contact

from .models import (
    AIBaileysConversation,
    AIBaileysMessage,
    AIBaileysPartner,
    AIBaileysSalesDigest,
    AIBaileysSalesPerson,
    AIBaileysTranscriptOutbox,
    AIBaileysWhatsAppQRWizard,
)


logger = logging.getLogger(__name__)
GATEWAY_DEFAULT_BASE_URL = "http://localhost:3002"
HASHY_SALES_DIGEST_PATH = "/api/erp/instance-digests/baileys-sales"
CALLBACK_PATH = "/api/integrations/whatsapp/events"
MAX_GATEWAY_RESPONSE_BYTES = 256 * 1024
GATEWAY_TIMEOUT = 30


class BaileysError(Exception):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(_NoRedirect)


def _env(*names, default=""):
    for name in names:
        value = os.getenv(name, "")
        if value:
            return value.strip()
    return default


def gateway_config():
    return {
        "base_url": _env("AI_BAILEYS_GATEWAY_BASE_URL", "BAILEYS_GATEWAY_BASE_URL", "GATEWAY_BASE_URL", default=GATEWAY_DEFAULT_BASE_URL).rstrip("/"),
        "secret": _env("AI_BAILEYS_GATEWAY_SECRET", "BAILEYS_HMX_MACHINE_SECRET", "HMX_MACHINE_SECRET"),
        "secret_version": _env("AI_BAILEYS_GATEWAY_SECRET_VERSION", "BAILEYS_HMX_SECRET_VERSION", "HMX_SECRET_VERSION", default="v1"),
    }


def _gateway_signature(secret, method, path_with_query, timestamp, nonce, body):
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = "\n".join([method.upper(), path_with_query, timestamp, nonce, body_hash])
    return "sha256=" + hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def _gateway_request(method, path, *, payload=None, accepted=(200, 201, 202, 409)):
    config = gateway_config()
    if not config["secret"]:
        raise BaileysError("Baileys gateway machine secret is not configured.")
    parsed = urlparse(config["base_url"])
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
        raise BaileysError("Baileys gateway base URL is invalid.")
    body = b"" if payload is None else json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    timestamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    nonce = secrets.token_hex(16)
    headers = {
        "Accept": "application/json",
        "X-HM-Timestamp": timestamp,
        "X-HM-Nonce": nonce,
        "X-HM-Secret-Version": config["secret_version"],
        "X-HM-Signature": _gateway_signature(config["secret"], method, path, timestamp, nonce, body),
    }
    if body:
        headers["Content-Type"] = "application/json"
    request = Request(urljoin(config["base_url"] + "/", path.lstrip("/")), data=body or None, method=method.upper(), headers=headers)
    try:
        with _OPENER.open(request, timeout=GATEWAY_TIMEOUT) as response:
            raw = response.read(MAX_GATEWAY_RESPONSE_BYTES + 1)
            status = response.status
    except HTTPError as exc:
        raw = exc.read(MAX_GATEWAY_RESPONSE_BYTES + 1)
        status = exc.code
    except (OSError, URLError) as exc:
        raise BaileysError("Baileys gateway is unavailable.") from exc
    if len(raw) > MAX_GATEWAY_RESPONSE_BYTES:
        raise BaileysError("Baileys gateway response exceeds the maximum size.")
    try:
        response_payload = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BaileysError("Baileys gateway returned invalid JSON.") from exc
    if status not in accepted:
        message = response_payload.get("message") if isinstance(response_payload, dict) else ""
        raise BaileysError(str(message or f"Baileys gateway HTTP {status}")[:500])
    if not isinstance(response_payload, dict):
        raise BaileysError("Baileys gateway response must be an object.")
    return response_payload


def _gateway_data(payload):
    value = payload.get("data") if isinstance(payload, dict) else None
    return value if isinstance(value, dict) else (payload if isinstance(payload, dict) else {})


def ensure_whatsapp_session(sales_person):
    if not sales_person.wa_session_id:
        sales_person.wa_session_id = f"gs_sales_user_{sales_person.owner_user_id or sales_person.pk}"
        sales_person.save(update_fields=["wa_session_id", "updated_at"])
    response = _gateway_request(
        "POST",
        "/v1/wa-sessions",
        payload={
            "wa_session_id": sales_person.wa_session_id,
            "company_ref": sales_person.company_ref or sales_person.company.code,
            "owner_user_ref": str(sales_person.owner_user_id or sales_person.pk),
        },
    )
    return response


def request_pairing(sales_person):
    ensure_whatsapp_session(sales_person)
    response = _gateway_request("POST", f"/v1/wa-sessions/{quote(sales_person.wa_session_id, safe='')}/pairing", accepted=(200, 202))
    sales_person.status = AIBaileysSalesPerson.Status.PAIRED
    sales_person.last_qr_requested_at = timezone.now()
    sales_person.last_error = ""
    sales_person.save(update_fields=["status", "last_qr_requested_at", "last_error", "updated_at"])
    if sales_person.owner_user_id:
        data = _gateway_data(response)
        qr = data.get("qr") if isinstance(data.get("qr"), dict) else {}
        qr_value = str(qr.get("value") or "")
        qr_uri = qr_value
        if qr_value:
            try:
                import qrcode

                image = qrcode.make(qr_value)
                stream = BytesIO()
                image.save(stream, format="PNG")
                qr_uri = "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
            except (ImportError, OSError, ValueError):
                qr_uri = qr_value
        AIBaileysWhatsAppQRWizard.objects.create(
            sales_person=sales_person,
            user=sales_person.owner_user,
            session_key=sales_person.wa_session_id,
            qr_code_data_uri=qr_uri,
            pairing_instruction="Scan this QR from WhatsApp > Linked devices > Link a device.",
            login_status=str(data.get("status") or "qr_ready"),
        )
    return response


def refresh_session_status(sales_person):
    ensure_whatsapp_session(sales_person)
    response = _gateway_request("GET", f"/v1/wa-sessions/{quote(sales_person.wa_session_id, safe='')}/status", accepted=(200,))
    data = _gateway_data(response)
    remote_status = str(data.get("status") or "").lower()
    status_map = {
        "connected": AIBaileysSalesPerson.Status.CONNECTED,
        "qr_ready": AIBaileysSalesPerson.Status.PAIRED,
        "pairing": AIBaileysSalesPerson.Status.PAIRED,
        "created": AIBaileysSalesPerson.Status.PAIRED,
        "disconnected": AIBaileysSalesPerson.Status.DISCONNECTED,
        "revoked": AIBaileysSalesPerson.Status.DISCONNECTED,
        "expired": AIBaileysSalesPerson.Status.DISCONNECTED,
        "error": AIBaileysSalesPerson.Status.ERROR,
    }
    old_status = sales_person.status
    sales_person.status = status_map.get(remote_status, old_status)
    sales_person.phone_number = str(data.get("phoneNumber") or data.get("phone_number") or sales_person.phone_number)
    sales_person.last_status_checked_at = timezone.now()
    if sales_person.status == AIBaileysSalesPerson.Status.CONNECTED and old_status != sales_person.status:
        sales_person.last_connected_at = timezone.now()
    if sales_person.status == AIBaileysSalesPerson.Status.DISCONNECTED and old_status != sales_person.status:
        sales_person.last_disconnected_at = timezone.now()
    sales_person.save(update_fields=["status", "phone_number", "last_status_checked_at", "last_connected_at", "last_disconnected_at", "updated_at"])
    return response


def _value(payload, camel_key, snake_key=None, default=None):
    if not isinstance(payload, dict):
        return default
    if payload.get(camel_key) is not None:
        return payload[camel_key]
    if snake_key and payload.get(snake_key) is not None:
        return payload[snake_key]
    return default


def _timestamp(value):
    if not value:
        return timezone.now()
    try:
        parsed = value if hasattr(value, "tzinfo") else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return timezone.now()
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, UTC)
    return parsed.astimezone(UTC)


def _message_type(value):
    value = str(value or "text").lower()
    if value in {choice for choice, _label in AIBaileysMessage.MessageType.choices}:
        return value
    if "image" in value:
        return AIBaileysMessage.MessageType.IMAGE
    if "document" in value:
        return AIBaileysMessage.MessageType.DOCUMENT
    if "audio" in value or "voice" in value:
        return AIBaileysMessage.MessageType.AUDIO
    return AIBaileysMessage.MessageType.OTHER


def _resolve_company(payload, wa_session_id):
    sales_person = AIBaileysSalesPerson.objects.select_related("company").filter(wa_session_id=wa_session_id, active=True).first()
    if sales_person:
        return sales_person.company, sales_person
    company_ref = str(_value(payload, "companyRef", "company_ref", "")).strip()
    if company_ref:
        company = Company.objects.filter(code=company_ref, active=True).first()
        if company is None and company_ref.isdigit():
            company = Company.objects.filter(pk=int(company_ref), active=True).first()
        if company:
            return company, AIBaileysSalesPerson.objects.filter(company=company, wa_session_id=wa_session_id, active=True).first()
    return None, None


def _customer_for_phone(company, normalized_phone):
    if not normalized_phone:
        return None
    contacts = Contact.objects.filter(
        company=company, active=True, contact_type__in=[Contact.ContactType.CUSTOMER, Contact.ContactType.BOTH]
    ).only("id", "phone")
    for contact in contacts.iterator():
        if AIBaileysPartner.normalize_mobile(contact.phone) == normalized_phone:
            AIBaileysPartner.objects.get_or_create(contact=contact, defaults={"mobile_number_normalized": normalized_phone})
            return contact
    return None


def _rebuild_conversation_projection(conversation):
    messages = list(conversation.messages.order_by("message_timestamp", "pk"))
    conversation.message_count = len(messages)
    conversation.incoming_count = sum(message.direction == AIBaileysMessage.Direction.INCOMING for message in messages)
    conversation.outgoing_count = sum(message.direction == AIBaileysMessage.Direction.OUTGOING for message in messages)
    conversation.last_message_at = messages[-1].message_timestamp if messages else None
    conversation.transcript_snapshot = "\n".join(
        f"[{message.direction}] {message.text or message.caption or f'[{message.message_type}]'}" for message in messages
    )
    conversation.save(update_fields=["message_count", "incoming_count", "outgoing_count", "last_message_at", "transcript_snapshot", "updated_at"])


@transaction.atomic
def ingest_baileys_gateway_event(payload):
    payload = dict(payload or {})
    wa_session_id = str(_value(payload, "waSessionId", "wa_session_id", "")).strip()
    chat_ref = str(_value(payload, "chatRef", "chat_ref", "")).strip()
    chat_phone = str(_value(payload, "chatPhoneNumber", "chat_phone_number", "") or _value(payload, "participantPhoneNumber", "participant_phone_number", "")).strip()
    normalized_phone = AIBaileysConversation.normalize_phone(chat_phone or chat_ref)
    if not chat_phone and normalized_phone:
        chat_phone = normalized_phone
    chat_ref = chat_ref or (f"{normalized_phone}@s.whatsapp.net" if normalized_phone else "")
    provider_message_id = str(_value(payload, "providerMessageId", "provider_message_id", "")).strip()
    idempotency_key = str(_value(payload, "idempotencyKey", "idempotency_key", "") or "").strip()
    if not idempotency_key and provider_message_id:
        idempotency_key = f"whatsapp:{wa_session_id or 'unknown'}:{provider_message_id}"
    company, sales_person = _resolve_company(payload, wa_session_id)
    if company is None:
        return {"conversation_id": False, "message_id": False, "created": False, "duplicate": False, "ignored": True, "reason": "no_sales_account"}
    customer = _customer_for_phone(company, normalized_phone)
    if customer is None:
        return {
            "conversation_id": False,
            "message_id": False,
            "created": False,
            "duplicate": False,
            "ignored": True,
            "reason": "unknown_phone" if not normalized_phone else "not_customer",
            "normalized_chat_phone_number": normalized_phone,
            "provider_message_id": provider_message_id,
            "idempotency_key": idempotency_key or None,
        }
    if idempotency_key:
        existing = AIBaileysMessage.objects.select_related("conversation").filter(idempotency_key=idempotency_key).first()
        if existing:
            conversation = existing.conversation
            if conversation.wa_session_id != wa_session_id or conversation.chat_ref != chat_ref:
                raise BaileysError("Conflicting event identity for idempotency key.")
            return {"conversation_id": conversation.pk, "message_id": existing.pk, "created": False, "duplicate": True, "ignored": False}
    conversation, _created = AIBaileysConversation.objects.get_or_create(
        company=company,
        wa_session_id=wa_session_id,
        chat_ref=chat_ref,
        defaults={
            "name": str(_value(payload, "chatDisplayName", "chat_display_name", "") or chat_ref or chat_phone)[:180],
            "hm_service_id": str(_value(payload, "hmServiceId", "hm_service_id", "") or "")[:128],
            "sales_person": sales_person,
            "chat_display_name": str(_value(payload, "chatDisplayName", "chat_display_name", ""))[:180],
            "chat_phone_number": chat_phone,
            "normalized_chat_phone_number": normalized_phone,
            "customer": customer,
            "customer_validation_status": AIBaileysConversation.CustomerValidationStatus.VALID_CUSTOMER,
            "digest_status": AIBaileysConversation.DigestStatus.READY,
            "raw_payload": payload,
        },
    )
    conversation.sales_person = sales_person or conversation.sales_person
    conversation.hm_service_id = str(_value(payload, "hmServiceId", "hm_service_id", conversation.hm_service_id) or "")[:128]
    conversation.customer = customer
    conversation.customer_validation_status = AIBaileysConversation.CustomerValidationStatus.VALID_CUSTOMER
    conversation.digest_status = AIBaileysConversation.DigestStatus.READY
    conversation.raw_payload = payload
    conversation.save(update_fields=["sales_person", "hm_service_id", "customer", "customer_validation_status", "digest_status", "raw_payload", "updated_at"])
    media = _value(payload, "media", default={}) or {}
    try:
        message = AIBaileysMessage.objects.create(
            conversation=conversation,
            direction=str(_value(payload, "direction", default=AIBaileysMessage.Direction.INCOMING) or AIBaileysMessage.Direction.INCOMING),
            message_type=_message_type(_value(payload, "messageType", "message_type")),
            text=str(_value(payload, "text", default="") or ""),
            caption=str(media.get("caption") or "") if isinstance(media, dict) else "",
            sender_phone=str(_value(payload, "participantPhoneNumber", "participant_phone_number", "") or ""),
            sender_name=str(_value(payload, "participantDisplayName", "participant_display_name", "") or ""),
            provider_message_id=provider_message_id,
            idempotency_key=idempotency_key,
            message_timestamp=_timestamp(_value(payload, "messageTimestamp", "message_timestamp")),
            raw_payload=payload,
            media_key=str(media.get("key") or "") if isinstance(media, dict) else "",
            media_url=str(media.get("url") or "") if isinstance(media, dict) else "",
            media=media if isinstance(media, dict) else {},
        )
    except IntegrityError:
        message = AIBaileysMessage.objects.get(idempotency_key=idempotency_key)
        return {"conversation_id": conversation.pk, "message_id": message.pk, "created": False, "duplicate": True, "ignored": False}
    AIBaileysTranscriptOutbox.enqueue(conversation.pk, message.pk)
    _rebuild_conversation_projection(conversation)
    return {"conversation_id": conversation.pk, "message_id": message.pk, "created": True, "duplicate": False, "ignored": False}


def _hashy_config():
    base = _env("ERPGSSHOP_HASHY_EMBED_BASE", "HASHY_EMBED_BASE", "HASHY_OS_BASE_URL").rstrip("/")
    secret = _env("ERPGSSHOP_HASHY_EVENT_SECRET", "ERPGSSHOP_HASHY_BRIDGE_EVENT_SECRET", "ERPGSSHOP_HASHY_BRIDGE_SECRET")
    instance_id = _env("ERPGSSHOP_HASHY_INSTANCE_ID", "ERPGSSHOP_HASHY_BRIDGE_INSTANCE_CODE")
    if not base or not secret or not instance_id:
        raise BaileysError("Hashy instance digest credentials are not configured.")
    return base, secret, instance_id


def _hashy_sign(secret, timestamp, nonce, body):
    message = f"{timestamp}.{nonce}.".encode("utf-8") + body
    return "sha256=" + hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def generate_hashy_sales_digest(conversation_id, *, login):
    conversation = AIBaileysConversation.objects.select_related("company", "sales_person", "customer").get(pk=conversation_id)
    if conversation.customer_validation_status != AIBaileysConversation.CustomerValidationStatus.VALID_CUSTOMER or not conversation.customer_id:
        conversation.digest_status = AIBaileysConversation.DigestStatus.IGNORED
        conversation.save(update_fields=["digest_status", "updated_at"])
        return None
    if not conversation.messages.exists():
        conversation.digest_status = AIBaileysConversation.DigestStatus.ERROR
        conversation.last_digest_error = "Conversation has no messages."
        conversation.save(update_fields=["digest_status", "last_digest_error", "updated_at"])
        return None
    conversation.digest_status = AIBaileysConversation.DigestStatus.PROCESSING
    conversation.save(update_fields=["digest_status", "updated_at"])
    base, secret, instance_id = _hashy_config()
    body = json.dumps({"login": str(login or "").strip(), "conversation_id": int(conversation.pk)}, separators=(",", ":"), sort_keys=True).encode()
    timestamp = str(int(time.time()))
    nonce = secrets.token_hex(8)
    headers = {
        "Content-Type": "application/json",
        "X-HM-Instance": instance_id,
        "X-HM-Timestamp": timestamp,
        "X-HM-Nonce": nonce,
        "X-HM-Signature": _hashy_sign(secret, timestamp, nonce, body),
    }
    request = Request(base + HASHY_SALES_DIGEST_PATH, data=body, method="POST", headers=headers)
    try:
        with _OPENER.open(request, timeout=45) as response:
            raw = response.read(512 * 1024 + 1)
            status = response.status
    except (OSError, URLError) as exc:
        conversation.digest_status = AIBaileysConversation.DigestStatus.ERROR
        conversation.last_digest_error = "Hashy digest service is unavailable."
        conversation.save(update_fields=["digest_status", "last_digest_error", "updated_at"])
        raise BaileysError("Hashy sales digest request failed.") from exc
    try:
        result = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BaileysError("Hashy sales digest returned invalid JSON.") from exc
    if status != 200 or not isinstance(result, dict) or not result.get("summary"):
        message = result.get("error") if isinstance(result, dict) else ""
        conversation.digest_status = AIBaileysConversation.DigestStatus.ERROR
        conversation.last_digest_error = str(message or f"Hashy HTTP {status}")[:1000]
        conversation.save(update_fields=["digest_status", "last_digest_error", "updated_at"])
        raise BaileysError(conversation.last_digest_error)
    digest = AIBaileysSalesDigest.objects.create(
        company=conversation.company,
        conversation=conversation,
        sales_person=conversation.sales_person,
        customer=conversation.customer,
        status=AIBaileysSalesDigest.Status.SENT,
        name=f"Baileys digest · {conversation}",
        summary=str(result.get("summary") or ""),
        customer_intent=str(result.get("customer_intent") or ""),
        sentiment=str(result.get("sentiment") or ""),
        buying_signals=result.get("buying_signals") or [],
        objections=result.get("objections") or [],
        recommended_follow_up=str(result.get("recommended_follow_up") or ""),
        next_action=str(result.get("next_action") or ""),
        urgency=str(result.get("urgency") or ""),
        confidence_score=float(result.get("confidence_score") or 0),
        evidence=result.get("evidence") or [],
        message_count=conversation.message_count,
        hashy_request_id=str(result.get("request_id") or result.get("id") or ""),
        digest_payload=result,
        hashy_response=result,
    )
    conversation.latest_digest = digest
    conversation.digest_status = AIBaileysConversation.DigestStatus.GENERATED
    conversation.last_digest_at = timezone.now()
    conversation.last_digest_error = ""
    conversation.save(update_fields=["latest_digest", "digest_status", "last_digest_at", "last_digest_error", "updated_at"])
    return digest


def project_transcript_outbox(*, limit=50):
    rows = list(AIBaileysTranscriptOutbox.objects.filter(state=AIBaileysTranscriptOutbox.State.PENDING, next_attempt_at__lte=timezone.now()).select_related("conversation").order_by("id")[:limit])
    processed = 0
    for row in rows:
        try:
            row.claim()
            _rebuild_conversation_projection(row.conversation)
            row.mark_done()
            processed += 1
        except Exception as exc:  # keep one broken projection from blocking the queue
            logger.exception("Baileys transcript projection failed for outbox %s", row.pk)
            row.mark_failed(exc)
    return processed


def queue_due_baileys_digests(*, limit=20):
    rows = list(
        AIBaileysConversation.objects.filter(
            digest_status=AIBaileysConversation.DigestStatus.READY,
            customer_validation_status=AIBaileysConversation.CustomerValidationStatus.VALID_CUSTOMER,
            message_count__gt=0,
        ).select_related("sales_person").order_by("last_message_at", "pk")[:limit]
    )
    for row in rows:
        row.digest_status = AIBaileysConversation.DigestStatus.QUEUED
        row.save(update_fields=["digest_status", "updated_at"])
    return rows


def process_due_baileys_digests(*, limit=20):
    rows = list(
        AIBaileysConversation.objects.filter(digest_status=AIBaileysConversation.DigestStatus.QUEUED)
        .select_related("sales_person__owner_user")
        .order_by("last_message_at", "pk")[:limit]
    )
    results = []
    for row in rows:
        login = getattr(row.sales_person.owner_user, "username", "") if row.sales_person else ""
        try:
            digest = generate_hashy_sales_digest(row.pk, login=login)
            results.append({"conversation_id": row.pk, "status": "generated" if digest else "ignored"})
        except Exception as exc:
            row.digest_status = AIBaileysConversation.DigestStatus.ERROR
            row.last_digest_error = str(exc)[:1000]
            row.save(update_fields=["digest_status", "last_digest_error", "updated_at"])
            results.append({"conversation_id": row.pk, "status": "error"})
    return results
