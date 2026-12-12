"""Forms for the managed Overtime workspace."""

from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from core.models import Employee

from .models import OvertimeRequest, OvertimeRequestLine


OVERTIME_LINE_LIMIT = 500


class OvertimeRequestForm(forms.ModelForm):
    employees = forms.ModelMultipleChoiceField(
        queryset=Employee.objects.none(),
        label="Employees",
        help_text="Every employee must use the same effective Overtime Rule for this period.",
    )

    class Meta:
        model = OvertimeRequest
        fields = [
            "employees",
            "overtime_type",
            "date_from",
            "date_to",
            "planned_start",
            "planned_end",
            "reason",
            "actual_reason",
        ]
        widgets = {
            "date_from": forms.DateInput(attrs={"type": "date"}),
            "date_to": forms.DateInput(attrs={"type": "date"}),
            "planned_start": forms.NumberInput(attrs={"min": "0", "max": "24", "step": "0.25"}),
            "planned_end": forms.NumberInput(attrs={"min": "0", "max": "24", "step": "0.25"}),
            "reason": forms.Textarea(attrs={"rows": 3}),
            "actual_reason": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employees"].queryset = Employee.objects.filter(status=Employee.Status.ACTIVE).order_by("name")
        if self.instance.pk:
            self.fields["employees"].initial = self.instance.employees.all()

    def clean(self):
        cleaned = super().clean()
        employees = list(cleaned.get("employees") or ())
        if employees:
            company_ids = {employee.company_id for employee in employees}
            if len(company_ids) != 1:
                self.add_error("employees", "All Employees must belong to the same Company.")
        if cleaned.get("overtime_type") == OvertimeRequest.OvertimeType.PLANNED:
            if cleaned.get("planned_start") is None:
                self.add_error("planned_start", "Planned Start is required for Planned Overtime.")
            if cleaned.get("planned_end") is None:
                self.add_error("planned_end", "Planned End is required for Planned Overtime.")
        return cleaned

    def save(self, commit=True):
        request = super().save(commit=False)
        employees = list(self.cleaned_data["employees"])
        if employees:
            request.employee = employees[0]
            request.company_id = employees[0].company_id
        if commit:
            request.save()
            self.save_m2m()
        return request


class OvertimeLineForm(forms.ModelForm):
    class Meta:
        model = OvertimeRequestLine
        fields = [
            "employee",
            "date",
            "day_type",
            "overtime_reason",
            "planned_start",
            "planned_end",
            "actual_start",
            "actual_end",
            "break_time",
        ]
        widgets = {
            "employee": forms.HiddenInput(),
            "date": forms.DateInput(attrs={"type": "date"}),
            "planned_start": forms.NumberInput(attrs={"min": "0", "max": "24", "step": "0.25"}),
            "planned_end": forms.NumberInput(attrs={"min": "0", "max": "24", "step": "0.25"}),
            "actual_start": forms.NumberInput(attrs={"min": "0", "max": "24", "step": "0.25"}),
            "actual_end": forms.NumberInput(attrs={"min": "0", "max": "24", "step": "0.25"}),
            "break_time": forms.NumberInput(attrs={"min": "0", "step": "0.25"}),
            "overtime_reason": forms.TextInput(),
        }


class BaseOvertimeLineFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        usable = [form for form in self.forms if form.cleaned_data and not form.cleaned_data.get("DELETE")]
        if not usable:
            raise forms.ValidationError("At least one Overtime period is required.")
        if len(usable) > OVERTIME_LINE_LIMIT:
            raise forms.ValidationError(f"A request supports at most {OVERTIME_LINE_LIMIT} periods.")


OvertimeLineFormSet = inlineformset_factory(
    OvertimeRequest,
    OvertimeRequestLine,
    form=OvertimeLineForm,
    formset=BaseOvertimeLineFormSet,
    extra=0,
    can_delete=True,
    max_num=OVERTIME_LINE_LIMIT,
    validate_max=True,
)


def configure_overtime_forms(form, formset, request, *, can_change):
    """Apply the HMX state-dependent edit contract to a fixed field set."""
    status = request.status
    header_editable = can_change and status == OvertimeRequest.Status.DRAFT
    for name, field in form.fields.items():
        field.disabled = not header_editable or name == "actual_reason"
    if can_change and status == OvertimeRequest.Status.APPROVED:
        form.fields["actual_reason"].disabled = False
    for line_form in formset.forms:
        editable = set()
        if can_change and status == OvertimeRequest.Status.DRAFT:
            editable = {
                "employee", "date", "day_type", "overtime_reason", "planned_start", "planned_end",
                "actual_start", "actual_end", "break_time",
            }
            if request.overtime_type == OvertimeRequest.OvertimeType.PLANNED:
                editable -= {"actual_start", "actual_end", "break_time"}
        elif can_change and status == OvertimeRequest.Status.APPROVED:
            editable = {"actual_start", "actual_end", "break_time"}
        for name, field in line_form.fields.items():
            field.disabled = name not in editable
        if "DELETE" in line_form.fields:
            line_form.fields["DELETE"].disabled = status != OvertimeRequest.Status.DRAFT or not can_change
