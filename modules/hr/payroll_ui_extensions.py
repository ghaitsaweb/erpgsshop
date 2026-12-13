from django.core.exceptions import ImproperlyConfigured


_PAYSLIP_UI_EXTENSIONS = {}


def register_payslip_ui_extension(key, *, tabs, context_provider, sequence=100):
    """Register one idempotent add-on contribution to the payslip detail UI."""
    if not isinstance(key, str) or not key.strip():
        raise ImproperlyConfigured("Payslip UI extension key must be a non-empty string.")
    if not callable(context_provider):
        raise ImproperlyConfigured(f"Payslip UI extension '{key}' context provider must be callable.")
    if not isinstance(sequence, int):
        raise ImproperlyConfigured(f"Payslip UI extension '{key}' sequence must be an integer.")
    normalized_tabs = tuple(dict(tab) for tab in tabs)
    tab_keys = set()
    for tab in normalized_tabs:
        missing = {field for field in ("key", "label", "template") if not tab.get(field)}
        if missing:
            raise ImproperlyConfigured(
                f"Payslip UI extension '{key}' tab is missing: {', '.join(sorted(missing))}."
            )
        if tab["key"] in tab_keys:
            raise ImproperlyConfigured(
                f"Payslip UI extension '{key}' duplicates tab key '{tab['key']}'."
            )
        tab_keys.add(tab["key"])
    definition = {
        "tabs": normalized_tabs,
        "context_provider": context_provider,
        "sequence": sequence,
    }
    existing = _PAYSLIP_UI_EXTENSIONS.get(key)
    if existing is not None:
        if existing != definition:
            raise ImproperlyConfigured(f"Payslip UI extension '{key}' is already registered differently.")
        return
    _PAYSLIP_UI_EXTENSIONS[key] = definition


def payslip_ui_extension_context(request, payslip, base_context):
    merged = {}
    visible_tabs = []
    tab_owners = {}
    definitions = sorted(
        _PAYSLIP_UI_EXTENSIONS.items(),
        key=lambda item: (item[1]["sequence"], item[0]),
    )
    for key, definition in definitions:
        contributed = definition["context_provider"](request, payslip, base_context)
        if not isinstance(contributed, dict):
            raise ImproperlyConfigured(f"Payslip UI extension '{key}' must return a dictionary.")
        overlap = (set(base_context) | set(merged)).intersection(contributed)
        if overlap:
            raise ImproperlyConfigured(
                f"Payslip UI extension '{key}' duplicates context keys: {', '.join(sorted(overlap))}."
            )
        merged.update(contributed)
        for raw_tab in definition["tabs"]:
            tab = dict(raw_tab)
            visibility_key = tab.pop("visibility_key", None)
            if visibility_key is not None and visibility_key not in contributed:
                raise ImproperlyConfigured(
                    f"Payslip UI extension '{key}' did not provide visibility key '{visibility_key}'."
                )
            if visibility_key is not None and not contributed.get(visibility_key):
                continue
            existing_owner = tab_owners.get(tab["key"])
            if existing_owner is not None:
                raise ImproperlyConfigured(
                    f"Payslip tab '{tab['key']}' is registered by both '{existing_owner}' and '{key}'."
                )
            tab_owners[tab["key"]] = key
            visible_tabs.append(tab)

    active_key = request.GET.get("tab", "")
    active_tab = next((tab for tab in visible_tabs if tab["key"] == active_key), None)
    return {
        **merged,
        "payroll_extension_tabs": visible_tabs,
        "payroll_extension_active_template": active_tab.get("template") if active_tab else "",
    }
