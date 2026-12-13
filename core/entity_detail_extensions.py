from django.core.exceptions import ImproperlyConfigured


_ENTITY_DETAIL_EXTENSIONS = {}
_LIST_CONTEXT_KEYS = {"detail_sections", "detail_tables", "record_links"}


def register_entity_detail_extension(owner, entity, context_provider, *, sequence=100):
    """Register one owner-tagged, idempotent contribution to an entity detail page."""
    if not isinstance(owner, str) or not owner.strip():
        raise ImproperlyConfigured("Entity detail extension owner must be a non-empty string.")
    if not isinstance(entity, str) or not entity.strip():
        raise ImproperlyConfigured("Entity detail extension target must be a non-empty string.")
    if not callable(context_provider):
        raise ImproperlyConfigured(
            f"Entity detail extension '{owner}' for '{entity}' must provide a callable."
        )
    if not isinstance(sequence, int):
        raise ImproperlyConfigured(
            f"Entity detail extension '{owner}' for '{entity}' must use an integer sequence."
        )
    definition = {"provider": context_provider, "sequence": sequence}
    registry = _ENTITY_DETAIL_EXTENSIONS.setdefault(entity, {})
    existing = registry.get(owner)
    if existing is not None:
        if existing != definition:
            raise ImproperlyConfigured(
                f"Entity detail extension '{owner}' for '{entity}' is already registered differently."
            )
        return
    registry[owner] = definition


def entity_detail_extension_context(request, entity, instance, base_context=None):
    """Merge deterministic add-on detail context without allowing scalar overwrites."""
    merged = dict(base_context or {})
    definitions = sorted(
        _ENTITY_DETAIL_EXTENSIONS.get(entity, {}).items(),
        key=lambda item: (item[1]["sequence"], item[0]),
    )
    for owner, definition in definitions:
        contributed = definition["provider"](request, instance, dict(merged))
        if not isinstance(contributed, dict):
            raise ImproperlyConfigured(
                f"Entity detail extension '{owner}' for '{entity}' must return a dictionary."
            )
        for key, value in contributed.items():
            if key in _LIST_CONTEXT_KEYS:
                if not isinstance(value, (list, tuple)):
                    raise ImproperlyConfigured(
                        f"Entity detail extension '{owner}' context '{key}' must be a list or tuple."
                    )
                merged[key] = [*merged.get(key, ()), *value]
                continue
            if key in merged:
                raise ImproperlyConfigured(
                    f"Entity detail extension '{owner}' duplicates context key '{key}'."
                )
            merged[key] = value
    return merged
