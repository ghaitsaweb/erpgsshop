"""Clean-room HR row-level access rules for GSSHOP.

The policy mirrors the functional access concepts observed in HMX while using
Django groups, permissions, and querysets rather than HMX implementation code.
"""

from functools import lru_cache

from django.db.models import Q
from django.db.models.expressions import RawSQL

from core.models import Company, Employee
from modules.finance.access import ACCOUNTING_MANAGER, ACCOUNTING_SUPER_USER


HR_SUPER_USER = "HR Super User"
HR_MANAGER = "HR Manager"
HR_ADMINISTRATOR = "HR Administrator"
HR_SUPERVISOR = "HR Supervisor"
HR_USER = "HR User"
PAYROLL_ADMIN = "Payroll Admin"
FINANCE_MANAGER = "Finance Manager"
CAREER_ADMIN = "Career Transition Administrator"
CAREER_MANAGER = "Career Transition HR Manager"
CAREER_SUPERVISOR = "Career Transition Supervisor"
CAREER_USER = "Career Transition Self Service"

FULL_HR_GROUPS = {HR_SUPER_USER, HR_MANAGER, HR_ADMINISTRATOR}
PAYROLL_ENTITIES = {
    "contracts",
    "contract-allowances",
    "contract-letter-templates",
    "contract-letters",
    "contract-types",
    "payslips",
    "payroll-periods",
    "payroll-report-templates",
    "payroll-variables",
    "salary-components",
    "salary-categories",
    "salary-packages",
    "payroll-runs",
    "payroll-run-checklist",
    "payroll-run-preview",
    "compensation-benefits",
    "contract-allowance-history",
    "payroll-disbursements",
    "payroll-disbursement-lines",
    "payroll-accounting-events",
    "salary-package-lines",
    "payroll-period-lines",
    "payroll-work-data-cutoffs",
    "payslip-lines",
    "payslip-variable-lines",
    "payslip-location-summaries",
    "payroll-preview-components",
    "payroll-preview-variables",
    "payroll-flexible-lines",
    "bonus-payslips",
    "bonus-payslip-lines",
    "attendance-late-deduction-policies",
    "attendance-late-deduction-brackets",
    "attendance-late-deduction-intervals",
    "expense-advance-payroll-configurations",
    "payroll-accounting-configurations",
    "payroll-component-accounting",
    "payroll-liabilities",
    "payroll-disbursement-details",
    "payroll-disbursement-liabilities",
    "hr-country-policies",
}
ACCOUNTING_PAYROLL_ENTITIES = {
    "payroll-disbursements",
    "payroll-disbursement-lines",
    "payroll-disbursement-details",
    "payroll-disbursement-liabilities",
    "payroll-liabilities",
    "payroll-accounting-events",
}
FINANCE_ENTITIES = {
    "expenses",
    "loans",
    "cash-advances",
    "loan-types",
    "loan-policies",
    "employee-loan-requests",
    "loan-installments",
    "loan-repayments",
    "loan-eligibility",
    "expense-products",
    "advance-cycles",
    "expense-cycles",
    "advance-limit-consumptions",
    "expense-limit-consumptions",
    "employee-loan-offers",
    "cash-advance-disbursements",
    "cash-advance-returns",
    "travel-request-lines",
    "expense-claim-attachments",
    "expense-claim-tax-lines",
    "expense-reimbursements",
    "employee-loan-request-history",
    "employee-loan-schedule-snapshots",
    "expense-product-categories",
}
CAREER_ENTITIES = {
    "career-transition-requests",
    "career-transition-types",
    "career-transition-letters",
    "career-transition-change-history",
}
SELF_SERVICE_ENTITIES = {
    "employees",
    "raw-attendance",
    "attendance",
    "contracts",
    "leave-requests",
    "leave-allocation-requests",
    "overtime",
    "overtime-rules",
    "payslips",
    "employee-change-requests",
    "employee-change-request-lines",
    "employee-change-request-history",
    "employee-change-relation-history",
    "employee-address-changes",
    "employee-emergency-contact-changes",
    "employee-bank-account-changes",
    "employee-dependent-changes",
    "employee-education-changes",
    "employee-emergency-contacts",
    "employee-bank-accounts",
    "employee-dependents",
    "employee-education",
    "employee-documents",
    "employee-disciplinary",
    "employee-onboarding",
    "employee-offboarding",
    "employee-lifecycle-tasks",
    "leave-allocations",
    "travel-requests",
    "cash-advances",
    "career-transition-requests",
    "compensation-benefits",
    "expenses",
    "loans",
    "training-programs",
    "training-courses",
    "training-trainers",
    "training-conducts",
    "employee-addresses",
    "employee-relations",
    "schedule-exchanges",
    "attendance-change-requests",
    "attendance-change-request-lines",
    "live-tracking-sessions",
    "leave-opening-balances",
    "leave-movements",
    "leave-buckets",
    "leave-bucket-consumptions",
    "leave-encashments",
    "leave-encashment-buckets",
    "employee-loan-requests",
    "loan-installments",
    "loan-repayments",
    "training-requests",
    "training-progress",
    "employee-id-cards",
    "multiple-job-assignments",
    "employee-document-history",
    "employee-loan-offers",
    "face-recognition-profiles",
    "live-tracking-policies",
    "live-tracking-locations",
}
SELF_MUTABLE_ENTITIES = {
    "raw-attendance",
    "leave-requests",
    "leave-allocation-requests",
    "overtime",
    "employee-change-requests",
    "employee-change-request-lines",
    "employee-address-changes",
    "employee-emergency-contact-changes",
    "employee-bank-account-changes",
    "employee-dependent-changes",
    "employee-education-changes",
    "employee-documents",
    "travel-requests",
    "cash-advances",
    "career-transition-requests",
    "expenses",
    "schedule-exchanges",
    "attendance-change-requests",
    "attendance-change-request-lines",
    "leave-encashments",
    "employee-loan-requests",
    "training-requests",
    "employee-lifecycle-tasks",
    "live-tracking-sessions",
}
SELF_DELETABLE_ENTITIES = set()
HR_SCOPED_ENTITIES = {
    "employees",
    "attendance",
    "departments",
    "contracts",
    "leave-requests",
    "leave-allocation-requests",
    "overtime",
    "payslips",
    "candidates",
    "candidate-merge-audits",
    "recruitment-offer-letter-templates",
    "recruitment-offer-letters",
    "recruitment-offer-letter-audits",
    "recruitment-interviewer-availability",
    "candidate-blacklist-entries",
    "recruitment-applications",
    "recruitment-interviews",
    "recruitment-interview-history",
    "recruitment-interview-notifications",
    "recruitment-offers",
    "recruitment-pipelines",
    "recruitment-stages",
    "recruitment-stage-assessments",
    "recruitment-stage-history",
    "recruitment-application-assessments",
    "cash-advance-disbursements",
    "cash-advance-returns",
    "travel-request-lines",
    "expense-claim-attachments",
    "expense-claim-tax-lines",
    "expense-reimbursements",
    "employee-loan-request-history",
    "employee-loan-schedule-snapshots",
    "hr-country-policies",
    "recruitment-scorecard-templates",
    "recruitment-scorecard-criteria",
    "recruitment-interview-panels",
    "recruitment-panel-criteria",
    "recruitment-panel-members",
    "recruitment-interview-evaluations",
    "recruitment-evaluation-lines",
    "manpower-requisitions",
    "manpower-plan-periods",
    "manpower-plans",
    "manpower-plan-lines",
    "manpower-requisition-fulfillments",
    "appraisals",
    "expenses",
    "loans",
    "business-units",
    "work-locations",
    "job-positions",
    "employee-change-requests",
    "employee-change-request-lines",
    "employee-change-request-history",
    "employee-change-relation-history",
    "employee-address-changes",
    "employee-emergency-contact-changes",
    "employee-bank-account-changes",
    "employee-dependent-changes",
    "employee-education-changes",
    "employee-emergency-contacts",
    "employee-bank-accounts",
    "employee-dependents",
    "employee-education",
    "employee-documents",
    "employee-disciplinary",
    "employee-checklists",
    "onboarding-checklists",
    "offboarding-checklists",
    "employee-onboarding",
    "employee-offboarding",
    "employee-lifecycle-tasks",
    "raw-attendance",
    "shifts",
    "work-schedules",
    "schedule-assignments",
    "leave-types",
    "leave-blackout-periods",
    "leave-allocations",
    "overtime-rules",
    "payroll-periods",
    "salary-components",
    "travel-requests",
    "travel-packages",
    "training-programs",
    "training-courses",
    "training-trainers",
    "training-conducts",
    "cash-advances",
    "hr-settings",
    "hr-years",
    "company-holidays",
    "employee-grades",
    "skills",
    "document-types",
    "loan-types",
    "loan-policies",
    "career-transition-requests",
    "career-transition-types",
    "career-transition-letters",
    "expense-products",
    "payroll-runs",
    "payroll-run-checklist",
    "payroll-run-preview",
    "compensation-benefits",
    "job-classifications",
    "job-experience-levels",
    "employee-categories",
    "employee-addresses",
    "employee-relations",
    "working-calendars",
    "work-patterns",
    "schedule-exchanges",
    "contract-types",
    "contract-allowances",
    "contract-letter-templates",
    "contract-letters",
    "disciplinary-stages",
    "attendance-change-requests",
    "attendance-change-request-lines",
    "live-tracking-sessions",
    "live-tracking-policies",
    "live-tracking-locations",
    "attendance-recomputes",
    "leave-structures",
    "leave-structure-lines",
    "employee-leave-structure-assignments",
    "leave-opening-balances",
    "leave-movements",
    "leave-buckets",
    "leave-bucket-consumptions",
    "leave-encashments",
    "leave-encashment-buckets",
    "payroll-variables",
    "salary-packages",
    "payroll-report-templates",
    "bonus-payslips",
    "bonus-payslip-lines",
    "expense-advance-payroll-configurations",
    "payroll-flexible-lines",
    "payroll-period-lines",
    "payroll-preview-components",
    "payroll-preview-variables",
    "payroll-work-data-cutoffs",
    "payslip-lines",
    "payslip-location-summaries",
    "payslip-variable-lines",
    "salary-package-lines",
    "employee-loan-requests",
    "loan-installments",
    "loan-repayments",
    "loan-eligibility",
    "training-requests",
    "training-progress",
    "advance-cycles",
    "expense-cycles",
    "advance-limit-consumptions",
    "expense-limit-consumptions",
    "employee-id-card-templates",
    "employee-id-cards",
    "multiple-job-assignments",
    "organization-configurations",
    "hr-announcements",
    "contract-allowance-history",
    "employee-document-bulk-uploads",
    "employee-document-bulk-upload-lines",
    "employee-document-history",
    "attendance-recompute-transactions",
    "attendance-calculations",
    "attendance-status-definitions",
    "attendance-formula-rules",
    "attendance-status-lines",
    "attendance-integrity-cases",
    "attendance-late-deduction-policies",
    "attendance-late-deduction-brackets",
    "attendance-late-deduction-intervals",
    "leave-bulk-operations",
    "payroll-disbursements",
    "payroll-disbursement-lines",
    "payroll-accounting-events",
    "employee-loan-offers",
    "career-transition-change-history",
    "training-categories",
    "face-recognition-profiles",
    "expense-product-categories",
    "hr-workflow-audits",
    "payroll-accounting-configurations",
    "payroll-component-accounting",
    "payroll-liabilities",
    "payroll-disbursement-details",
    "payroll-disbursement-liabilities",
}

HR_GLOBAL_SCOPE_MODELS = set()
HR_MODEL_SCOPE_LOOKUPS = {
    "cashadvancedisbursement": ("advance__employee_id", "employee"),
    "cashadvancereturn": ("advance__employee_id", "employee"),
    "travelrequestline": ("request__employee_id", "employee"),
    "hrexpenseclaimattachment": ("expense__employee_id", "employee"),
    "hrexpenseclaimtaxline": ("expense__employee_id", "employee"),
    "hrexpensereimbursement": ("expense__employee_id", "employee"),
    "employeeloanrequesthistory": ("request__employee_id", "employee"),
    "employeeloanschedulesnapshot": ("request__employee_id", "employee"),
    "hrcountrypolicyprofile": ("company_id", "company"),
}
HR_ACCESS_EXTENSIONS = {}


def register_hr_access_extension(
    owner,
    *,
    payroll_entities=(),
    scoped_entities=(),
    self_service_entities=(),
    self_mutable_entities=(),
    self_deletable_entities=(),
    global_models=(),
    model_scope_lookups=None,
):
    """Register add-on HR access boundaries without coupling core to a localization."""
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("HR access extension owner must be a non-empty string.")
    definition = {
        "payroll_entities": frozenset(payroll_entities),
        "scoped_entities": frozenset(scoped_entities),
        "self_service_entities": frozenset(self_service_entities),
        "self_mutable_entities": frozenset(self_mutable_entities),
        "self_deletable_entities": frozenset(self_deletable_entities),
        "global_models": frozenset(global_models),
        "model_scope_lookups": tuple(sorted((model_scope_lookups or {}).items())),
    }
    if not definition["self_mutable_entities"].issubset(definition["self_service_entities"]):
        raise ValueError("Mutable self-service entities must also be registered for self-service viewing.")
    if not definition["self_deletable_entities"].issubset(definition["self_mutable_entities"]):
        raise ValueError("Deletable self-service entities must also be registered as mutable.")
    existing = HR_ACCESS_EXTENSIONS.get(owner)
    if existing is not None:
        if existing != definition:
            raise ValueError(f"HR access extension '{owner}' is already registered differently.")
        return
    for other_owner, other_definition in HR_ACCESS_EXTENSIONS.items():
        definition_entities = set().union(
            definition["payroll_entities"],
            definition["scoped_entities"],
            definition["self_service_entities"],
            definition["self_mutable_entities"],
            definition["self_deletable_entities"],
        )
        other_entities = set().union(
            other_definition["payroll_entities"],
            other_definition["scoped_entities"],
            other_definition["self_service_entities"],
            other_definition["self_mutable_entities"],
            other_definition["self_deletable_entities"],
        )
        entity_overlap = definition_entities.intersection(other_entities)
        if entity_overlap:
            raise ValueError(
                f"HR access entities already owned by '{other_owner}': {', '.join(sorted(entity_overlap))}."
            )
        model_overlap = definition["global_models"].intersection(other_definition["global_models"])
        if model_overlap:
            raise ValueError(
                f"HR global-scope models already owned by '{other_owner}': {', '.join(sorted(model_overlap))}."
            )
    scope_lookup_definitions = dict(model_scope_lookups or {})
    for model_name, lookup_definition in scope_lookup_definitions.items():
        if lookup_definition[1] not in {"employee", "self_employee", "company", "company_or_global"}:
            raise ValueError(
                "HR model scope lookup must use employee, self_employee, company, or company_or_global scope."
            )
        existing = HR_MODEL_SCOPE_LOOKUPS.get(model_name)
        if existing is not None and existing != lookup_definition:
            raise ValueError(f"HR model scope lookup already registered for {model_name}.")
    PAYROLL_ENTITIES.update(payroll_entities)
    HR_SCOPED_ENTITIES.update(scoped_entities)
    SELF_SERVICE_ENTITIES.update(self_service_entities)
    SELF_MUTABLE_ENTITIES.update(self_mutable_entities)
    SELF_DELETABLE_ENTITIES.update(self_deletable_entities)
    HR_GLOBAL_SCOPE_MODELS.update(global_models)
    HR_MODEL_SCOPE_LOOKUPS.update(scope_lookup_definitions)
    HR_ACCESS_EXTENSIONS[owner] = definition


def _group_names(user):
    if not user.is_authenticated:
        return set()
    cached = getattr(user, "_gsshop_hr_group_names", None)
    if cached is None:
        cached = set(user.groups.values_list("name", flat=True))
        user._gsshop_hr_group_names = cached
    return cached


def _company_ids(user):
    cached = getattr(user, "_gsshop_allowed_company_ids", None)
    return cached if cached is not None else Employee.objects.filter(user=user).values("company_id")


def can_hr_entity_action(user, entity, action):
    """Apply role policy in addition to Django's model permissions."""
    if entity not in HR_SCOPED_ENTITIES or user.is_superuser:
        return True
    groups = _group_names(user)
    if groups & FULL_HR_GROUPS:
        return True
    if entity in ACCOUNTING_PAYROLL_ENTITIES and groups & {ACCOUNTING_SUPER_USER, ACCOUNTING_MANAGER}:
        return action in {"view", "change"}
    if entity in PAYROLL_ENTITIES and PAYROLL_ADMIN in groups:
        return True
    if entity in FINANCE_ENTITIES and FINANCE_MANAGER in groups:
        return True
    if entity in CAREER_ENTITIES and groups & {CAREER_ADMIN, CAREER_MANAGER}:
        return action != "delete" or CAREER_ADMIN in groups
    if groups & {HR_SUPERVISOR, CAREER_SUPERVISOR}:
        if action == "view":
            return entity in SELF_SERVICE_ENTITIES
        if action in {"add", "change"}:
            return entity in SELF_MUTABLE_ENTITIES
        return action == "delete" and entity in SELF_DELETABLE_ENTITIES
    if groups & {HR_USER, CAREER_USER}:
        if action == "view":
            return entity in SELF_SERVICE_ENTITIES
        if action in {"add", "change"}:
            return entity in SELF_MUTABLE_ENTITIES
        return action == "delete" and entity in SELF_DELETABLE_ENTITIES
    return action == "view" and entity in SELF_SERVICE_ENTITIES


def can_hr_workflow_action(user, entity, action, instance):
    """Separate requester transitions from approval authority."""
    if entity == "leave-requests" and action == "request_revision":
        if user.is_superuser or _group_names(user) & FULL_HR_GROUPS:
            return True
        if HR_SUPERVISOR in _group_names(user) and hasattr(instance, "employee_id"):
            return Employee.objects.filter(pk=instance.employee_id, supervisor__user=user).exists()
        return False
    if entity == "overtime":
        if user.is_superuser:
            return True
        groups = _group_names(user)
        if groups & FULL_HR_GROUPS:
            return True
        employee_scope = accessible_employees(user, entity=entity)
        covers_request = not instance.employees.exclude(pk__in=employee_scope.values("pk")).exists()
        if not covers_request:
            return False
        if action in {"approve", "reject", "recompute", "done"}:
            return HR_SUPERVISOR in groups
        if action in {"confirm", "cancel"}:
            return bool(groups & {HR_SUPERVISOR, HR_USER})
        return False
    if entity == "employee-lifecycle-tasks":
        process = instance.onboarding or instance.offboarding
        if process is None:
            return False
        if action == "confirm":
            return process.employee.user_id == user.pk
        if action in {"approve", "reject"}:
            return instance.responsible_user_id == user.pk
        if action == "update-deadline":
            return user.is_superuser or bool(_group_names(user) & FULL_HR_GROUPS)
        return False
    if entity == "employee-disciplinary" and action in {"confirm", "cancel"}:
        return user.is_superuser or bool(_group_names(user) & FULL_HR_GROUPS)
    if entity == "employee-documents" and action in {"verify", "expire", "replace", "archive", "unarchive"}:
        return user.is_superuser or bool(_group_names(user) & FULL_HR_GROUPS)
    if entity == "leave-opening-balances" and action == "finalize":
        return user.is_superuser or bool(_group_names(user) & FULL_HR_GROUPS)
    if entity == "leave-encashments" and action in {"approve", "reject", "cancel", "assign-payroll"}:
        return user.is_superuser or bool(_group_names(user) & FULL_HR_GROUPS)
    if entity not in HR_SCOPED_ENTITIES or action not in {"approve", "reject"} or user.is_superuser:
        return True
    groups = _group_names(user)
    if groups & FULL_HR_GROUPS:
        return True
    if entity in PAYROLL_ENTITIES and PAYROLL_ADMIN in groups:
        return True
    if entity in FINANCE_ENTITIES and FINANCE_MANAGER in groups:
        return True
    if entity in CAREER_ENTITIES and groups & {CAREER_ADMIN, CAREER_MANAGER}:
        return True
    if groups & {HR_SUPERVISOR, CAREER_SUPERVISOR} and hasattr(instance, "employee_id"):
        cache_key = f"_gsshop_supervises_{user.pk}"
        allowed = getattr(instance, cache_key, None)
        if allowed is None:
            allowed = Employee.objects.filter(pk=instance.employee_id, supervisor__user=user).exists()
            setattr(instance, cache_key, allowed)
        return allowed
    return False


def accessible_employees(user, entity=None):
    """Return employees visible to a user without query-per-employee growth."""
    base = Employee.objects.all()
    if user.is_superuser:
        return base

    groups = _group_names(user)
    company_ids = _company_ids(user)
    if groups & FULL_HR_GROUPS:
        return base.filter(company_id__in=company_ids)
    if entity in PAYROLL_ENTITIES and PAYROLL_ADMIN in groups:
        return base.filter(company_id__in=company_ids)
    if entity in FINANCE_ENTITIES and FINANCE_MANAGER in groups:
        return base.filter(company_id__in=company_ids)
    if entity in CAREER_ENTITIES and groups & {CAREER_ADMIN, CAREER_MANAGER}:
        return base.filter(company_id__in=company_ids)
    if HR_SUPERVISOR in groups or CAREER_SUPERVISOR in groups:
        managed_ids = RawSQL(
            """
            WITH RECURSIVE managed(id) AS (
                SELECT id FROM core_employee WHERE user_id = %s
                UNION
                SELECT employee.id
                FROM core_employee employee
                JOIN managed manager ON employee.supervisor_id = manager.id
            )
            SELECT id FROM managed
            """,
            (user.pk,),
        )
        return base.filter(pk__in=managed_ids)
    return base.filter(user=user)


@lru_cache(maxsize=None)
def _model_field_names(model):
    return {field.name for field in model._meta.get_fields()}


def scope_hr_queryset(user, entity, queryset):
    """Apply company and employee record rules to an HR-facing queryset."""
    if entity not in HR_SCOPED_ENTITIES or user.is_superuser:
        return queryset

    model = queryset.model
    fields = _model_field_names(model)
    employee_ids = accessible_employees(user, entity=entity).values("pk")
    company_ids = _company_ids(user)

    if model is Employee:
        return queryset.filter(pk__in=employee_ids)
    model_lookups = {
        "attendancecalculation": ("attendance__employee_id", employee_ids),
        "attendancestatusline": ("attendance__employee_id", employee_ids),
        "attendancechangerequestline": ("request__employee_id", employee_ids),
        "employeechangerequestline": ("request__employee_id", employee_ids),
        "employeechangerequesthistory": ("request__employee_id", employee_ids),
        "employeechangerelationhistory": ("request__employee_id", employee_ids),
        "employeeaddresschange": ("request__employee_id", employee_ids),
        "employeeemergencycontactchange": ("request__employee_id", employee_ids),
        "employeebankaccountchange": ("request__employee_id", employee_ids),
        "employeedependentchange": ("request__employee_id", employee_ids),
        "employeeeducationchange": ("request__employee_id", employee_ids),
        "employeedocumenthistory": ("document__employee_id", employee_ids),
        "payrolldisbursement": ("payroll_run__company_id", company_ids),
        "payrolldisbursementline": ("disbursement__payroll_run__company_id", company_ids),
        "payrollaccountingevent": ("payroll_run__company_id", company_ids),
        "payrollrunchecklistitem": ("run__company_id", company_ids),
        "payrollrunpreviewline": ("run__company_id", company_ids),
        "payrollrunpreviewcomponent": ("preview_line__run__company_id", company_ids),
        "payrollrunpreviewvariable": ("preview_line__run__company_id", company_ids),
        "payrollrunflexibleline": ("payroll_run__company_id", company_ids),
        "payrollperiodline": ("period__company_id", company_ids),
        "payrollworkdatacutoff": ("period__company_id", company_ids),
        "salarypackageline": ("salary_package__company_id", company_ids),
        "payslipvariableline": ("payslip__employee_id", employee_ids),
        "careertransitionchangehistory": ("request__employee_id", employee_ids),
        "leavebucketconsumption": ("leave_request__employee_id", employee_ids),
        "leaveencashmentbucket": ("encashment__employee_id", employee_ids),
        "leaveblackoutperiod": ("leave_type__company_id", company_ids),
        "attendancelatedeductionbracket": ("policy__company_id", company_ids),
        "attendancelatedeductioninterval": ("policy__company_id", company_ids),
        "payrollcomponentaccounting": ("salary_component__company_id", company_ids),
        "payrollliability": ("payroll_run__company_id", company_ids),
        "payrolldisbursementdetail": ("disbursement__payroll_run__company_id", company_ids),
        "payrolldisbursementliabilityline": ("detail__disbursement__payroll_run__company_id", company_ids),
    }
    extension_lookup = HR_MODEL_SCOPE_LOOKUPS.get(model._meta.model_name)
    if extension_lookup is not None:
        lookup, scope_kind = extension_lookup
        if scope_kind == "company_or_global":
            return queryset.filter(
                Q(**{f"{lookup}__isnull": True})
                | Q(**{f"{lookup}__in": company_ids})
            )
        scoped_employee_ids = employee_ids
        if scope_kind == "self_employee" and not (_group_names(user) & FULL_HR_GROUPS):
            scoped_employee_ids = Employee.objects.filter(user=user).values("pk")
        model_lookups[model._meta.model_name] = (
            lookup,
            scoped_employee_ids if scope_kind in {"employee", "self_employee"} else company_ids,
        )
    model_lookup = model_lookups.get(model._meta.model_name)
    if model_lookup:
        lookup, values = model_lookup
        return queryset.filter(**{f"{lookup}__in": values})
    if model._meta.model_name == "attendanceformularule":
        return queryset.filter(company_id__in=company_ids)
    if model._meta.model_name in HR_GLOBAL_SCOPE_MODELS:
        return queryset
    if "employee" in fields:
        queryset = queryset.filter(employee_id__in=employee_ids)
        if entity == "payslips":
            groups = _group_names(user)
            elevated = groups & (FULL_HR_GROUPS | {HR_SUPERVISOR, PAYROLL_ADMIN})
            if not elevated:
                queryset = queryset.filter(status__in={"finalized", "disbursed", "confirmed", "paid"})
        return queryset
    if "contract" in fields:
        return queryset.filter(contract__employee_id__in=employee_ids)
    if "loan" in fields:
        return queryset.filter(loan__employee_id__in=employee_ids)
    if model._meta.model_name == "employeelifecycletask":
        return queryset.filter(
            Q(onboarding__employee_id__in=employee_ids)
            | Q(offboarding__employee_id__in=employee_ids)
            | Q(responsible_user=user)
        ).distinct()
    if "company" in fields:
        return queryset.filter(company_id__in=company_ids)
    if "course" in fields:
        return queryset.filter(course__company_id__in=company_ids)
    if "schedule" in fields:
        return queryset.filter(schedule__company_id__in=company_ids)
    return queryset.none()


def scope_hr_form(form, user, entity):
    """Restrict relational choices using the same record-rule boundary."""
    if entity not in HR_SCOPED_ENTITIES or user.is_superuser:
        return form

    if entity == "employee-documents" and not (_group_names(user) & FULL_HR_GROUPS):
        for name in ("verified", "status", "replaced_by"):
            if name in form.fields:
                form.fields[name].disabled = True
        if form.instance.pk and form.instance.verified:
            for field in form.fields.values():
                field.disabled = True

    employee_queryset = accessible_employees(user, entity=entity)
    form_model = getattr(getattr(form, "_meta", None), "model", None)
    form_scope = HR_MODEL_SCOPE_LOOKUPS.get(form_model._meta.model_name) if form_model else None
    if form_scope and form_scope[1] == "self_employee" and not (_group_names(user) & FULL_HR_GROUPS):
        employee_queryset = Employee.objects.filter(user=user)
    company_ids = _company_ids(user)
    # scale-guard: allow SG001 — form fields are fixed by schema and never grow with tenant records.
    for field in form.fields.values():
        queryset = getattr(field, "queryset", None)
        if queryset is None:
            continue
        related_model = queryset.model
        related_fields = _model_field_names(related_model)
        related_extension_lookup = HR_MODEL_SCOPE_LOOKUPS.get(related_model._meta.model_name)
        if related_model is Employee:
            # Preserve domain restrictions installed by a specialized form
            # (for example the Contract picker excluding employees who already
            # have an open contract) while intersecting them with row access.
            field.queryset = queryset.filter(pk__in=employee_queryset.values("pk"))
        elif related_model is Company:
            field.queryset = Company.objects.filter(pk__in=company_ids)
        elif related_extension_lookup and related_extension_lookup[1] == "company_or_global":
            lookup = related_extension_lookup[0]
            field.queryset = queryset.filter(
                Q(**{f"{lookup}__isnull": True})
                | Q(**{f"{lookup}__in": company_ids})
            )
        elif "company" in related_fields:
            field.queryset = queryset.filter(company_id__in=company_ids)
        elif "employee" in related_fields:
            field.queryset = queryset.filter(employee_id__in=employee_queryset.values("pk"))
        elif "contract" in related_fields:
            field.queryset = queryset.filter(contract__employee_id__in=employee_queryset.values("pk"))
        elif "loan" in related_fields:
            field.queryset = queryset.filter(loan__employee_id__in=employee_queryset.values("pk"))
    scope_to_user = getattr(form, "scope_to_user", None)
    if scope_to_user is not None:
        scope_to_user(user)
    return form
