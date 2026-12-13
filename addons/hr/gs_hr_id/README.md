# GS HR Indonesia boundary

This add-on owns every Indonesia-specific payroll model, calculation, tax
reference, seed, workflow, access registration, route, and UI template.

`modules/hr` may expose country-neutral extension registries only. It must not
name or implement PTKP, PPh21, TER, previous-employer tax, or another Indonesia
payroll concept. `tests_architecture.py` enforces that integration boundary.

Migrations belong to `addons/hr/gs_hr_id/migrations` and are created only after
the model, service, workflow, and UI contracts are complete.

`PARITY.md` is the auditable feature ledger. Any `DEFERRED` or `NOT VERIFIED`
row means the add-on must not be described as HMX 1:1 parity.
