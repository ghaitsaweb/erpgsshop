from html import escape, unescape

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.html import strip_tags
from django.views.decorators.http import require_GET
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from .access import can_hr_entity_action, scope_hr_queryset
from .models import RecruitmentOfferLetter


def _offer_letter_pdf_queryset(request):
    return scope_hr_queryset(
        request.user,
        "recruitment-offer-letters",
        RecruitmentOfferLetter.objects.select_related(
            "company",
            "application__candidate",
            "application__job_position",
        ),
    )


def _render_offer_letter_pdf(letter):
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "OfferLetterTitle",
        parent=styles["Title"],
        alignment=TA_LEFT,
        fontName="Helvetica-Bold",
        fontSize=16,
        leading=20,
        spaceAfter=8,
    )
    metadata_style = ParagraphStyle(
        "OfferLetterMetadata",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor="#64748B",
        spaceAfter=2,
    )
    body_style = ParagraphStyle(
        "OfferLetterBody",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=10,
        leading=15,
        spaceAfter=8,
    )
    body = unescape(strip_tags(letter.finalized_html_snapshot or ""))
    body_markup = escape(body).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br/>")
    story = [
        Paragraph("OFFERING LETTER", title_style),
        Paragraph(f"Company: {escape(letter.company.name)}", metadata_style),
        Paragraph(f"Candidate: {escape(letter.application.candidate.name)}", metadata_style),
        Paragraph(f"Position: {escape(letter.application.job_position.name)}", metadata_style),
        Paragraph(f"Reference: {escape(str(letter.number))}", metadata_style),
        Spacer(1, 8 * mm),
        Paragraph(body_markup or "&nbsp;", body_style),
    ]
    output = bytearray()
    from io import BytesIO

    stream = BytesIO()
    document = SimpleDocTemplate(
        stream,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"Offering Letter {letter.number}",
        author="ERP GSSHOP",
    )
    document.build(story)
    output.extend(stream.getvalue())
    return bytes(output)


@require_GET
@login_required
def offer_letter_pdf(request, pk):
    if not can_hr_entity_action(request.user, "recruitment-offer-letters", "view"):
        raise PermissionDenied("You do not have permission to print offering letters.")
    letter = get_object_or_404(
        _offer_letter_pdf_queryset(request),
        pk=pk,
        status__in={RecruitmentOfferLetter.Status.FINALIZED, RecruitmentOfferLetter.Status.SENT},
    )
    response = HttpResponse(_render_offer_letter_pdf(letter), content_type="application/pdf")
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    response["Content-Disposition"] = f'{disposition}; filename="offering-letter-{letter.number}.pdf"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def offer_letter_detail_context(_request, instance, _context):
    if instance.status not in {RecruitmentOfferLetter.Status.FINALIZED, RecruitmentOfferLetter.Status.SENT}:
        return {}
    return {
        "record_links": [
            {
                "label": "Download PDF",
                "url": reverse("recruitment_offer_letter_pdf", args=[instance.pk]) + "?download=1",
                "primary": False,
            }
        ]
    }
