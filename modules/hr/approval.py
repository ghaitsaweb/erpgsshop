"""HR-owned Approval Workflow adapters for employment contracts."""

from django.urls import reverse

from modules.approval_workflow.adapters import register_approval_adapter

from .contracts import transition_employment_contract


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


def register_hr_approval_adapters():
    register_approval_adapter(
        "gsshop_hr.employmentcontract",
        submit=submit_contract_for_approval,
        lifecycle=apply_contract_approval_lifecycle,
        result=apply_contract_approval_result,
        company_id=contract_company_id,
        decision_url=contract_decision_url,
    )
