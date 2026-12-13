"""Installed add-on hooks for payroll accounting and settlement."""

from django.core.exceptions import ImproperlyConfigured


_HOOKS = {}
_EXTENSION_HOOKS = {
    "pre_preview": {},
    "calculate_batch": {},
    "generated_batch": {},
    "before_approve": {},
}


def _hook_definition(owner, callback, sequence):
    if not isinstance(owner, str) or not owner.strip():
        raise ImproperlyConfigured("Payroll hook owner must be a non-empty string.")
    if not callable(callback):
        raise ImproperlyConfigured(f"Payroll hook for '{owner}' must be callable.")
    if not isinstance(sequence, int):
        raise ImproperlyConfigured(f"Payroll hook sequence for '{owner}' must be an integer.")
    return {"owner": owner, "callback": callback, "sequence": sequence}


def register_payroll_hook(owner, event, callback, *, sequence=100):
    """Register one exclusive payroll integration, tagged by its add-on owner."""
    if event not in {"approve", "prepare_disbursement", "disburse"}:
        raise ImproperlyConfigured(f"Unknown payroll hook: {event}")
    definition = _hook_definition(owner, callback, sequence)
    existing = _HOOKS.get(event)
    if existing is not None:
        if existing != definition:
            raise ImproperlyConfigured(
                f"Payroll hook '{event}' is already owned by '{existing['owner']}'."
            )
        return
    _HOOKS[event] = definition


def run_payroll_hook(event, *args, **kwargs):
    definition = _HOOKS.get(event)
    if definition is None:
        return None
    return definition["callback"](*args, **kwargs)


def register_payroll_extension_hook(owner, event, callback, *, sequence=100):
    """Register one deterministic additive hook without coupling core to an add-on."""
    if event not in _EXTENSION_HOOKS:
        raise ImproperlyConfigured(f"Unknown payroll extension hook: {event}")
    definition = _hook_definition(owner, callback, sequence)
    existing = _EXTENSION_HOOKS[event].get(owner)
    if existing is not None:
        if existing != definition:
            raise ImproperlyConfigured(
                f"Payroll extension hook '{event}' for '{owner}' is already registered differently."
            )
        return
    _EXTENSION_HOOKS[event][owner] = definition


def run_payroll_extension_hooks(event, *args, **kwargs):
    if event not in _EXTENSION_HOOKS:
        raise ImproperlyConfigured(f"Unknown payroll extension hook: {event}")
    result = args[-1] if event == "calculate_batch" and args else None
    definitions = sorted(
        _EXTENSION_HOOKS[event].values(),
        key=lambda definition: (definition["sequence"], definition["owner"]),
    )
    for definition in definitions:
        callback_result = definition["callback"](*args, **kwargs)
        if event == "calculate_batch" and callback_result is not None:
            result = callback_result
            args = (*args[:-1], result)
    return result
