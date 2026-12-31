# HMX Construction parity audit

Reference: HMX worktree /home/yusufmjt/hmx-human-resources-port8000-latest on
192.168.0.108, user yusufmjt, inspected at commit
43a537a326974f5c38a3f27849f7a799f38a8177. The HMX tree was read-only; no
server files, Git refs, or deployment targets were changed.

## Ownership map

| HMX owner | GS Shop owner | Current state |
| --- | --- | --- |
| core_construction.models.construction_project | modules.operations.models.ConstructionProject + modules.construction.services | ADAPTED |
| core_construction.models.construction_boq | modules.construction.models.ConstructionBOQ + services.py | ADAPTED |
| core_construction.models.construction_cost_sheet | ConstructionCostSheet + services.py | ADAPTED |
| core_construction.models.construction_job_order | ConstructionJobOrder + progress/resource services | ADAPTED |
| core_construction.models.construction_quantity_survey | ConstructionQuantitySurvey + ConstructionQuantitySurveyJOSource | ADAPTED |
| core_construction.models.construction_progressive_claim | ConstructionProgressiveClaim + invoice/posting services | ADAPTED |
| core_construction.models.construction_resource_actualization | ConstructionResourceActualization + recalculation service | ADAPTED |
| core_construction.models.construction_timesheet | ConstructionTimesheet | ADAPTED |
| core_construction.models.construction_labour_cost_rate | ConstructionLabourCostRate + ConstructionLabourCostRateHistory | ADDED |
| core_construction.models.construction_upa | ConstructionUPA + ConstructionUPALine + ConstructionUPAAttachment | ADDED |
| core_construction.models.construction_cost_sheet attachment policy | ConstructionCostSheetAttachment + Cost Sheet form attachment section | ADDED |
| core_construction.services.construction_line_contract | shared labour planning contract in models.py/services.py | ADAPTED |
| core_construction.services.construction_s_curve | modules.construction.reporting.build_construction_s_curve | ADAPTED |
| core_construction.services.daily_site_reporting | modules.construction.reporting.build_construction_daily_site_report | ADAPTED |
| core_construction.services.job_order_progress | record_job_order_progress + Job Order Log Progress action | ADAPTED |
| core_construction.services.* | modules.construction.services, dashboard.py, reporting.py, procurement.py | ADAPTED |
| HMX construction JS/Vue form extensions | static/js/construction-workflow.js + generic document form | ADAPTED |

## Implemented parity slice

- HMX-compatible action names and state targets are exposed for Project,
  BOQ, Cost Sheet, Job Order, Quantity Survey, Resource Actualization,
  Progressive Claim, Budget Change, UPA, and Labour Cost Rate.
- Project completion locks and checks open Job Orders and BOQs; project cancel
  cascades cancellation to open BOQs.
- BOQ progression requires detail lines and rejects a second active BOQ for
  the same project.
- Cost Sheet start requires an active project and detail lines. Completion
  rejects running Budget Change Requests and Resource Actualizations.
- Cost Sheet Job Order generation creates linked orders from positive leaf items
  idempotently, records a persistent batch receipt, preserves remaining
  quantity, and creates a new revision when a previous generated order was
  cancelled.
- Job Order confirmation validates project/source/quantity constraints and
  creates immutable Labour Cost Rate snapshots for assigned workers.
- Quantity Survey source review records are append-only, capture approved and
  rejected quantities, and can retain uploaded evidence; survey and claim
  approval/confirmation validate lines before recalculation and invoice effects.
- Resource Actualization validation recalculates actual and variance totals.
- UPA activation requires resource lines and Labour Cost Rate overrides require
  an effective date and adjustment reason while the Job Order is executable.
- UPA duplicate-as-draft, immutable snapshot links, coefficient regeneration,
  generated resource read-only guards, and Cost Sheet Draft-only attachment
  policy are implemented.
- Detailed/Lump Sum resource input choices, P&M fields, labour planning fields,
  24-hour cap, quantity-derived labour quantity, and BCR planning snapshots are
  wired through BOQ templates, BOQ resources, Cost Sheet resources, UPA lines,
  and budget change lines.
- Job Order Log Progress supports quantity and percentage entry modes, creates
  cumulative progress logs, updates execution quantities, and stores evidence.
- Progress entry follows the HMX target-cumulative percentage contract,
  including two-decimal rounding, monotonic targets, positive quantity deltas,
  and the 5 MB PDF/XLSX/JPG/PNG evidence policy.
- BOQ Amendment copies the full WBS hierarchy and resource cost lines into the
  next Draft revision after superseding the source revision.
- Job Order transition dialogs enforce Actual Start Date, normal completion at
  100%, and Force Complete with a mandatory completion note when incomplete.
- Resource Actualization warning actions require acknowledgement for projected
  overutilization before Validate, Confirm, Submit, or Approve.
- Cost Sheet attachment index returns HMX-compatible source metadata, WBS path,
  file type, pagination, and KPIs; Timesheet Analysis exports a scoped XLSX
  report with grouped matrix and raw-line sheets.
- Generate Job Orders now exposes a selectable leaf-row preview with editable
  remaining quantities and revalidates every selected row atomically at
  confirmation.
- S-Curve is budget-weighted from current BOQ leaves and actual Job Order logs;
  Daily Site Reports aggregate progress days, labour hours, P&M hours, material
  lines, open issues, and project/customer/date filters.
- Migrations 0008_hmx_construction_lifecycle_statuses.py,
  0009_labour_cost_rate_and_upa.py, and
  0010_quantity_survey_review_audit.py are present but have not been applied
  to any server; 0011_job_order_generation_receipt.py and
  0012_construction_line_contract_and_upa_links.py are also pending.

## Evidence limits / not verified

- HMX runtime port 8000 was unavailable during the source audit, so browser
  screenshots and live RPC behavior are NOT VERIFIED.
- Browser/runtime behavior, exact approval-engine routing, and HMX-specific
  wizard presentation are NOT VERIFIED end-to-end because testing was deferred
  as requested. The equivalent server-side workflows are implemented in the
  modular GS Shop services and document registry.
- Local Django checks could not run in this workspace because Django is not
  installed and no project virtualenv is present. Syntax, diff, and static
  registry checks were run instead.

The source-level Construction parity implementation is complete for the
scoped HMX Construction behaviors above. No test, migration, deployment, or
server mutation was performed in this development pass.
