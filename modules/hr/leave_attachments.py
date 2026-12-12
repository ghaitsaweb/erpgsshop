"""Protected download endpoint for employee Leave evidence."""

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET

from modules.organization.context import scope_queryset as scope_organization_queryset

from .access import can_hr_entity_action, scope_hr_queryset
from .models import LeaveRequest


@require_GET
@login_required
def leave_request_attachment(request, pk):
    entity = "leave-requests"
    if not request.user.has_perm("gsshop_hr.view_leaverequest") or not can_hr_entity_action(
        request.user, entity, "view"
    ):
        raise Http404("Attachment not found.")
    queryset = LeaveRequest.objects.only(
        "id", "employee_id", "attachment_name", "attachment_content_type", "attachment_content"
    )
    queryset = scope_hr_queryset(request.user, entity, queryset)
    queryset = scope_organization_queryset(queryset)
    leave_request = get_object_or_404(queryset, pk=pk)
    if not leave_request.attachment_name or not leave_request.attachment_content:
        raise Http404("Attachment not found.")
    response = HttpResponse(
        bytes(leave_request.attachment_content),
        content_type=leave_request.attachment_content_type or "application/octet-stream",
    )
    response["Content-Disposition"] = content_disposition_header(True, leave_request.attachment_name)
    response["X-Content-Type-Options"] = "nosniff"
    return response
