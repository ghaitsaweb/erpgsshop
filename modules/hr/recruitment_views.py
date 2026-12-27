from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .access import can_hr_entity_action, scope_hr_queryset
from .models import Candidate
from .recruitment import execute_candidate_merge, prepare_candidate_merge


class CandidateMergeForm(forms.Form):
    secondary_candidate = forms.ModelChoiceField(
        queryset=Candidate.objects.none(),
        label="Candidate to merge into primary",
        empty_label="Select a duplicate candidate",
    )
    reason = forms.CharField(
        label="Merge reason",
        min_length=12,
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 4}),
    )


def _candidate_merge_queryset(request, company_id, primary_id):
    return (
        scope_hr_queryset(request.user, "candidates", Candidate.objects.select_related("company"))
        .filter(company_id=company_id, active=True)
        .exclude(pk=primary_id)
        .order_by("name", "pk")
    )


@login_required
@require_http_methods(["GET", "POST"])
def candidate_merge(request, pk):
    if not can_hr_entity_action(request.user, "candidates", "change"):
        return redirect("dashboard")
    visible_candidates = scope_hr_queryset(
        request.user, "candidates", Candidate.objects.select_related("company", "merged_into")
    )
    primary = get_object_or_404(visible_candidates, pk=pk, active=True, merged_into__isnull=True)
    candidate_queryset = _candidate_merge_queryset(request, primary.company_id, primary.pk)
    form = CandidateMergeForm(request.POST or None)
    form.fields["secondary_candidate"].queryset = candidate_queryset

    selected_secondary = None
    preview = None
    if request.method == "GET":
        selected_id = request.GET.get("secondary_candidate", "").strip()
        if selected_id.isdecimal():
            selected_secondary = candidate_queryset.filter(pk=int(selected_id)).first()
            if selected_secondary:
                form.initial = {"secondary_candidate": selected_secondary.pk}
                try:
                    preview = prepare_candidate_merge(primary, selected_secondary, request.user)
                except ValidationError as exc:
                    form.add_error(None, "; ".join(exc.messages))
    elif form.is_valid():
        selected_secondary = form.cleaned_data["secondary_candidate"]
        try:
            execute_candidate_merge(
                primary,
                selected_secondary,
                request.user,
                form.cleaned_data["reason"],
            )
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
        else:
            return redirect("entity_edit", entity="candidates", pk=primary.pk)

    return render(
        request,
        "hr/candidate_merge.html",
        {
            "primary": primary,
            "form": form,
            "preview": preview,
            "selected_secondary": selected_secondary,
        },
    )


def candidate_detail_context(_request, instance, _context):
    if not instance.pk or not instance.active or instance.merged_into_id:
        return {}
    return {
        "record_links": [
            {
                "label": "Merge Candidate",
                "url": reverse("candidate_merge", args=[instance.pk]),
                "primary": False,
            }
        ]
    }
