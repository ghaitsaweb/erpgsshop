from django.urls import reverse

from modules.approval_workflow.adapters import register_approval_adapter

from .ptkp_changes import (
    apply_ptkp_change_lifecycle,
    apply_ptkp_change_result,
    submit_ptkp_change,
)


def register_hr_indonesia_approval_adapters():
    register_approval_adapter(
        "gs_hr_id.ptkpchangestatus",
        submit=submit_ptkp_change,
        lifecycle=apply_ptkp_change_lifecycle,
        result=apply_ptkp_change_result,
        company_id=lambda change: change.company_id,
        decision_url=lambda change: reverse(
            "entity_edit",
            kwargs={"entity": "indonesia-ptkp-change-statuses", "pk": change.pk},
        ),
    )
