"""Public, company-scoped recruitment vacancy and application intake."""

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core.models import Company

from .models import Candidate, CandidateBlacklistEntry, JobPosition, RecruitmentApplication


class PublicJobApplicationForm(forms.Form):
    name = forms.CharField(max_length=160, label="Full name")
    email = forms.EmailField(max_length=254, label="Email")
    phone = forms.CharField(max_length=40, required=False, label="Phone")


def _public_company(company_code):
    return get_object_or_404(Company, code__iexact=company_code, active=True)


def _published_positions(company):
    today = timezone.localdate()
    return (
        JobPosition.objects.filter(
            company=company,
            active=True,
            recruitment_enabled=True,
            portal_slug__gt="",
            portal_published_at__lte=timezone.now(),
        )
        .filter(Q(portal_deadline__isnull=True) | Q(portal_deadline__gte=today))
        .select_related("department")
        .order_by("-portal_featured", "name", "pk")
    )


def _published_position(company, portal_slug):
    position = _published_positions(company).filter(portal_slug=portal_slug).first()
    if position is None:
        raise Http404("This vacancy is no longer published.")
    return position


@require_GET
def public_job_portal(request, company_code):
    company = _public_company(company_code)
    return render(
        request,
        "hr/public_jobs.html",
        {"company": company, "positions": _published_positions(company)},
    )


@require_GET
def public_job_detail(request, company_code, portal_slug):
    company = _public_company(company_code)
    position = _published_position(company, portal_slug)
    return render(
        request,
        "hr/public_job_detail.html",
        {"company": company, "position": position, "form": PublicJobApplicationForm()},
    )


@require_POST
def public_job_apply(request, company_code, portal_slug):
    company = _public_company(company_code)
    position = _published_position(company, portal_slug)
    form = PublicJobApplicationForm(request.POST)
    if not form.is_valid():
        return render(
            request,
            "hr/public_job_detail.html",
            {"company": company, "position": position, "form": form},
            status=400,
        )

    normalized_email = form.cleaned_data["email"].strip().casefold()
    with transaction.atomic():
        locked_position = (
            JobPosition.objects.select_for_update()
            .filter(pk=position.pk, company=company)
            .first()
        )
        if locked_position is None or not locked_position.is_portal_published:
            raise Http404("This vacancy is no longer published.")
        candidate = (
            Candidate.objects.select_for_update()
            .filter(company=company, email__iexact=normalized_email)
            .first()
        )
        if candidate is None:
            candidate = Candidate.objects.create(
                company=company,
                job_title=locked_position.name,
                name=form.cleaned_data["name"].strip(),
                email=normalized_email,
                phone=form.cleaned_data["phone"].strip(),
                source="job_portal",
            )
        elif not candidate.active:
            form.add_error(None, "This candidate profile is no longer active. Contact HR for assistance.")
            return render(
                request,
                "hr/public_job_detail.html",
                {"company": company, "position": locked_position, "form": form},
                status=400,
            )

        blacklisted = CandidateBlacklistEntry.objects.filter(
            company=company,
            candidate=candidate,
            status=CandidateBlacklistEntry.Status.ACTIVE,
        ).filter(Q(blacklisted_until__isnull=True) | Q(blacklisted_until__gte=timezone.localdate())).exists()
        if blacklisted:
            form.add_error(None, "This candidate cannot submit an application through the portal.")
            return render(
                request,
                "hr/public_job_detail.html",
                {"company": company, "position": locked_position, "form": form},
                status=400,
            )
        if RecruitmentApplication.objects.filter(
            company=company,
            candidate=candidate,
            job_position=locked_position,
            status__in=[
                RecruitmentApplication.Status.APPLIED,
                RecruitmentApplication.Status.SCREENING,
                RecruitmentApplication.Status.INTERVIEW,
                RecruitmentApplication.Status.OFFER,
            ],
        ).exists():
            form.add_error(None, "This candidate already has an active application for this vacancy.")
            return render(
                request,
                "hr/public_job_detail.html",
                {"company": company, "position": locked_position, "form": form},
                status=400,
            )
        application = RecruitmentApplication(
            company=company,
            candidate=candidate,
            job_position=locked_position,
            source="job_portal",
        )
        application.full_clean()
        application.save()

    messages.success(request, "Your application has been submitted.")
    return redirect(
        reverse(
            "public_job_application_success",
            kwargs={"company_code": company.code, "portal_slug": position.portal_slug},
        )
    )


@require_GET
def public_job_application_success(request, company_code, portal_slug):
    company = _public_company(company_code)
    position = _published_position(company, portal_slug)
    return render(request, "hr/public_job_success.html", {"company": company, "position": position})
