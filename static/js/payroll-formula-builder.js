(() => {
  "use strict";

  const form = document.getElementById("entity-main-form");
  if (!form) return;

  const groups = [
    {
      label: "Contract",
      tokens: ["CONTRACT.wage", "CONTRACT.wage_daily", "CONTRACT.wage_hourly", "CONTRACT.total_allowance"],
    },
    {
      label: "References",
      tokens: ["COMPONENT.CODE", "VARIABLE.CODE", "ALLOWANCE.CODE", "CATEGORIES.CODE", "LOCATION_DAYS.CODE"],
    },
    { label: "Operators", tokens: ["+", "-", "*", "/", "%", "(", ")", ",", ">", ">=", "<", "<=", "==", "!="] },
    { label: "Logic & limits", tokens: ["IF(", "AND(", "OR(", "NOT(", "MIN(", "MAX(", "ABS(", "ROUND(", "COALESCE("] },
    { label: "Payroll totals", tokens: ["TOTAL_BY_CATEGORY(\"CODE\")", "ALLOWANCE_TOTAL", "OVERTIME_FEE()", "OVERTIME_MEAL()"] },
  ];

  const examples = [
    ["10% of BASIC", "COMPONENT.BASIC * 0.10", "Use a component code that appears earlier in the package sequence."],
    ["Conditional allowance", "IF(COMPONENT.BASIC >= 10000000, 500000, 250000)", "IF(condition, value_if_true, value_if_false)."],
    ["Category total", "TOTAL_BY_CATEGORY(\"ALLOWANCE\")", "Salary category codes must exist and be active."],
    ["Daily absence deduction", "VARIABLE.COUNT_ABSENT * CONTRACT.wage_daily", "Replace COUNT_ABSENT with an active payroll variable code."],
  ];

  const tokenize = (value) => String(value || "").match(/(?:[A-Za-z_][A-Za-z0-9_.]*\(\"[^\"]*\"\)|[A-Za-z_][A-Za-z0-9_.]*|\d+(?:\.\d+)?|>=|<=|==|!=|[-+*/%,()<>])/g) || [];
  const isDisabled = (input) => input.disabled || input.readOnly;

  const create = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  const insertAtCursor = (input, value, cursorOffset = value.length) => {
    const start = input.selectionStart ?? input.value.length;
    const end = input.selectionEnd ?? input.value.length;
    const before = input.value.slice(0, start);
    const after = input.value.slice(end);
    const separatorBefore = before && !/[\s(,]$/.test(before) ? " " : "";
    const separatorAfter = after && !/^[\s),]/.test(after) ? " " : "";
    input.value = `${before}${separatorBefore}${value}${separatorAfter}${after}`;
    const cursor = before.length + separatorBefore.length + cursorOffset;
    input.setSelectionRange(cursor, cursor);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  };

  const builderFields = form.querySelectorAll("[data-formula-builder='true']");
  builderFields.forEach((input) => {
    if (input.dataset.formulaBuilderReady === "true") return;
    input.dataset.formulaBuilderReady = "true";
    const wrapper = input.closest(".field");
    if (!wrapper) return;

    const builder = create("section", "formula-builder");
    builder.setAttribute("aria-label", "Formula Builder");
    const header = create("div", "formula-builder-header");
    header.append(create("strong", "", "Formula Builder"));
    header.append(create("span", "", "Tokens are inserted into the expression below."));
    builder.append(header);

    const searchRow = create("div", "formula-builder-search");
    const search = create("input", "form-control");
    search.type = "search";
    search.placeholder = "Search tokens";
    search.setAttribute("aria-label", "Search formula tokens");
    const clearSearch = create("button", "btn btn-secondary");
    clearSearch.type = "button";
    clearSearch.textContent = "Clear";
    searchRow.append(search, clearSearch);
    builder.append(searchRow);

    const groupsNode = create("div", "formula-builder-groups");
    builder.append(groupsNode);
    const canvas = create("div", "formula-builder-canvas");
    builder.append(canvas);
    const preview = create("code", "formula-builder-preview");
    builder.append(preview);

    const details = create("details", "formula-builder-examples");
    const summary = create("summary", "", "Formula examples");
    details.append(summary);
    examples.forEach(([title, expression, note]) => {
      const example = create("div", "formula-builder-example");
      example.append(create("strong", "", title), create("code", "", expression), create("span", "", note));
      details.append(example);
    });
    builder.append(details);
    wrapper.append(builder);

    const render = () => {
      const disabled = isDisabled(input);
      builder.setAttribute("aria-disabled", disabled ? "true" : "false");
      canvas.replaceChildren();
      const tokens = tokenize(input.value);
      if (!tokens.length) canvas.append(create("span", "formula-builder-empty", "Click a token to start building the formula."));
      tokens.forEach((token, index) => {
        const chip = create("span", "formula-builder-chip", token);
        const remove = create("button", "formula-builder-chip-remove", "×");
        remove.type = "button";
        remove.title = `Remove ${token}`;
        remove.disabled = disabled;
        remove.addEventListener("click", () => {
          if (isDisabled(input)) return;
          const next = tokens.slice(0, index).concat(tokens.slice(index + 1)).join(" ");
          input.value = next;
          input.dispatchEvent(new Event("input", { bubbles: true }));
          input.dispatchEvent(new Event("change", { bubbles: true }));
          render();
        });
        chip.append(remove);
        canvas.append(chip);
      });
      preview.textContent = input.value.trim() || "Expression preview";
      Array.from(groupsNode.querySelectorAll("button")).forEach((button) => {
        button.disabled = disabled;
      });
    };

    const renderGroups = () => {
      const query = search.value.trim().toLowerCase();
      groupsNode.replaceChildren();
      groups.forEach((group) => {
        const tokens = group.tokens.filter((token) => !query || `${group.label} ${token}`.toLowerCase().includes(query));
        if (!tokens.length) return;
        const groupNode = create("div", "formula-builder-group");
        groupNode.append(create("span", "formula-builder-group-title", group.label));
        const tokenList = create("div", "formula-builder-tokens");
        tokens.forEach((token) => {
          const button = create("button", "formula-builder-token", token);
          button.type = "button";
          button.addEventListener("click", () => {
            if (isDisabled(input)) return;
            if (token.endsWith("(")) {
              insertAtCursor(input, `${token})`, token.length);
            } else {
              insertAtCursor(input, token);
            }
            render();
          });
          tokenList.append(button);
        });
        groupNode.append(tokenList);
        groupsNode.append(groupNode);
      });
      if (!groupsNode.children.length) groupsNode.append(create("span", "formula-builder-empty", "No matching formula tokens."));
      render();
    };

    search.addEventListener("input", renderGroups);
    clearSearch.addEventListener("click", () => {
      search.value = "";
      renderGroups();
      search.focus();
    });
    input.addEventListener("input", render);
    input.addEventListener("change", render);
    new MutationObserver(render).observe(input, { attributes: true, attributeFilter: ["disabled", "readonly"] });
    renderGroups();
  });
})();
