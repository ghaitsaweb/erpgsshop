# GS HR Indonesia payroll parity ledger

This ledger prevents a partial port from being described as HMX 1:1 parity.

- HMX reference: `/home/yusufmjt/hmx-human-resources-port8000-latest`
- HMX commit: `9d99d057d3fac863422e53199f6f325726454929`
- HMX owner: `hmx/module/basic/core_hr_id`
- ERP owner: `addons/hr/gs_hr_id`
- Overall status: **FUNCTIONAL IMPLEMENTATION COMPLETE — browser/deployment evidence pending before final 1:1 sign-off**
- Live database deployment gate: **NOT AUTHORIZED in this parity worktree; verified only in the preserved isolated test database**

Status meanings follow the repository parity contract: `MATCHED`, `ADAPTED`,
`DEFERRED`, and `NOT VERIFIED`.

| HMX payroll surface | HMX evidence | ERP evidence | Status | Remaining evidence or gap |
| --- | --- | --- | --- | --- |
| Physical add-on owner and dependency direction | `core_hr_id/__hmx__.py` depends on `core_hr` | `manifest.json` depends on `hr`; registrations originate in `apps.py` | MATCHED | Install/disable runtime test remains separate below. |
| Employee Indonesia tax configuration | `models/hr_employee.py`, `views/hr_employee_views.xml` | `EmployeeIndonesiaTaxProfile`, add-on detail extension with embedded tax/BPJS sections and scoped create/edit link | ADAPTED | ERP keeps the edit form add-on-owned while presenting the information directly on Employee detail. |
| Previous Employer Income workflow and attachment | `models/hr_previous_employer_tax_input.py`, matching view/tests | model, form, workflow actions, attachment endpoint | ADAPTED | Isolated DB authorization, rollback, immutability, and browser checks required. |
| Monthly PPh21 TER calculation | `models/hr_employee_payslip.py`, `tests/test_indonesia_payroll_tax_ter.py` | `services.py`, TER unit tests | ADAPTED | Full payroll-run DB scenarios and query-growth evidence required. |
| Gross, gross-up, nett, and mix treatment | HMX TER tests and payslip contribution models | `services.py`, calculation tests | ADAPTED | Compare all HMX success/failure fixtures in isolated DB. |
| Final-period annual equalization | annual summary model and previous-tax/equalization tests | annual summary model and settlement service | ADAPTED | DB state sequence, retry, rollback, accounting ordering, and query count required. |
| Immutable payslip tax snapshot | payslip and annual summary models | `PayslipIndonesiaTaxSnapshot` | ADAPTED | DB immutability and lifecycle integration tests required. |
| Payslip tax-information and annual-summary UI | replaced `hx-payslip-detail` assets | add-on-owned payslip tab templates and provider | ADAPTED | Browser comparison, responsive states, empty state, and permissions required. |
| PTKP master data | PTKP model/view/data | `TaxPTKP`, entity config, seed constants | ADAPTED | Seed migration and exact row comparison intentionally wait for final migration. |
| TER category/rate master data | TER category/rate model/view/data | `TaxTERCategory`, `TaxTERRate`, complete A/B/C constants | ADAPTED | Seed migration and DB boundary tests required. |
| Progressive tax brackets | bracket model/view/data | `IndonesiaTaxBracket`, official bracket constants | ADAPTED | Seed migration and DB boundary tests required. |
| Indonesia payroll tax settings | settings model/view/data | company-scoped settings entity with BPJS/tax limits and scoped workspace configuration | ADAPTED | ERP payroll runs are company-owned rather than branch-owned, so the HMX branch/country key is intentionally consolidated to company scope. |
| PTKP Harian Lepas | PTKP daily model/view/data/tests | `TaxPTKPDaily`, read-only entity/menu, exact HMX seed constants, validation tests | ADAPTED | Seed migration and isolated-DB overlap/permission tests remain. Repository search found no HMX payroll-engine consumer, so no unverified calculation was invented. |
| SPT Type and SPT Category | SPT type/category models/views/data | `TaxSPTType`, `TaxSPTCategory`, component mapping, exact seed rows, entity/menu configuration | ADAPTED | Browser comparison and role-specific configuration tests remain. |
| Natura tax category and salary-component behavior | natura model/view/data and salary component extension | category/mapping models, bounded calculation snapshots, payslip UI, query-growth tests | ADAPTED | Browser visual comparison and additional annual-limit lifecycle fixtures remain. |
| KPP, tax facility, tax document, tax object code | tax master models/views/data | add-on-owned models, Employee profile relations, entity config, and workspace menu | ADAPTED | HMX seed rows, embedded Employee UI, migrations, and DB permission tests remain. |
| Pesangon/UPMK settings and payslip | pesangon settings/models/views/services/data | company settings and multiplier lines, PPh21-final brackets, termination factors, versioned calculation, immutable audit, finalized core Payslip, workflow UI | ADAPTED | Browser comparison and role/company-isolation matrix remain; ERP preserves recalculation revisions instead of deleting preview rows. |
| Mass Pesangon Payslip | mass-pesangon wizard/view/tests | scoped 500-employee form, batch-native calculator, per-row setup errors, constant-query test | ADAPTED | Browser comparison and maximum-size operational timing remain. |
| Coretax BPMP/BPA1/BPA2/BP21/BP26 exports | Coretax wizard/export builder/tests | scoped report forms, ID-TKU identity model, bounded snapshot builder, XML and dependency-free OpenXML XLSX downloads | ADAPTED | Browser comparison against HMX and official Coretax schema conformance fixture remain. |
| Generate SPT and Generated SPT | SPT wizard/generated models/views/report data | bounded Generate SPT form, 1721-A1 row engine/PDF, per-year numbering, immutable version history, scoped download | ADAPTED | ERP uses a native A4 audit layout rather than the HMX A3 visual template; browser visual comparison remains. |
| BPJS Ketenagakerjaan report | BPJS wizard/export builder/tests | scoped 500-employee report form, payslip-line row builder, HMX-compatible Formulir 2 OpenXML workbook, and query-growth test | ADAPTED | Browser/print-layout comparison and maximum-size operational timing remain. |
| BPJS Kesehatan report | BPJS wizard/export builder/tests | scoped 500-employee report form, configured contribution ceiling, HMX-compatible contribution OpenXML workbook, and query-growth test | ADAPTED | Browser comparison and maximum-size operational timing remain. |
| Payroll bank transfer and history | bank-transfer wizard/model/serializer/tests | bounded five-bank generator, HMX-compatible OpenXML sheets, destination routing, immutable hashed file/line history, scoped redownload, and query-growth test | ADAPTED | Browser comparison and maximum-size operational timing remain. ERP retains downloadable files instead of HMX's temporary cache-only payload. |
| Add-on access, company isolation, and country visibility | HMX access CSV, rules, menu-country tests | registered Payroll Admin policy, organization-scoped forms/downloads, permission tests, and explicit localization add-on enablement | ADAPTED | ERP activates localization at add-on installation level instead of filtering one installed menu per company country. |
| Enable/disable boundary | HMX installable add-on contract | manifest discovery now installs Django app/routes only when `enabled`; disabled add-on remains catalogued without deleting data | MATCHED | Runtime restart is required after changing a manifest, consistent with Django app loading. |
| Tax/accounting side effects and rollback | payslip contribution/accounting behavior in HMX tests | payroll hook plus `gs_hr_accounting` authorization, immutable snapshot, failure retention, retry, accrual, and partial-disbursement tests | ADAPTED | External accounting connector/browser evidence remains environment-specific. |
| Seed/schema migrations | HMX data files and schema models | active additive migrations `0001`–`0009`, including PTKP, daily PTKP, progressive bracket, TER, SPT, Natura, Pesangon, Coretax identity, and bank-transfer audit schema | ADAPTED | Applied and tested only in the isolated test database; application database migration is intentionally not performed. |

## Mandatory completion gate

Do not change the overall status to 1:1 until all of the following are true:

1. Every authorized row above is `MATCHED` or `ADAPTED`; a `DEFERRED` row needs
   an explicit user scope decision.
2. Core contains no country/add-on imports or localization terms on its payroll
   integration surface; `tests_architecture.py` enforces this boundary.
3. Hook, UI, access, workspace, and route registrations are deterministic,
   idempotent, owner-tagged, and collision-safe.
4. Focused success, validation rollback, authorization/company isolation,
   idempotent retry, and small-versus-larger query-count tests pass in an
   isolated test database.
5. Templates and browser-visible states are compared against HMX, not only
   rendered without syntax errors.
6. Pre-commit and native Scale Guard pass on the final intended scope.
7. Only then generate, inspect, and test the final migrations and seed data.

## Current verification snapshot

13 December 2026:

- Django system check: `PASS` (0 issues).
- Country-neutral core boundary and registry unit tests: `PASS`.
- Focused payroll/add-on/core-boundary regression suite: `PASS` (127 tests).
- Generate SPT workflow, rollback, versioning, download, seed, and query-growth suite: `PASS` (8 tests, included in the 127).
- Pesangon/UPMK calculation, versioning, finalization, disbursement, mass workflow, seed, and query-growth suite: `PASS` (13 tests, included in the 127).
- Coretax BPMP/BPA1/BPA2/BP21/BP26 row mapping, XML/XLSX, scoped download, and query-growth suite: `PASS` (6 tests, included in the 127).
- BPJS Ketenagakerjaan/Kesehatan row mapping, HMX workbook contract, scoped download, validation, and query-growth suite: `PASS` (6 tests, included in the 127).
- Payroll bank transfer BCA/BNI/BRI/Mandiri/CIMB layouts, routing, immutable history, integrity download, rollback, and query-growth suite: `PASS` (7 tests, included in the 127).
- Payroll Admin authorization, company isolation, embedded Employee BPJS/tax detail, and manifest enable/disable boundary: `PASS` (4 focused tests, included in the 127).
- Native Scale Guard for `services.py`, `spt.py`, models/forms/views/access integration: `PASS` (0 findings).
- Native Scale Guard for Pesangon models/service/forms/views/access integration: `PASS` (0 findings).
- Native Scale Guard for Coretax builder/models/forms/views/access integration: `PASS` (0 findings).
- Native Scale Guard for BPJS builders/forms/views and shared XLSX packaging: `PASS` (0 findings).
- Native Scale Guard for bank-transfer builders/models/forms/views/history integration: `PASS` (0 findings).
- Native Scale Guard for the complete payroll working tree: `PASS` (0 new
  findings; two pre-existing reviewed Finance allowances remain).
- Isolated database schema, seed, workflow, authorization, rollback, and query-growth tests: `PASS`; preserved database `test_erp_gsshop_codex_payroll_20261213`.
- Browser 1:1 comparison: `NOT RUN`.
