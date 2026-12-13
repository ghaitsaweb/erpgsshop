(() => {
  const form = document.getElementById("entity-main-form");
  if (!form) return;

  const wrapper = (name) => form.querySelector(`[data-dev-field="${name}"]`);
  const input = (name) => form.elements.namedItem(name);
  const controls = (fieldInput) => Array.from(fieldInput instanceof RadioNodeList ? fieldInput : [fieldInput]);
  const setFieldVisibility = (name, visible) => {
    const fieldWrapper = wrapper(name);
    const fieldInput = input(name);
    if (!fieldWrapper || !fieldInput) return;
    fieldWrapper.hidden = !visible;
    controls(fieldInput).forEach((control) => {
      control.disabled = !visible;
    });
  };
  const toggleFields = (names, visibleName) => {
    names.forEach((name) => {
      setFieldVisibility(name, name === visibleName);
    });
  };

  const selectionMode = input("selection_mode");
  if (selectionMode) {
    const targetFields = {
      employee: "selected_employees",
      department: "selected_departments",
      job_position: "selected_job_positions",
      employee_tag: "selected_employee_categories",
    };
    const updateSelection = () => toggleFields(Object.values(targetFields), targetFields[selectionMode.value]);
    selectionMode.addEventListener("change", updateSelection);
    updateSelection();
  }

  const applyOn = input("apply_on");
  if (applyOn) {
    const targetFields = {
      tags: "employee_categories",
      departments: "departments",
      jobs: "job_positions",
      contracts: "contracts",
      condition: "condition_expression",
    };
    const updateApplicability = () => toggleFields(Object.values(targetFields), targetFields[applyOn.value]);
    applyOn.addEventListener("change", updateApplicability);
    updateApplicability();
  }

  const computationMode = input("computation_mode");
  if (computationMode) {
    const modeFields = {
      fixed: ["default_amount"],
      percentage: ["percentage", "percentage_base_component"],
      formula: ["formula"],
      advanced_script: ["advanced_script"],
      payroll_run: ["payroll_variable", "formula"],
    };
    const allFields = [...new Set(Object.values(modeFields).flat())];
    const updateComputation = () => {
      const visible = new Set(modeFields[computationMode.value] || []);
      allFields.forEach((name) => {
        setFieldVisibility(name, visible.has(name));
      });
    };
    computationMode.addEventListener("change", updateComputation);
    updateComputation();
  }

  const componentCategory = input("category");
  const payslipCategory = input("payslip_category");
  if (componentCategory && payslipCategory) {
    const matrix = {
      basic: { allowed: ["income", "take_home_pay"] },
      allowance: { allowed: ["income", "take_home_pay"] },
      other: { allowed: ["income", "take_home_pay"] },
      deduction: { allowed: ["deduction"], fallback: "deduction" },
      tax: { allowed: ["income", "deduction", "take_home_pay"] },
      contribution: { allowed: ["income", "deduction", "take_home_pay"], fallback: "deduction" },
      others: { allowed: ["income", "deduction", "take_home_pay"], fallback: "income" },
    };
    const updateCategoryMatrix = () => {
      const spec = matrix[componentCategory.value];
      if (!spec) return;
      Array.from(payslipCategory.options).forEach((option) => {
        option.hidden = !spec.allowed.includes(option.value);
        option.disabled = !spec.allowed.includes(option.value);
      });
      if (!spec.allowed.includes(payslipCategory.value)) {
        payslipCategory.value = spec.fallback || spec.allowed[0];
      }
      setFieldVisibility("payslip_category", !["basic", "allowance", "other"].includes(componentCategory.value));
    };
    const applyCategoryDefaults = () => {
      const defaults = {
        basic: { taxable: true, contributionBase: false, contributionCategory: "none" },
        allowance: { taxable: true, contributionBase: false, contributionCategory: "none" },
        other: { taxable: true, contributionBase: false, contributionCategory: "none" },
        deduction: { taxable: false, contributionBase: false, contributionCategory: "none" },
        tax: { taxable: false, contributionBase: false, contributionCategory: "none" },
        contribution: { taxable: false, contributionBase: true, contributionCategory: "other" },
        others: { taxable: false, contributionBase: false, contributionCategory: "none" },
      }[componentCategory.value];
      if (!defaults) return;
      const taxableInput = input("taxable");
      const contributionBaseInput = input("include_in_contribution_base");
      const contributionCategoryInput = input("contribution_category");
      if (taxableInput) {
        taxableInput.checked = defaults.taxable;
        taxableInput.dispatchEvent(new Event("change"));
      }
      if (contributionBaseInput) contributionBaseInput.checked = defaults.contributionBase;
      if (contributionCategoryInput) contributionCategoryInput.value = defaults.contributionCategory;
    };
    componentCategory.addEventListener("change", () => {
      applyCategoryDefaults();
      updateCategoryMatrix();
      componentCategory.dispatchEvent(new CustomEvent("payroll-category-updated"));
    });
    payslipCategory.addEventListener("change", () => {
      const taxableInput = input("taxable");
      if (taxableInput && componentCategory.value === "contribution" && payslipCategory.value === "income") {
        taxableInput.checked = true;
        taxableInput.dispatchEvent(new Event("change"));
      }
    });
    updateCategoryMatrix();
  }

  const taxable = input("taxable");
  if (taxable) {
    const updateTax = () => setFieldVisibility("tax_method", taxable.checked);
    taxable.addEventListener("change", updateTax);
    updateTax();
  }

  const contributionBase = input("include_in_contribution_base");
  if (componentCategory && contributionBase) {
    const updateContribution = () => setFieldVisibility(
      "contribution_category",
      componentCategory.value === "contribution" && contributionBase.checked,
    );
    componentCategory.addEventListener("change", updateContribution);
    componentCategory.addEventListener("payroll-category-updated", updateContribution);
    contributionBase.addEventListener("change", updateContribution);
    updateContribution();
  }

  const variableSource = input("source_type");
  if (variableSource && input("calendar_metric")) {
    const sourceFields = {
      calendar: ["calendar_metric", "period_reference", "period_cutoff"],
      attendance: [
        "attendance_metric", "attendance_numeric_field", "attendance_status",
        "attendance_status_category", "attendance_count_logic", "compare_against",
        "exclude_weekends", "exclude_public_holidays",
      ],
      leave: ["leave_metric", "leave_type", "auto_generate_from_leave_type_code"],
      overtime: ["overtime_metric", "period_reference"],
      formula: ["formula"],
      sql: ["query_label", "expected_result", "output_column", "fallback_value", "sql_query"],
    };
    const allSourceFields = [...new Set(Object.values(sourceFields).flat())];
    const attendanceMetric = input("attendance_metric");
    const updateVariableSource = () => {
      const visible = new Set(sourceFields[variableSource.value] || []);
      allSourceFields.forEach((name) => setFieldVisibility(name, visible.has(name)));
      if (variableSource.value === "attendance" && attendanceMetric) {
        setFieldVisibility("attendance_numeric_field", attendanceMetric.value === "sum_numeric_field");
        setFieldVisibility("attendance_count_logic", attendanceMetric.value !== "sum_numeric_field");
      }
    };
    variableSource.addEventListener("change", updateVariableSource);
    if (attendanceMetric) attendanceMetric.addEventListener("change", updateVariableSource);
    updateVariableSource();
  }

  const payslipType = input("payslip_type");
  if (payslipType && input("final_run")) {
    const flexibleIds = new Set(
      (payslipType.dataset.flexiblePayslipTypeIds || "")
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean),
    );
    const updatePayslipType = () => {
      const isFlexible = flexibleIds.has(String(payslipType.value));
      setFieldVisibility("salary_package", isFlexible);
      setFieldVisibility("is_final_computation", isFlexible);
      setFieldVisibility("final_run", !isFlexible);
    };
    payslipType.addEventListener("change", updatePayslipType);
    updatePayslipType();
  }

  const payrollProgress = document.getElementById("payroll-run-progress");
  if (payrollProgress) {
    const statusUrl = payrollProgress.dataset.payrollStatusUrl;
    const initialState = payrollProgress.dataset.payrollInitialState;
    let failures = 0;
    const poll = async () => {
      try {
        const response = await fetch(statusUrl, {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        });
        if (!response.ok) throw new Error(`Payroll status request failed (${response.status})`);
        const payload = await response.json();
        failures = 0;
        payrollProgress.textContent = payload.message;
        if (!payload.processing || payload.state !== initialState) {
          window.location.reload();
          return;
        }
        window.setTimeout(poll, 2000);
      } catch (_error) {
        failures += 1;
        if (failures < 5) window.setTimeout(poll, 3000);
      }
    };
    window.setTimeout(poll, 1000);
  }
})();
