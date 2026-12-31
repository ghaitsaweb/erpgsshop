"""Batched payroll calculation and audit-snapshot builder."""

import ast
from calendar import monthrange
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db.models import Q, Sum

from core.models import Attendance, Employee

from .models import (
    CompensationBenefitLine,
    AttendanceLateDeductionPolicy,
    CompanyHoliday,
    EmploymentContract,
    HRSetting,
    LeaveRequest,
    LeaveBucket,
    OvertimeRequest,
    OvertimeRequestLine,
    PayrollVariable,
    Payslip,
    PayslipLine,
    SalaryComponent,
    SalaryPackageLine,
    PayrollRunFlexibleLine,
    ScheduleAssignment,
)
from .payroll_runs import payroll_run_dates


ZERO = Decimal("0")
MONEY = Decimal("0.01")


def as_decimal(value):
    if isinstance(value, bool):
        return Decimal(int(value))
    numeric = Decimal(str(value or 0))
    return numeric if numeric.is_finite() else ZERO


def money(value):
    return as_decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


class SafeNamespace:
    """Read-only numeric namespace used by formula and script evaluators."""

    def __init__(self, **values):
        self._values = {str(key).upper(): value for key, value in values.items()}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._values.get(str(name).upper(), ZERO)

    def get_days(self, code):
        return as_decimal(self._values.get(str(code or "").upper(), ZERO))

    def has_exception(self):
        return bool(self._values.get("_HAS_EXCEPTION", False))

    def total_valid_days(self):
        return sum((
            as_decimal(value)
            for key, value in self._values.items()
            if not key.startswith("_")
        ), ZERO)

    def __bool__(self):
        return bool(self._values)


def _attribute_path(node):
    attributes = []
    while isinstance(node, ast.Attribute):
        attributes.insert(0, node.attr)
        node = node.value
    return (node.id.upper(), attributes) if isinstance(node, ast.Name) else ("", attributes)


def _namespace_value(root, attributes, names):
    value = names.get(root, ZERO)
    for attribute in attributes:
        if isinstance(value, dict):
            value = value.get(attribute.upper(), ZERO)
        elif isinstance(value, SafeNamespace):
            value = getattr(value, attribute)
        else:
            return ZERO
    return value


def _string_argument(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        _root, attributes = _attribute_path(node)
        return attributes[-1] if attributes else ""
    return ""


def safe_formula(expression, names):
    """Evaluate HMX-compatible formula expressions without Python execution."""
    try:
        tree = ast.parse(expression or "0", mode="eval")
    except (SyntaxError, ValueError) as exc:
        raise ValidationError("Formula syntax is invalid.") from exc

    names = {str(key).upper(): value for key, value in names.items()}

    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (bool, int, float)):
            return as_decimal(node.value)
        if isinstance(node, ast.Name):
            return as_decimal(names.get(node.id.upper(), ZERO))
        if isinstance(node, ast.Attribute):
            root, attributes = _attribute_path(node)
            return as_decimal(_namespace_value(root, attributes, names))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return Decimal(not bool(visit(node.operand)))
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right if right else ZERO
            if isinstance(node.op, ast.Mod):
                return left % right if right else ZERO
            if isinstance(node.op, ast.FloorDiv):
                return left // right if right else ZERO
        if isinstance(node, ast.Compare):
            left = visit(node.left)
            for operator, comparator in zip(node.ops, node.comparators):
                right = visit(comparator)
                if isinstance(operator, ast.Eq):
                    matches = left == right
                elif isinstance(operator, ast.NotEq):
                    matches = left != right
                elif isinstance(operator, ast.Lt):
                    matches = left < right
                elif isinstance(operator, ast.LtE):
                    matches = left <= right
                elif isinstance(operator, ast.Gt):
                    matches = left > right
                elif isinstance(operator, ast.GtE):
                    matches = left >= right
                else:
                    raise ValidationError("Formula uses an unsupported comparison.")
                if not matches:
                    return ZERO
                left = right
            return Decimal("1")
        if isinstance(node, ast.BoolOp):
            values = [bool(visit(item)) for item in node.values]
            if isinstance(node.op, ast.And):
                return Decimal(all(values))
            if isinstance(node.op, ast.Or):
                return Decimal(any(values))
        if isinstance(node, ast.IfExp):
            return visit(node.body) if bool(visit(node.test)) else visit(node.orelse)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            function_name = node.func.id.upper()
            if function_name == "IF" and len(node.args) == 3:
                return visit(node.args[1]) if bool(visit(node.args[0])) else visit(node.args[2])
            if function_name == "AND":
                return Decimal(all(bool(visit(item)) for item in node.args))
            if function_name == "OR":
                return Decimal(any(bool(visit(item)) for item in node.args))
            if function_name == "NOT" and node.args:
                return Decimal(not bool(visit(node.args[0])))
            if function_name in {"ALLOWANCE", "TOTAL_BY_CATEGORY"} and node.args:
                namespace = "ALLOWANCE" if function_name == "ALLOWANCE" else "CATEGORIES"
                return as_decimal(_namespace_value(namespace, [_string_argument(node.args[0])], names))
            if function_name == "ALLOWANCE_TOTAL":
                return as_decimal(names.get("ALLOWANCE_TOTAL", ZERO))
            if function_name in {"LOCATION_DAYS", "MULTI_LOC_DAYS"} and node.args:
                namespace = names.get("MULTI_LOC")
                return namespace.get_days(_string_argument(node.args[0])) if isinstance(namespace, SafeNamespace) else ZERO
            if function_name == "OVERTIME_FEE" and not node.args:
                return as_decimal(names.get("OVERTIME_FEE", ZERO))
            if function_name == "OVERTIME_MEAL" and not node.args:
                return as_decimal(names.get("OVERTIME_MEAL", ZERO))
            values = [visit(item) for item in node.args]
            if function_name == "MIN" and values:
                return min(values)
            if function_name == "MAX" and values:
                return max(values)
            if function_name == "ABS" and len(values) == 1:
                return abs(values[0])
            if function_name == "ROUND" and values:
                places = int(values[1]) if len(values) > 1 else 2
                return values[0].quantize(Decimal("1").scaleb(-places), rounding=ROUND_HALF_UP)
            if function_name == "COALESCE" and values:
                return values[0]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            root, attributes = _attribute_path(node.func)
            function_name = ".".join([root, *attributes]).upper()
            namespace = names.get(root)
            if function_name in {"MULTI_LOC.GET_DAYS", "WORK_LOCATION.GET_DAYS"} and node.args:
                return namespace.get_days(_string_argument(node.args[0])) if isinstance(namespace, SafeNamespace) else ZERO
            if function_name in {"MULTI_LOC.HAS_EXCEPTION", "WORK_LOCATION.HAS_EXCEPTION"}:
                return Decimal(bool(namespace and namespace.has_exception()))
            if function_name in {"MULTI_LOC.TOTAL_VALID_DAYS", "WORK_LOCATION.TOTAL_VALID_DAYS"}:
                return namespace.total_valid_days() if isinstance(namespace, SafeNamespace) else ZERO
        raise ValidationError("Formula uses an unsupported expression.")

    return visit(tree)


_ADVANCED_SCRIPT_ALLOWED_NODES = (
    ast.Module, ast.Assign, ast.Expr, ast.If, ast.Name, ast.Load, ast.Store, ast.Constant,
    ast.Attribute, ast.Compare, ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.IfExp, ast.And,
    ast.Or, ast.Not, ast.UAdd, ast.USub, ast.Add, ast.Sub, ast.Mult, ast.Div,
    ast.FloorDiv, ast.Mod, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
)
_ADVANCED_SCRIPT_BLOCKED_ATTRIBUTES = {
    "env", "cr", "sudo", "search", "browse", "create", "write", "unlink", "delete",
    "execute", "commit", "rollback",
}
_ADVANCED_SCRIPT_ATTRIBUTE_DEPTH = {
    "CONTRACT": 1, "EMPLOYEE": 2, "PAYSLIP": 1, "WORKED_DAYS": 2,
    "VARIABLE": 1, "COMPONENT": 1, "MULTI_LOC": 1, "WORK_LOCATION": 1,
}


def _safe_advanced_tree(tree):
    nodes = list(ast.walk(tree))
    if len(nodes) > 256:
        return False
    for node in nodes:
        if not isinstance(node, _ADVANCED_SCRIPT_ALLOWED_NODES):
            return False
        if isinstance(node, ast.Constant) and node.value is not None and not isinstance(node.value, (bool, int, float)):
            return False
        if isinstance(node, ast.Assign) and (
            len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name)
        ):
            return False
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            return False
        if isinstance(node, ast.Attribute):
            root, attributes = _attribute_path(node)
            if (
                node.attr.startswith("_")
                or node.attr.lower() in _ADVANCED_SCRIPT_BLOCKED_ATTRIBUTES
                or root not in _ADVANCED_SCRIPT_ATTRIBUTE_DEPTH
                or len(attributes) > _ADVANCED_SCRIPT_ATTRIBUTE_DEPTH[root]
            ):
                return False
    return True


def _advanced_value(node, context):
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, bool) else as_decimal(node.value)
    if isinstance(node, ast.Name):
        return context.get(node.id, context.get(node.id.upper(), ZERO))
    if isinstance(node, ast.Attribute):
        root, attributes = _attribute_path(node)
        return _namespace_value(root, attributes, {str(key).upper(): value for key, value in context.items()})
    if isinstance(node, ast.Compare):
        left = _advanced_value(node.left, context)
        for operator, comparator in zip(node.ops, node.comparators):
            right = _advanced_value(comparator, context)
            if isinstance(operator, ast.Eq):
                matches = left == right
            elif isinstance(operator, ast.NotEq):
                matches = left != right
            elif isinstance(operator, ast.Lt):
                matches = left < right
            elif isinstance(operator, ast.LtE):
                matches = left <= right
            elif isinstance(operator, ast.Gt):
                matches = left > right
            elif isinstance(operator, ast.GtE):
                matches = left >= right
            else:
                return False
            if not matches:
                return False
            left = right
        return True
    if isinstance(node, ast.BoolOp):
        values = [bool(_advanced_value(item, context)) for item in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.UnaryOp):
        value = _advanced_value(node.operand, context)
        if isinstance(node.op, ast.Not):
            return not bool(value)
        return as_decimal(value) if isinstance(node.op, ast.UAdd) else -as_decimal(value)
    if isinstance(node, ast.IfExp):
        branch = node.body if bool(_advanced_value(node.test, context)) else node.orelse
        return _advanced_value(branch, context)
    if isinstance(node, ast.BinOp):
        left, right = as_decimal(_advanced_value(node.left, context)), as_decimal(_advanced_value(node.right, context))
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right if right else ZERO
        if isinstance(node.op, ast.FloorDiv):
            return left // right if right else ZERO
        if isinstance(node.op, ast.Mod):
            return left % right if right else ZERO
    return ZERO


def evaluate_advanced_script(script, context):
    if not script or len(script) > 10000:
        return ZERO
    try:
        tree = ast.parse(script, mode="exec")
    except (SyntaxError, ValueError):
        return ZERO
    if not _safe_advanced_tree(tree):
        return ZERO
    runtime = dict(context)
    runtime.update({str(key).lower(): value for key, value in context.items()})
    runtime["TRUE"], runtime["FALSE"], runtime["result"] = Decimal("1"), ZERO, ZERO

    def execute(statements):
        for statement in statements:
            if isinstance(statement, ast.Assign):
                runtime[statement.targets[0].id] = _advanced_value(statement.value, runtime)
            elif isinstance(statement, ast.If):
                execute(statement.body if bool(_advanced_value(statement.test, runtime)) else statement.orelse)
            elif isinstance(statement, ast.Expr):
                _advanced_value(statement.value, runtime)

    try:
        execute(tree.body)
        return as_decimal(runtime.get("result", ZERO))
    except (ArithmeticError, RecursionError, TypeError, ValueError):
        return ZERO


def line_group(component):
    if component.payslip_category == SalaryComponent.PayslipCategory.TAKE_HOME_PAY:
        return PayslipLine.LineGroup.TAKE_HOME_PAY
    if component.is_employer_borne:
        return PayslipLine.LineGroup.CONTRIBUTION
    if (
        component.category == SalaryComponent.Category.CONTRIBUTION
        and component.payslip_category == SalaryComponent.PayslipCategory.INCOME
    ):
        return PayslipLine.LineGroup.CONTRIBUTION
    if component.payslip_category == SalaryComponent.PayslipCategory.DEDUCTION:
        return PayslipLine.LineGroup.DEDUCTION
    return PayslipLine.LineGroup.EARNING


def component_payload(component, amount, source_model, source_id, trace=None):
    return {
        "component": component,
        "sequence": component.sequence,
        "component_code": component.code,
        "name": component.name,
        "line_group": line_group(component),
        "component_category": component.category,
        "payslip_category": component.payslip_category,
        "contribution_category": component.contribution_category,
        "show_on_printout": component.show_on_payslip_printout,
        "is_employer_borne": component.is_employer_borne,
        "source_model": source_model,
        "source_id": source_id,
        "quantity": Decimal("1"),
        "rate": Decimal("1"),
        "amount": money(amount),
        "calculation_trace": trace or {},
    }


def _component_applies(component, run, employee, contract, formula_context):
    payslip_type_ids = {row.pk for row in component.payslip_types.all()}
    if payslip_type_ids and run.payslip_type_id not in payslip_type_ids:
        return False
    if component.apply_on == SalaryComponent.ApplyOn.ALL:
        return True
    if component.apply_on == SalaryComponent.ApplyOn.TAGS:
        target_ids = {row.pk for row in component.employee_categories.all()}
        return bool(target_ids.intersection(row.pk for row in employee.categories.all()))
    if component.apply_on == SalaryComponent.ApplyOn.DEPARTMENTS:
        return employee.department_record_id in {row.pk for row in component.departments.all()}
    if component.apply_on == SalaryComponent.ApplyOn.JOBS:
        return employee.job_position_id in {row.pk for row in component.job_positions.all()}
    if component.apply_on == SalaryComponent.ApplyOn.CONTRACTS:
        return bool(contract and contract.pk in {row.pk for row in component.contracts.all()})
    if component.apply_on == SalaryComponent.ApplyOn.CONDITION:
        return bool(safe_formula(component.condition_expression, formula_context))
    return False


def _multi_location_namespace(facts, employee):
    dates_by_code = defaultdict(set)
    has_exception = False
    for attendance in facts["attendance"].get(employee.pk, []):
        calculation = getattr(attendance, "calculation", None)
        location = (
            calculation.check_in_work_location
            if calculation and calculation.check_in_work_location_id
            else calculation.check_out_work_location
            if calculation and calculation.check_out_work_location_id
            else None
        )
        if location is None:
            has_exception = True
            continue
        code = (location.code or location.name or "").strip().upper()
        if not code:
            has_exception = True
            continue
        dates_by_code[code].add(attendance.attendance_date)
        if employee.work_location_id and employee.work_location_id != location.pk:
            has_exception = True
    return SafeNamespace(
        **{code: Decimal(len(dates)) for code, dates in dates_by_code.items()},
        _has_exception=has_exception,
    )


def _category_values(components):
    values = defaultdict(lambda: ZERO)
    for row in components:
        component = row.get("component")
        if component is None:
            continue
        category_code = component.salary_category.code if component.salary_category_id else component.category
        # HMX category aggregation preserves each component's configured
        # positive amount. THP signs are applied separately by line_group.
        values[category_code] += row["amount"]
    return dict(values)


def _formula_context(
    run,
    employee,
    contract,
    snapshot,
    facts,
    variable_values,
    component_amounts,
    components,
    overtime_fee,
):
    multi_location = _multi_location_namespace(facts, employee)
    category_values = _category_values(components)
    allowance_values = {
        row["component_code"]: row["amount"]
        for row in components
        if row["line_group"] == PayslipLine.LineGroup.EARNING
    }
    earnings = sum((
        row["amount"] for row in components
        if row["line_group"] == PayslipLine.LineGroup.EARNING
    ), ZERO)
    contributions = sum((
        row["amount"] for row in components
        if row["line_group"] == PayslipLine.LineGroup.CONTRIBUTION or row["is_employer_borne"]
    ), ZERO)
    gross = earnings + contributions
    deductions = sum((
        row["amount"] for row in components
        if row["line_group"] in {PayslipLine.LineGroup.DEDUCTION, PayslipLine.LineGroup.TAX}
        and not row["is_employer_borne"]
    ), ZERO)
    contract_namespace = SafeNamespace(
        id=contract.pk if contract else 0,
        wage=contract.base_salary if contract else ZERO,
        wage_daily=contract.daily_wage if contract else ZERO,
        wage_hourly=contract.hourly_wage if contract else ZERO,
        total_allowance=snapshot.allowance_amount if snapshot else ZERO,
        overtime_hourly_rate=ZERO,
    )
    employee_namespace = SafeNamespace(
        id=employee.pk,
        department=SafeNamespace(id=employee.department_record_id or 0),
        job=SafeNamespace(id=employee.job_position_id or 0),
        classification=SafeNamespace(job_allowance=ZERO),
    )
    date_start, date_end = payroll_run_dates(run)
    payslip_namespace = SafeNamespace(
        salary=contract.base_salary if contract else ZERO,
        termination=bool(contract and contract.end_date and date_start <= contract.end_date <= date_end),
    )
    variable_namespace = SafeNamespace(**variable_values)
    worked_days_namespace = SafeNamespace(**{
        code: SafeNamespace(number_of_days=value, value=value, amount=value)
        for code, value in variable_values.items()
    })
    component_namespace = SafeNamespace(**component_amounts)
    return {
        **variable_values,
        "BASIC": component_amounts.get("BASIC", snapshot.basic_salary if snapshot else ZERO),
        "GROSS": gross,
        "DEDUCTION": deductions,
        "NET": earnings - deductions,
        "ALLOWANCE_TOTAL": snapshot.allowance_amount if snapshot else ZERO,
        "OVERTIME_FEE": overtime_fee,
        "OVERTIME_MEAL": facts["overtime_meal"].get(employee.pk, ZERO),
        "VARIABLE": variable_namespace,
        "PAYROLL_VARIABLE": variable_namespace,
        "WORKED_DAYS": worked_days_namespace,
        "COMPONENT": component_namespace,
        "CATEGORIES": SafeNamespace(**category_values),
        "ALLOWANCE": SafeNamespace(**allowance_values),
        "CONTRACT": contract_namespace,
        "EMPLOYEE": employee_namespace,
        "PAYSLIP": payslip_namespace,
        "MULTI_LOC": multi_location,
        "WORK_LOCATION": multi_location,
        "LOCATION_DAYS": multi_location,
    }


def _runtime_facts(run, employee_ids, fact_start=None, fact_end=None):
    date_start, date_end = payroll_run_dates(run)
    fact_start = fact_start or date_start
    fact_end = fact_end or date_end
    employees = Employee.objects.filter(pk__in=employee_ids).select_related(
        "department_record", "job_position"
    ).prefetch_related("categories").in_bulk()
    attendance = defaultdict(list)
    for row in Attendance.objects.filter(
        employee_id__in=employee_ids,
        attendance_date__range=(fact_start, fact_end),
    ).select_related(
        "calculation__check_in_work_location",
        "calculation__check_out_work_location",
    ).prefetch_related(
        "status_lines__status_definition"
    ).order_by("employee_id", "attendance_date", "pk"):
        attendance[row.employee_id].append(row)
    leave = defaultdict(list)
    for row in LeaveRequest.objects.filter(
        employee_id__in=employee_ids,
        start_date__lte=fact_end,
        end_date__gte=fact_start,
        status=LeaveRequest.Status.APPROVED,
    ).select_related("leave_type_record").order_by("employee_id", "start_date", "pk"):
        leave[row.employee_id].append(row)
    overtime_rows = {
        row["employee_id"]: row
        for row in OvertimeRequestLine.objects.filter(
            employee_id__in=employee_ids,
            date__range=(fact_start, fact_end),
            request__status=OvertimeRequest.Status.DONE,
        ).order_by().values("employee_id").annotate(
            total=Sum("actual_hours"),
            fee=Sum("overtime_fee"),
            meal=Sum("meal_allowance"),
        )
    }
    contracts = {}
    for row in EmploymentContract.objects.filter(
        employee_id__in=employee_ids,
        status=EmploymentContract.Status.ACTIVE,
        start_date__lte=date_end,
    ).filter(
        Q(end_date__isnull=True) | Q(end_date__gte=date_start)
    ).order_by("employee_id", "-start_date", "-pk"):
        contracts.setdefault(row.employee_id, row)
    schedules = {}
    for row in ScheduleAssignment.objects.filter(
        employee_id__in=employee_ids,
        active=True,
        date_start__lte=fact_end,
    ).filter(
        Q(date_end__isnull=True) | Q(date_end__gte=fact_start)
    ).select_related("schedule__shift").order_by("employee_id", "-date_start", "-pk"):
        schedules.setdefault(row.employee_id, row)
    holiday_day_count = (fact_end - fact_start).days + 1
    holidays = set(
        CompanyHoliday.objects.filter(
            company_id=run.company_id,
            holiday_date__range=(fact_start, fact_end),
        ).order_by().values_list("holiday_date", flat=True).distinct()[:holiday_day_count]
    )
    leave_balances = {
        (row["employee_id"], row["leave_type_id"]): row["remaining"] or ZERO
        for row in LeaveBucket.objects.filter(
            employee_id__in=employee_ids,
            status__in={LeaveBucket.Status.ACTIVE, LeaveBucket.Status.EXHAUSTED},
            start_valid_date__lte=fact_end,
            expiry_date__gte=fact_start,
        ).order_by().values("employee_id", "leave_type_id").annotate(
            remaining=Sum("original_days") - Sum("consumed_days") - Sum("forfeited_days")
        )
    }
    department_ids = {row.department_record_id for row in employees.values() if row.department_record_id}
    job_position_ids = {row.job_position_id for row in employees.values() if row.job_position_id}
    policy_queryset = (
        AttendanceLateDeductionPolicy.objects.filter(
            company_id=run.company_id,
            active=True,
            effective_from__lte=fact_end,
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=fact_start)
        ).prefetch_related(
            "departments", "job_positions", "employees", "brackets", "intervals"
        ).filter(
            Q(apply_to=AttendanceLateDeductionPolicy.ApplyTo.ALL)
            | Q(departments__in=department_ids)
            | Q(job_positions__in=job_position_ids)
            | Q(employees__in=employee_ids)
        ).distinct().order_by("-effective_from", "-pk")
    )
    policies = list(policy_queryset.iterator(chunk_size=200))
    policy_targets = {}
    for policy in policies:
        policy_targets[policy.pk] = {
            "departments": {row.pk for row in policy.departments.all()},
            "jobs": {row.pk for row in policy.job_positions.all()},
            "employees": {row.pk for row in policy.employees.all()},
        }
    policy_errors = [
        f"{policy.name}: {error}"
        for policy in policies
        if (error := _late_policy_error(policy))
    ]
    late_tolerance_minutes = (
        HRSetting.objects.filter(company_id=run.company_id)
        .order_by()
        .values_list("attendance_tolerance_minutes", flat=True)
        .first()
        or 0
    )
    return {
        "employees": employees,
        "attendance": attendance,
        "leave": leave,
        "overtime": {
            employee_id: row["total"] or ZERO
            for employee_id, row in overtime_rows.items()
        },
        "overtime_fee": {
            employee_id: row["fee"] or ZERO
            for employee_id, row in overtime_rows.items()
        },
        "overtime_meal": {
            employee_id: row["meal"] or ZERO
            for employee_id, row in overtime_rows.items()
        },
        "contracts": contracts,
        "schedules": schedules,
        "holidays": holidays,
        "leave_balances": leave_balances,
        "policies": policies,
        "policy_targets": policy_targets,
        "policy_errors": policy_errors,
        "late_tolerance_minutes": late_tolerance_minutes,
    }


def _dates_between(start, end):
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def _variable_dates(variable, run, contract):
    start, end = payroll_run_dates(run)
    if variable.period_reference == PayrollVariable.PeriodReference.FULL_MONTH:
        start = end.replace(day=1)
        end = end.replace(day=monthrange(end.year, end.month)[1])
    if variable.period_cutoff == PayrollVariable.PeriodCutoff.CONTRACT_END and contract and contract.end_date:
        end = min(end, contract.end_date)
    return start, end


def _working_dates(start, end, assignment, holidays, *, exclude_holidays=False):
    names = (assignment.schedule.working_days if assignment else "Mon,Tue,Wed,Thu,Fri").split(",")
    allowed = {name.strip().lower()[:3] for name in names if name.strip()}
    weekdays = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    return [
        day for day in _dates_between(start, end)
        if weekdays[day.weekday()] in allowed and (not exclude_holidays or day not in holidays)
    ]


def _prorated_legacy_basic(run, employee, contract, facts, variable_values, base_amount):
    date_start, date_end = payroll_run_dates(run)
    if not contract or not (
        contract.start_date > date_start
        or (contract.end_date and contract.end_date < date_end)
    ):
        return money(base_amount), {"prorated": False}
    working_dates = _working_dates(
        date_start,
        date_end,
        facts["schedules"].get(employee.pk),
        facts["holidays"],
        exclude_holidays=True,
    )
    work100 = as_decimal(variable_values.get("WORK100", len(working_dates)))
    if "COUNT_FULLY_PRESENT" in variable_values or "COUNT_LEAVE" in variable_values:
        payable_days = as_decimal(variable_values.get("COUNT_FULLY_PRESENT", ZERO)) + as_decimal(
            variable_values.get("COUNT_LEAVE", ZERO)
        )
        if (
            payable_days == 0
            and not facts["attendance"].get(employee.pk)
            and not facts["leave"].get(employee.pk)
        ):
            employed_start = max(date_start, contract.start_date)
            employed_end = min(date_end, contract.end_date or date_end)
            payable_days = Decimal(sum(employed_start <= day <= employed_end for day in working_dates))
    else:
        employed_start = max(date_start, contract.start_date)
        employed_end = min(date_end, contract.end_date or date_end)
        payable_days = Decimal(sum(employed_start <= day <= employed_end for day in working_dates))
    if work100 <= 0:
        return money(base_amount), {
            "prorated": False,
            "reason": "WORK100 is zero",
            "work100": str(work100),
            "payable_days": str(payable_days),
        }
    amount = as_decimal(base_amount) * payable_days / work100
    return money(amount), {
        "prorated": True,
        "work100": str(work100),
        "payable_days": str(payable_days),
        "contract_start": str(contract.start_date),
        "contract_end": str(contract.end_date or ""),
    }


def _builtin_variable_values(run, employee, contract, facts):
    date_start, date_end = payroll_run_dates(run)
    working_dates = _working_dates(
        date_start,
        date_end,
        facts["schedules"].get(employee.pk),
        facts["holidays"],
        exclude_holidays=True,
    )
    rows = [
        row for row in facts["attendance"].get(employee.pk, [])
        if date_start <= row.attendance_date <= date_end
    ]
    assignment = facts["schedules"].get(employee.pk)
    minimum_minutes = (
        as_decimal(assignment.schedule.hours_per_day) * Decimal("60")
        if assignment else Decimal("480")
    )
    fully_present = sum(
        row.status == Attendance.Status.PRESENT
        and as_decimal(getattr(getattr(row, "calculation", None), "worked_minutes", 0)) >= minimum_minutes
        for row in rows
    )
    present = sum(row.status == Attendance.Status.PRESENT for row in rows)
    absent = sum(row.status == Attendance.Status.ABSENT for row in rows)
    leave_days = sum((
        as_decimal(leave.days)
        for leave in facts["leave"].get(employee.pk, [])
        if leave.leave_type_record_id and leave.leave_type_record.paid
    ), ZERO)
    ended_mid_period = bool(contract and contract.end_date and date_start <= contract.end_date < date_end)
    started_mid_period = bool(contract and date_start < contract.start_date <= date_end)
    workdays_end = Decimal(sum(day <= contract.end_date for day in working_dates)) if ended_mid_period else ZERO
    return {
        "JOIN_MID_PERIOD": Decimal(started_mid_period),
        "TERMINATION_MID_PERIOD": Decimal(ended_mid_period),
        "WORK100": Decimal(len(working_dates)),
        "WORKDAYS": Decimal(len(working_dates)),
        "WORKDAYSEND": workdays_end,
        "CALDAYS": Decimal((date_end - date_start).days + 1),
        "SATURDAYS": Decimal(sum(day.weekday() == 5 for day in _dates_between(date_start, date_end))),
        "SUNDAYS": Decimal(sum(day.weekday() == 6 for day in _dates_between(date_start, date_end))),
        "COUNT_PRESENT": Decimal(present),
        "COUNT_FULLY_PRESENT": Decimal(fully_present),
        "COUNT_ABSENT": Decimal(absent),
        "COUNT_LEAVE": leave_days,
        "PUBLIC_HOLIDAY": Decimal(sum(day in facts["holidays"] for day in _dates_between(date_start, date_end))),
        "OVERTIME": as_decimal(facts["overtime"].get(employee.pk, ZERO)),
    }


def _policy_applies(policy, targets, employee, target_date):
    if policy.effective_from > target_date or (policy.effective_to and policy.effective_to < target_date):
        return False
    if policy.apply_to == policy.ApplyTo.ALL:
        return True
    if policy.apply_to == policy.ApplyTo.DEPARTMENT:
        return employee.department_record_id in targets["departments"]
    if policy.apply_to == policy.ApplyTo.JOB:
        return employee.job_position_id in targets["jobs"]
    return employee.pk in targets["employees"]


def _late_amount(policy, minutes):
    minutes = max(int(minutes or 0), 0)
    if policy.policy_type == policy.PolicyType.INTERVAL:
        for row in policy.intervals.all():
            if minutes < row.minutes or (row.maximum_minutes is not None and minutes > row.maximum_minutes):
                continue
            return money(row.amount * (minutes // row.minutes if row.multiply else 1)), row.pk
        return ZERO, None
    for row in policy.brackets.all():
        if minutes >= row.min_minutes and (row.max_minutes is None or minutes <= row.max_minutes):
            return money(row.amount), row.pk
    return ZERO, None


def _late_policy_error(policy):
    if policy.apply_to == policy.ApplyTo.DEPARTMENT and not policy.departments.all():
        return "department policy has no selected departments"
    if policy.apply_to == policy.ApplyTo.JOB and not policy.job_positions.all():
        return "job-position policy has no selected job positions"
    if policy.apply_to == policy.ApplyTo.EMPLOYEE and not policy.employees.all():
        return "employee policy has no selected employees"
    if policy.policy_type == policy.PolicyType.INTERVAL:
        rows = list(policy.intervals.all())
        if not rows:
            return "interval policy has no interval rows"
        if any(row.minutes <= 0 or row.amount < 0 for row in rows):
            return "interval rows contain an invalid minute or amount value"
        return ""
    rows = list(policy.brackets.all())
    if not rows or rows[0].min_minutes != 0:
        return "brackets must start at 0 minutes"
    previous_max = -1
    for index, row in enumerate(rows):
        if row.min_minutes != previous_max + 1:
            return "brackets must be contiguous"
        if row.amount < 0 or (row.max_minutes is not None and row.max_minutes < row.min_minutes):
            return "bracket rows contain an invalid range or amount"
        if row.max_minutes is None:
            if index != len(rows) - 1:
                return "an unlimited bracket must be the final bracket"
            previous_max = 10**9
        else:
            previous_max = row.max_minutes
    return ""


def _calendar_value(variable, run, facts, employee_id):
    start, end = _variable_dates(variable, run, facts["contracts"].get(employee_id))
    dates = _dates_between(start, end)
    assignment = facts["schedules"].get(employee_id)
    working = _working_dates(
        start, end, assignment, facts["holidays"], exclude_holidays=variable.exclude_public_holidays
    )
    metric = variable.calendar_metric
    if metric == PayrollVariable.CalendarMetric.CALENDAR_DAYS:
        value = len([day for day in dates if not variable.exclude_weekends or day.weekday() < 5])
    elif metric == PayrollVariable.CalendarMetric.WORKING_DAYS:
        value = len(working)
    elif metric == PayrollVariable.CalendarMetric.SATURDAYS:
        value = sum(day.weekday() == 5 for day in dates)
    elif metric == PayrollVariable.CalendarMetric.SUNDAYS:
        value = sum(day.weekday() == 6 for day in dates)
    elif metric == PayrollVariable.CalendarMetric.PUBLIC_HOLIDAYS:
        value = sum(day in facts["holidays"] for day in dates)
    elif metric == PayrollVariable.CalendarMetric.SCHEDULED_HOURS:
        hours = assignment.schedule.hours_per_day if assignment else Decimal("8")
        value = Decimal(len(working)) * hours
    else:
        raise ValidationError("Calendar metric is not configured.")
    return as_decimal(value), {"metric": metric, "date_from": str(start), "date_to": str(end)}


def _attendance_value(variable, run, facts, employee_id):
    employee = facts["employees"][employee_id]
    start, end = _variable_dates(variable, run, facts["contracts"].get(employee_id))
    rows = [row for row in facts["attendance"].get(employee_id, []) if start <= row.attendance_date <= end]
    assignment = facts["schedules"].get(employee_id)
    working = _working_dates(start, end, assignment, facts["holidays"], exclude_holidays=True)
    rows_by_date = {row.attendance_date: row for row in rows}
    matching = rows
    if variable.attendance_status_id:
        matching = [
            row for row in matching
            if any(line.status_definition_id == variable.attendance_status_id for line in row.status_lines.all())
        ]
    elif variable.attendance_status_category:
        matching = [
            row for row in matching
            if any(
                line.status_definition.analysis_category == variable.attendance_status_category
                for line in row.status_lines.all()
            )
        ]
    metric = variable.attendance_metric
    if metric == PayrollVariable.AttendanceMetric.PAID_SCHEDULED_DAYS:
        paid_leave_dates = set()
        for leave in facts["leave"].get(employee_id, []):
            if not leave.leave_type_record_id or not leave.leave_type_record.paid:
                continue
            paid_leave_dates.update(
                day for day in _dates_between(max(start, leave.start_date), min(end, leave.end_date))
                if day in working
            )
        value = sum(
            bool(rows_by_date.get(day) and rows_by_date[day].status == Attendance.Status.PRESENT)
            or day in paid_leave_dates
            for day in working
        )
    elif metric == PayrollVariable.AttendanceMetric.SUM_NUMERIC_FIELD:
        if variable.attendance_numeric_field == "check_in_late_minutes":
            value = sum(getattr(getattr(row, "calculation", None), "late_minutes", 0) for row in matching)
        elif variable.attendance_numeric_field == "break_late_minutes":
            allowed = assignment.schedule.shift.break_minutes if assignment else 0
            value = sum(
                max(getattr(getattr(row, "calculation", None), "break_minutes", 0) - allowed, 0)
                for row in matching
            )
        else:
            raise ValidationError("Numeric attendance field is not allowed.")
    elif metric == PayrollVariable.AttendanceMetric.LATE_DEDUCTION_AMOUNT:
        if facts["policy_errors"]:
            raise ValidationError(
                "Invalid late-deduction configuration: " + "; ".join(facts["policy_errors"])
            )
        value = ZERO
        details = []
        tolerance = facts["late_tolerance_minutes"]
        for row in rows:
            raw_minutes = getattr(getattr(row, "calculation", None), "late_minutes", 0)
            minutes = max(raw_minutes - tolerance, 0)
            policy = next((
                item for item in facts["policies"]
                if _policy_applies(item, facts["policy_targets"][item.pk], employee, row.attendance_date)
            ), None)
            if not policy:
                continue
            amount, line_id = _late_amount(policy, minutes)
            value += amount
            if amount:
                details.append({
                    "date": str(row.attendance_date),
                    "raw_late_minutes": raw_minutes,
                    "tolerance_minutes": tolerance,
                    "effective_late_minutes": minutes,
                    "policy": policy.pk,
                    "line": line_id,
                    "amount": str(amount),
                })
        return money(value), {"metric": metric, "rows": details}
    else:
        logic = variable.attendance_count_logic
        if logic == PayrollVariable.AttendanceCountLogic.NO_RECORD:
            value = len(set(working) - set(rows_by_date))
        elif logic == PayrollVariable.AttendanceCountLogic.MEETS_MINIMUM:
            minimum = (assignment.schedule.hours_per_day * 60) if assignment else Decimal("480")
            value = sum(getattr(getattr(row, "calculation", None), "worked_minutes", 0) >= minimum for row in matching)
        elif logic == PayrollVariable.AttendanceCountLogic.BELOW_MINIMUM:
            minimum = (assignment.schedule.hours_per_day * 60) if assignment else Decimal("480")
            value = sum(getattr(getattr(row, "calculation", None), "worked_minutes", 0) < minimum for row in matching)
        else:
            value = len(matching)
    return as_decimal(value), {"metric": metric, "rows": len(matching)}


def _leave_value(variable, facts, employee_id):
    if variable.leave_metric == PayrollVariable.LeaveMetric.REMAINING_BALANCE:
        if variable.leave_type_id:
            value = facts["leave_balances"].get((employee_id, variable.leave_type_id), ZERO)
        else:
            value = sum(
                (amount for (subject_id, _leave_type_id), amount in facts["leave_balances"].items() if subject_id == employee_id),
                ZERO,
            )
        return as_decimal(value), {"metric": variable.leave_metric}
    rows = facts["leave"].get(employee_id, [])
    if variable.leave_type_id:
        rows = [row for row in rows if row.leave_type_record_id == variable.leave_type_id]
    return sum((as_decimal(row.days) for row in rows), ZERO), {"metric": variable.leave_metric, "rows": len(rows)}


def resolve_variables(run, employee_ids):
    _date_start, date_end = payroll_run_dates(run)
    candidates = PayrollVariable.objects.filter(
        company_id=run.company_id,
        active=True,
        effective_date__lte=date_end,
    ).order_by("sequence", "code", "-effective_date", "pk")
    latest = {}
    for variable in candidates.iterator(chunk_size=200):
        latest.setdefault(variable.code, variable)
    fact_start, fact_end = payroll_run_dates(run)
    for variable in latest.values():
        if variable.period_reference == PayrollVariable.PeriodReference.FULL_MONTH:
            month_start = fact_end.replace(day=1)
            month_end = fact_end.replace(day=monthrange(fact_end.year, fact_end.month)[1])
            fact_start = min(fact_start, month_start)
            fact_end = max(fact_end, month_end)
    facts = _runtime_facts(run, employee_ids, fact_start, fact_end)
    resolved, errors = defaultdict(list), defaultdict(list)
    for employee_id in employee_ids:
        values = {}
        for variable in latest.values():
            try:
                trace = {"source": variable.source_type}
                if variable.source_type == PayrollVariable.SourceType.CALENDAR:
                    value, trace = _calendar_value(variable, run, facts, employee_id)
                elif variable.source_type == PayrollVariable.SourceType.ATTENDANCE:
                    value, trace = _attendance_value(variable, run, facts, employee_id)
                elif variable.source_type == PayrollVariable.SourceType.LEAVE:
                    value, trace = _leave_value(variable, facts, employee_id)
                elif variable.source_type == PayrollVariable.SourceType.OVERTIME:
                    value = as_decimal(facts["overtime"].get(employee_id, ZERO))
                    trace = {"source": variable.source_type, "metric": variable.overtime_metric}
                elif variable.source_type == PayrollVariable.SourceType.FORMULA:
                    value = safe_formula(variable.formula, {**values, "VARIABLE": values})
                elif variable.source_type == PayrollVariable.SourceType.SQL:
                    value = as_decimal(variable.fallback_value or ZERO)
                    trace = {
                        "source": variable.source_type,
                        "runtime": "configuration_only",
                        "fallback": str(value),
                    }
                else:
                    value = as_decimal(variable.value)
            except (ValidationError, ArithmeticError, ValueError) as exc:
                errors[employee_id].append(f"{variable.code}: {exc}")
                value = ZERO
                trace = {"source": variable.source_type, "error": str(exc)}
            values[variable.code] = value
            resolved[employee_id].append({
                "variable": variable, "sequence": variable.sequence, "code": variable.code,
                "name": variable.name, "variable_kind": variable.variable_kind,
                "source_type": variable.source_type, "unit": variable.unit, "value": value,
                "hours": value if variable.unit == PayrollVariable.Unit.HOURS else ZERO,
                "amount": value, "visible_in_payslip": variable.visible_in_payslip,
                "calculation_trace": trace,
            })
    return resolved, errors, facts


def synthetic_payload(code, name, group, amount, source_model, source_id, sequence):
    return {
        "component": None, "sequence": sequence, "component_code": code, "name": name,
        "line_group": group, "component_category": "allowance" if group == "earning" else group,
        "payslip_category": "income" if group == "earning" else "deduction",
        "contribution_category": "none", "show_on_printout": True,
        "is_employer_borne": False, "source_model": source_model, "source_id": source_id,
        "quantity": Decimal("1"), "rate": Decimal("1"), "amount": money(amount),
        "calculation_trace": {"source": source_model},
    }


def build_payroll_batch(run, employee_ids, snapshots, encashments, overtime_amounts):
    """Resolve a bounded employee batch without per-employee ORM queries."""
    employee_ids = list(employee_ids)
    date_start, date_end = payroll_run_dates(run)
    snapshot_ids = [item.pk for item in snapshots.values() if item]
    cnb_lines = defaultdict(list)
    for row in CompensationBenefitLine.objects.filter(
        benefit_id__in=snapshot_ids,
    ).select_related("component__salary_category").order_by("benefit_id", "sequence", "pk"):
        cnb_lines[row.benefit_id].append(row)

    package_ids = {
        item.contract.salary_package_id for item in snapshots.values()
        if item and item.contract_id and item.contract.salary_package_id
    }
    if run.salary_package_id:
        package_ids.add(run.salary_package_id)
    package_lines = defaultdict(list)
    for row in SalaryPackageLine.objects.filter(
        salary_package_id__in=package_ids, component__active=True,
    ).select_related(
        "component__percentage_base_component", "component__payroll_variable", "component__salary_category"
    ).prefetch_related(
        "component__payslip_types", "component__employee_categories", "component__departments",
        "component__job_positions", "component__contracts",
    ):
        package_lines[row.salary_package_id].append(row.component)

    flexible_lines = []
    if run.payslip_type_id and run.payslip_type.is_flexible:
        flexible_lines = list(
            PayrollRunFlexibleLine.objects.filter(payroll_run=run)
            .select_related(
                "component__percentage_base_component", "component__payroll_variable", "component__salary_category"
            )
            .prefetch_related(
                "component__payslip_types", "component__employee_categories", "component__departments",
                "component__job_positions", "component__contracts",
            )
            .order_by("sequence", "pk")
            .iterator(chunk_size=200)
        )

    from .bonus_payroll import bonus_lines_for_payroll

    bonus_by_employee = defaultdict(list)
    for bonus_line in bonus_lines_for_payroll(run, employee_ids):
        bonus_by_employee[bonus_line.employee_id].append(bonus_line)

    from .payroll_transactions import payroll_transaction_sources

    transaction_by_employee, transaction_errors = payroll_transaction_sources(run, employee_ids)

    paid_component_ids = defaultdict(set)
    prior_lines = PayslipLine.objects.filter(
        employee_id__in=employee_ids,
        payslip__company_id=run.company_id,
        payslip__period_start=date_start,
        payslip__period_end=date_end,
        salary_component_id__isnull=False,
    ).exclude(
        payslip__status__in={Payslip.Status.CANCELLED, Payslip.Status.REJECTED},
    ).exclude(
        payslip__payroll_run=run,
    )
    if not (run.payslip_type_id and run.payslip_type.is_flexible):
        prior_lines = prior_lines.filter(payslip__is_flexible=True)
    for employee_id, component_id in prior_lines.order_by().values_list("employee_id", "salary_component_id"):
        paid_component_ids[employee_id].add(component_id)

    variables, variable_errors, facts = resolve_variables(run, employee_ids)
    results = {}
    for employee_id in employee_ids:
        snapshot = snapshots.get(employee_id)
        issues = [
            *variable_errors.get(employee_id, []),
            *transaction_errors.get(employee_id, []),
        ]
        components, amounts = [], {}
        if not snapshot:
            issues.append("No approved effective compensation snapshot.")
        else:
            detailed = cnb_lines.get(snapshot.pk, [])
            detailed_by_component = {row.component_id: row for row in detailed if row.component_id}
            is_flexible = bool(run.payslip_type_id and run.payslip_type.is_flexible)
            employee = facts["employees"][employee_id]
            contract = snapshot.contract if snapshot.contract_id else None
            variable_values = {
                **_builtin_variable_values(run, employee, contract, facts),
                **{row["code"]: row["value"] for row in variables.get(employee_id, [])},
            }
            if not is_flexible:
                for row in detailed:
                    if not row.component_id:
                        if row.category == CompensationBenefitLine.Category.BASIC and row.amount:
                            basic_amount, proration_trace = _prorated_legacy_basic(
                                run,
                                employee,
                                contract,
                                facts,
                                variable_values,
                                row.amount,
                            )
                            basic_payload = synthetic_payload(
                                "BASIC_SALARY",
                                row.label or "Basic Salary",
                                PayslipLine.LineGroup.EARNING,
                                basic_amount,
                                row._meta.label_lower,
                                row.pk,
                                row.sequence,
                            )
                            basic_payload["component_category"] = SalaryComponent.Category.BASIC
                            basic_payload["calculation_trace"] = {
                                "source": "compensation_benefit",
                                **proration_trace,
                            }
                            components.append(basic_payload)
                            amounts["BASIC"] = basic_amount
                            amounts["BASIC_SALARY"] = basic_amount
                        continue
                    if row.component_id in paid_component_ids[employee_id]:
                        continue
                    payload = component_payload(
                        row.component, row.amount, row._meta.label_lower, row.pk,
                        {"source": "compensation_benefit"},
                    )
                    components.append(payload)
                    amounts[row.component.code] = payload["amount"]
            package_id = run.salary_package_id or (snapshot.contract.salary_package_id if snapshot.contract_id else None)
            selected_rows = flexible_lines if is_flexible else package_lines.get(package_id, [])
            if not detailed and not is_flexible and snapshot.basic_salary:
                basic_amount, proration_trace = _prorated_legacy_basic(
                    run,
                    employee,
                    contract,
                    facts,
                    variable_values,
                    snapshot.basic_salary,
                )
                basic_payload = synthetic_payload(
                    "BASIC_SALARY",
                    "Basic Salary",
                    PayslipLine.LineGroup.EARNING,
                    basic_amount,
                    snapshot._meta.label_lower,
                    snapshot.pk,
                    10,
                )
                basic_payload["component_category"] = SalaryComponent.Category.BASIC
                basic_payload["calculation_trace"] = {
                    "source": snapshot._meta.label_lower,
                    **proration_trace,
                }
                components.append(basic_payload)
                amounts["BASIC"] = basic_amount
                amounts["BASIC_SALARY"] = basic_amount
            if is_flexible and not selected_rows:
                issues.append("Flexible Payroll requires at least one selected salary component.")
            selected_component_count = len(components)
            for selected in selected_rows:
                component = selected.component if is_flexible else selected
                if component.code in amounts:
                    continue
                if component.pk in paid_component_ids[employee_id]:
                    continue
                try:
                    formula_context = _formula_context(
                        run,
                        employee,
                        contract,
                        snapshot,
                        facts,
                        variable_values,
                        amounts,
                        components,
                        overtime_amounts.get(employee_id, facts["overtime_fee"].get(employee_id, ZERO)),
                    )
                    if not _component_applies(
                        component,
                        run,
                        employee,
                        contract,
                        formula_context,
                    ):
                        continue
                    compensation_line = detailed_by_component.get(component.pk)
                    if compensation_line:
                        amount = compensation_line.amount
                    elif component.computation_mode == SalaryComponent.ComputationMode.FIXED:
                        amount = selected.amount if is_flexible else component.default_amount
                    elif component.computation_mode == SalaryComponent.ComputationMode.PERCENTAGE:
                        base = component.percentage_base_component.code if component.percentage_base_component_id else ""
                        amount = amounts.get(base, ZERO) * component.percentage / Decimal("100")
                    elif component.computation_mode == SalaryComponent.ComputationMode.PAYROLL_RUN:
                        amount = variable_values.get(component.payroll_variable.code, ZERO) if component.payroll_variable_id else ZERO
                    elif component.computation_mode == SalaryComponent.ComputationMode.FORMULA:
                        amount = safe_formula(component.formula, formula_context)
                    elif component.computation_mode == SalaryComponent.ComputationMode.ADVANCED_SCRIPT:
                        amount = evaluate_advanced_script(component.advanced_script, formula_context)
                    else:
                        raise ValidationError("Unsupported salary component computation mode.")
                except (ValidationError, ArithmeticError, ValueError) as exc:
                    issues.append(f"{component.code}: {exc}")
                    amount = ZERO
                payload = component_payload(
                    component,
                    amount,
                    compensation_line._meta.label_lower if compensation_line else component._meta.label_lower,
                    compensation_line.pk if compensation_line else component.pk,
                    {
                        "mode": component.computation_mode,
                        "flexible_snapshot": str(selected.amount) if is_flexible else "",
                    },
                )
                components.append(payload)
                amounts[component.code] = payload["amount"]
            if is_flexible and selected_rows and len(components) == selected_component_count:
                issues.append("All selected Flexible Payroll components are inapplicable or already paid.")
            if not detailed and not is_flexible and not selected_rows:
                for code, name, group, amount, sequence in (
                    ("ALLOWANCE", "Allowance", "earning", snapshot.allowance_amount, 20),
                    ("DEDUCTION", "Deduction", "deduction", snapshot.deduction_amount, 30),
                ):
                    if amount:
                        payload = synthetic_payload(
                            code, name, group, amount, snapshot._meta.label_lower, snapshot.pk, sequence,
                        )
                        components.append(payload)
        for code, name, amount, sequence in (
            ("LEAVE_ENCASHMENT", "Leave Encashment", encashments.get(employee_id, ZERO), 901),
            ("OVERTIME", "Overtime", overtime_amounts.get(employee_id, ZERO), 902),
        ):
            if amount:
                components.append(synthetic_payload(code, name, "earning", amount, "payroll_run", run.pk, sequence))
        for bonus_line in bonus_by_employee.get(employee_id, []):
            components.append(synthetic_payload(
                "BONUS",
                bonus_line.bonus_payslip.name,
                "earning",
                bonus_line.bonus_amount,
                bonus_line._meta.label_lower,
                bonus_line.pk,
                880 + bonus_line.pk,
            ))
        grouped_sources = {}
        for source_row in transaction_by_employee.get(employee_id, []):
            source = source_row["source"]
            key = (source_row["component"].pk, source._meta.label_lower)
            group = grouped_sources.setdefault(key, {
                "component": source_row["component"],
                "amount": ZERO,
                "sources": [],
            })
            group["amount"] += source_row["amount"]
            group["sources"].append({
                "model": source._meta.label_lower,
                "id": source.pk,
                "amount": str(money(source_row["amount"])),
                "label": source_row["name"],
            })
        for group in grouped_sources.values():
            refs = group["sources"]
            payload = component_payload(
                group["component"],
                group["amount"],
                refs[0]["model"],
                refs[0]["id"] if len(refs) == 1 else None,
                {
                    "source": refs[0]["model"],
                    "sources": refs,
                },
            )
            components.append(payload)
        earnings = sum((row["amount"] for row in components if row["line_group"] == "earning"), ZERO)
        deductions = sum((
            row["amount"] for row in components
            if row["line_group"] in {"deduction", "tax"} and not row["is_employer_borne"]
        ), ZERO)
        contributions = sum((
            row["amount"] for row in components
            if row["line_group"] == "contribution" or row["is_employer_borne"]
        ), ZERO)
        gross = earnings + contributions
        net = earnings - deductions
        for row in components:
            if row["line_group"] == PayslipLine.LineGroup.TAKE_HOME_PAY:
                row["amount"] = money(net)
                row["calculation_trace"] = {
                    **row["calculation_trace"],
                    "take_home_pay_summary": True,
                }
        if net < 0:
            issues.append("Net pay cannot be negative.")
        basic = sum((
            row["amount"] for row in components
            if row["line_group"] == PayslipLine.LineGroup.EARNING
            and (
                row["component_category"] == SalaryComponent.Category.BASIC
                or row["component_code"] in {"BASIC", "BASIC_SALARY"}
            )
        ), ZERO)
        results[employee_id] = {
            "components": sorted(components, key=lambda row: (row["sequence"], row["component_code"])),
            "variables": variables.get(employee_id, []), "earnings": money(earnings), "gross": money(gross),
            "basic": money(basic),
            "deductions": money(deductions), "contributions": money(contributions),
            "net": money(net), "issues": issues,
        }
    from .payroll_hooks import run_payroll_extension_hooks

    return run_payroll_extension_hooks("calculate_batch", run, employee_ids, results)
