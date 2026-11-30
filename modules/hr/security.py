"""Idempotent role and model-permission setup for GSSHOP HR."""

from django.contrib.auth.models import Group, Permission

from .access import (
    CAREER_ADMIN,
    CAREER_MANAGER,
    CAREER_SUPERVISOR,
    CAREER_USER,
    FINANCE_MANAGER,
    HR_ADMINISTRATOR,
    HR_MANAGER,
    HR_SUPER_USER,
    HR_SUPERVISOR,
    HR_USER,
    PAYROLL_ADMIN,
)


SELF_SERVICE_VIEW_MODELS = {
    "employee",
    "rawattendance",
    "attendance",
    "employmentcontract",
    "leaverequest",
    "overtimerequest",
    "payslip",
    "employeechangerequest",
    "employeechangerequestline",
    "employeechangerequesthistory",
    "employeechangerelationhistory",
    "employeeaddresschange",
    "employeeemergencycontactchange",
    "employeebankaccountchange",
    "employeedependentchange",
    "employeeeducationchange",
    "employeeemergencycontact",
    "employeebankaccount",
    "employeedependent",
    "employeeeducation",
    "employeedocument",
    "employeedisciplinary",
    "employeedisciplinaryhistory",
    "employeeonboarding",
    "employeeoffboarding",
    "employeelifecycletask",
    "leaveallocation",
    "travelrequest",
    "cashadvance",
    "careertransitionrequest",
    "compensationbenefit",
    "expenseclaim",
    "loan",
    "trainingprogram",
    "trainingcourse",
    "trainingtrainer",
    "trainingconduct",
    "trainingconductschedule",
    "trainingconductparticipant",
    "employeeaddress",
    "employeerelation",
    "scheduleexchange",
    "attendancechangerequest",
    "attendancechangerequestline",
    "livetrackingsession",
    "leaveopeningbalance",
    "leavemovement",
    "leavebucket",
    "leavebucketconsumption",
    "leaveencashment",
    "leaveencashmentbucket",
    "employeeloanrequest",
    "loaninstallment",
    "loanrepayment",
    "trainingrequest",
    "trainingprogress",
    "employeeidcard",
    "multiplejobassignment",
    "employeedocumenthistory",
    "employeeloanoffer",
    "facerecognitionprofile",
    "attendancecalculation",
    "attendancestatusline",
}
SELF_SERVICE_REQUEST_MODELS = {
    "rawattendance",
    "leaverequest",
    "overtimerequest",
    "employeechangerequest",
    "employeechangerequestline",
    "employeeaddresschange",
    "employeeemergencycontactchange",
    "employeebankaccountchange",
    "employeedependentchange",
    "employeeeducationchange",
    "employeedocument",
    "travelrequest",
    "cashadvance",
    "careertransitionrequest",
    "expenseclaim",
    "scheduleexchange",
    "attendancechangerequest",
    "attendancechangerequestline",
    "leaveencashment",
    "employeeloanrequest",
    "trainingrequest",
}
SELF_SERVICE_CHANGE_ONLY_MODELS = {"employeelifecycletask"}
PAYROLL_MODELS = {
    "employee",
    "employmentcontract",
    "contracttype",
    "contractallowance",
    "contractovertimecomponent",
    "contractattachment",
    "contractlettertemplate",
    "contractletter",
    "payslip",
    "payrollperiod",
    "salarycomponent",
    "payrollvariable",
    "salarypackage",
    "payrollreporttemplate",
    "payrollrun",
    "payrollrunchecklistitem",
    "payrollrunpreviewline",
    "compensationbenefit",
    "compensationbenefitline",
    "contractallowancehistory",
    "payrolldisbursement",
    "payrolldisbursementline",
    "payrollaccountingevent",
}
FINANCE_MODELS = {
    "employee",
    "loan",
    "expenseclaim",
    "cashadvance",
    "loantype",
    "loanpolicy",
    "employeeloanrequest",
    "loaninstallment",
    "loanrepayment",
    "loaneligibilityassignment",
    "expenseproduct",
    "advancecycle",
    "expensecycle",
    "advancelimitconsumption",
    "expenselimitconsumption",
    "employeeloanoffer",
    "expenseproductcategory",
}
CAREER_MODELS = {
    "employee",
    "careertransitionrequest",
    "careertransitiontype",
    "careertransitionletter",
    "careertransitionchangehistory",
}


def _permissions(models, actions):
    codenames = {f"{action}_{model}" for model in models for action in actions}
    return Permission.objects.filter(
        content_type__app_label__in={"core", "gsshop_hr", "finance"},
        codename__in=codenames,
    )


def ensure_hr_roles(**_kwargs):
    all_hr_permissions = Permission.objects.filter(content_type__app_label__in={"core", "gsshop_hr"}) | _permissions(
        FINANCE_MODELS,
        {"view", "add", "change", "delete"},
    )
    self_service_permissions = _permissions(SELF_SERVICE_VIEW_MODELS, {"view"}) | _permissions(
        SELF_SERVICE_REQUEST_MODELS,
        {"add", "change"},
    ) | _permissions(SELF_SERVICE_CHANGE_ONLY_MODELS, {"change"})
    role_permissions = {
        HR_SUPER_USER: all_hr_permissions,
        HR_MANAGER: all_hr_permissions,
        HR_ADMINISTRATOR: all_hr_permissions,
        HR_SUPERVISOR: self_service_permissions,
        HR_USER: self_service_permissions,
        PAYROLL_ADMIN: _permissions(PAYROLL_MODELS, {"view", "add", "change", "delete"}),
        FINANCE_MANAGER: _permissions(FINANCE_MODELS, {"view", "add", "change", "delete"}),
        CAREER_ADMIN: _permissions(CAREER_MODELS, {"view", "add", "change", "delete"}),
        CAREER_MANAGER: _permissions(CAREER_MODELS, {"view", "add", "change"}),
        CAREER_SUPERVISOR: _permissions(CAREER_MODELS, {"view", "add", "change"}),
        CAREER_USER: _permissions({"employee", "careertransitionrequest"}, {"view", "add", "change"}),
    }
    role_names = tuple(role_permissions)
    Group.objects.bulk_create(
        [Group(name=role_name) for role_name in role_names],
        ignore_conflicts=True,
        batch_size=100,
    )
    groups = Group.objects.in_bulk(role_names, field_name="name")
    for role_name, permissions in role_permissions.items():
        groups[role_name].permissions.add(*permissions)
