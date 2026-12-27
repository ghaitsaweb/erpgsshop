"""HR-owned adapters that connect domain transitions to Approval Workflow."""

from types import SimpleNamespace

from django.urls import reverse

from modules.approval_workflow.adapters import register_approval_adapter

from .contracts import transition_employment_contract
from .leave_allocation_requests import transition_leave_allocation_request
from .leave_requests import transition_leave_request
from .payroll_workflow import transition_payroll_run
from .recruitment import transition_manpower_plan, transition_manpower_requisition


def submit_contract_for_approval(contract, actor):
    return transition_employment_contract(contract, "submit", actor)


def apply_contract_approval_lifecycle(contract, action, actor, reason=""):
    del reason
    return transition_employment_contract(contract, action, actor)


def apply_contract_approval_result(contract, action, actor, reason=""):
    del reason
    domain_action = "activate" if action == "approve" else "reject"
    return transition_employment_contract(contract, domain_action, actor)


def contract_company_id(contract):
    return contract.employee.company_id


def contract_decision_url(contract):
    return reverse("entity_edit", kwargs={"entity": "contracts", "pk": contract.pk})


def _payroll_run_submit(run, actor):
    return transition_payroll_run(run, "submit", actor)


def _payroll_run_lifecycle(run, action, actor, reason=""):
    request = SimpleNamespace(POST={"reason": reason}) if reason else None
    return transition_payroll_run(run, action, actor, request=request)


def _payroll_run_result(run, action, actor, reason=""):
    return _payroll_run_lifecycle(run, action, actor, reason=reason)


def _payroll_run_decision_url(run):
    return reverse("entity_edit", kwargs={"entity": "payroll-runs", "pk": run.pk})


def _payroll_run_is_legacy_pending(run):
    return run.status == run.Status.SUBMITTED and run.approval_status == "pending"


def _manpower_requisition_submit(requisition, actor):
    return transition_manpower_requisition(requisition, "submit", actor)


def _manpower_requisition_lifecycle(requisition, action, actor, reason=""):
    return transition_manpower_requisition(requisition, action, actor, reason=reason)


def _manpower_requisition_result(requisition, action, actor, reason=""):
    return transition_manpower_requisition(requisition, action, actor, reason=reason)


def _manpower_plan_submit(plan, actor):
    return transition_manpower_plan(plan, "submit", actor)


def _manpower_plan_lifecycle(plan, action, actor, reason=""):
    return transition_manpower_plan(plan, action, actor, reason=reason)


def _manpower_plan_result(plan, action, actor, reason=""):
    return transition_manpower_plan(plan, action, actor, reason=reason)


def _apply_leave_transition(request, action, actor, transition, reason=""):
    updated = transition(request, action, actor, reason=reason)
    details = dict(getattr(updated, "_workflow_audit_details", {}) or {})
    if reason:
        details.setdefault("reason", reason)
    request._workflow_audit_details = details
    return updated


def _leave_request_submit(request, actor):
    return _apply_leave_transition(
        request,
        "submit",
        actor,
        transition_leave_request,
    )


def _leave_request_lifecycle(request, action, actor, reason=""):
    return _apply_leave_transition(
        request,
        action,
        actor,
        transition_leave_request,
        reason=reason,
    )


def _leave_request_result(request, action, actor, reason=""):
    return _apply_leave_transition(
        request,
        action,
        actor,
        transition_leave_request,
        reason=reason,
    )


def _leave_allocation_request_submit(request, actor):
    return _apply_leave_allocation_transition(request, "submit", actor)


def _leave_allocation_request_lifecycle(request, action, actor, reason=""):
    return _apply_leave_allocation_transition(
        request,
        action,
        actor,
        reason=reason,
    )


def _leave_allocation_request_result(request, action, actor, reason=""):
    return _apply_leave_allocation_transition(
        request,
        action,
        actor,
        reason=reason,
    )


def _apply_leave_allocation_transition(request, action, actor, *, reason=""):
    updated = transition_leave_allocation_request(
        request,
        action,
        actor,
        decision_note=reason,
    )
    details = {"days": str(updated.days)}
    if reason:
        details["reason"] = reason
    request._workflow_audit_details = details
    return updated


def register_hr_approval_adapters():
    register_approval_adapter(
        "gsshop_hr.employmentcontract",
        submit=submit_contract_for_approval,
        lifecycle=apply_contract_approval_lifecycle,
        result=apply_contract_approval_result,
        company_id=contract_company_id,
        decision_url=contract_decision_url,
    )
    register_approval_adapter(
        "gsshop_hr.leaverequest",
        submit=_leave_request_submit,
        lifecycle=_leave_request_lifecycle,
        result=_leave_request_result,
        company_id=lambda request: request.employee.company_id,
        decision_url=lambda request: reverse("entity_edit", kwargs={"entity": "leave-requests", "pk": request.pk}),
    )
    register_approval_adapter(
        "gsshop_hr.leaveallocationrequest",
        submit=_leave_allocation_request_submit,
        lifecycle=_leave_allocation_request_lifecycle,
        result=_leave_allocation_request_result,
        company_id=lambda request: request.employee.company_id,
        decision_url=lambda request: reverse(
            "entity_edit", kwargs={"entity": "leave-allocation-requests", "pk": request.pk}
        ),
    )
    register_approval_adapter(
        "gsshop_hr.payrollrun",
        submit=_payroll_run_submit,
        lifecycle=_payroll_run_lifecycle,
        result=_payroll_run_result,
        company_id=lambda run: run.company_id,
        decision_url=_payroll_run_decision_url,
        legacy_pending=_payroll_run_is_legacy_pending,
    )
    register_approval_adapter(
        "gsshop_hr.manpowerrequisition",
        submit=_manpower_requisition_submit,
        lifecycle=_manpower_requisition_lifecycle,
        result=_manpower_requisition_result,
        company_id=lambda requisition: requisition.company_id,
        decision_url=lambda requisition: reverse(
            "entity_edit", kwargs={"entity": "manpower-requisitions", "pk": requisition.pk}
        ),
    )
    register_approval_adapter(
        "gsshop_hr.manpowerplan",
        submit=_manpower_plan_submit,
        lifecycle=_manpower_plan_lifecycle,
        result=_manpower_plan_result,
        company_id=lambda plan: plan.company_id,
        decision_url=lambda plan: reverse(
            "entity_edit", kwargs={"entity": "manpower-plans", "pk": plan.pk}
        ),
    )
