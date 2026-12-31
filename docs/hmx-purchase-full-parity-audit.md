# HMX Purchase full-parity audit

## Evidence boundary

- Designated HMX source: `/home/yusufmjt/hmx-human-resources-port8000-latest`
  on `192.168.0.108`.
- Resolved module root: `hmx/module`.
- Git commit: `b59d2b9d743799729ca969e559ae992fea8b19f0`, resolved from
  the designated read-only worktree on 14 November 2026.
- On 16 November 2026 the same designated directory was resolved again before
  the document-tab slice. Its `hmx/module` tree remained readable, but the
  resolver could no longer obtain Git metadata (`git_root: null`, `commit:
  null`). The prior recorded commit is retained as historical evidence; the
  current tab comparison is source-path verified but commit identity is **NOT
  VERIFIED**.
- Runtime: the HMX process listening on server port `8000` resolves its working
  directory to the designated `hmx` directory and returned HTTP 200 during the
  13 November 2026 audit.
- HMX owner: `basic/core_purchase` version `1.0.9`.
- Directly inspected extension owners: `core_purchase_accounting`,
  `core_purchase_inventory`, `core_inventory_purchase`,
  `core_purchase_budget`, `core_construction_purchase`,
  `core_construction_purchase_inventory`, `core_manuf_purchase`,
  `intercomp_sale_purchase`, `core_localization_purchase`,
  `core_purchase_ph`, `core_purchase_sg`, and `core_purchase_mcp`.

The HMX snapshot is a read-only reference. No HMX source, runtime, or database
was changed by this audit.

## Current verification matrix

| Concern | HMX owner | ERP GS Shop owner | Status | Evidence / remaining work |
| --- | --- | --- | --- | --- |
| Approval engine integration | `core_purchase` + `approval_workflow` | `modules.purchase` + `modules.approval_workflow` | ADAPTED | State, authorization, frozen approvers, rollback, and material domain effects are covered by the approval parity suites. |
| Blanket Order approval | `core_purchase.blanketorder` | `modules.purchase.BlanketOrder` | MATCHED | Draft, waiting approval, confirmed, rejected, and domain revalidation are covered. |
| Blanket Order release lifecycle | `core_purchase.blanketorder` and RFQ wizard | `modules.purchase.services`, form, and view | ADAPTED | Quantity-and-period versus period-only policy, exclusive validity period, partial release, explicit selected lines, manual close, automatic close, cancellation reopen, and reopen guards are covered. ERP uses bounded batch services rather than HMX recordset loops. |
| Blanket pricing and tax interaction | `core_purchase.blanketorderline` | `modules.purchase.BlanketOrderLine`, `PurchaseTax`, quotation-line trace fields, and `PurchaseOrderLinePricingProvenance` | ADAPTED | Tier pricing, draft price refresh, manual-price preservation, discount-formula traceability, generated free-product synchronization, ordered inclusive/additive multi-tax components, document-level global discount, tax-inclusive RFQ/PO propagation, immutable approval/confirmation tax snapshots, and bounded client-side onchange defaults are covered. |
| Purchase Request conversion | `core_purchase.purchaserequest` + conversion wizards | `modules.purchase.services`, forms, and views | ADAPTED | RFQ, Blanket, Tender, Direct Purchase, line decisions, re-request paths, header/line timeline defaults, shared bounded document onchange defaults, and structured cost-center propagation exist with bounded line handling. PR estimated cost takes precedence during RFQ creation; zero estimated cost falls back to the vendor tier with price trace and free-product benefit. |
| RFQ and Purchase Order lifecycle | `core_purchase.purchaseorder` | `PurchaseQuotation`, core `PurchaseOrder`, and `PurchaseOrderControl` | ADAPTED | Draft RFQ through selected PO, approval, revision, receiving, vendor limits, cancellation effects, bounded multi-vendor RFQ comparison, direct-PO price refresh, rental controls, header/line timeline propagation, commercial-term snapshots, cost-center accounting propagation, editable Standard/Urgent/Follow-up RFQ mail, immutable delivery evidence, PDF attachment, and scoped Purchase prints are covered. |
| HMX document tabs and mobile form shell | `core_purchase` PR/RFQ/PO/Tender/Blanket views | generic document-tab registry + Purchase-owned tab registrations/templates | ADAPTED | Accessible tabs expose line editing, Team/PIC, PR/PO multi-file attachments, Tender participant cards/completion/scoring matrices, PO milestones/service work orders/billing/communication, approval history, agreement policy, and metadata. PO Billing includes invoicing policy, VAT treatment, fixed/percentage configuration, status, and bounded bill history. Tab fields stay inside the owning form, validation opens the failing tab, and mobile uses touch-sized controls plus horizontally scrollable matrices. ERP adapts HMX's custom multi-file and Vue widgets to native Django child records/templates; commit identity and DB-backed regressions for this latest slice remain NOT VERIFIED. |
| Tender and award | `core_purchase.tender` / `tenderaward` | `PurchaseTender`, linked RFQs, bids, allocations, and responses | ADAPTED | The 50/20/15/5/10 evaluation criteria, persisted component scores and vendor rank, HMX-shaped Bid Comparison and Bid Allocation Matrix workspaces, separate award actions, single-rank allocation, 60/30/10 split allocation with capacity fill, audited manual create/write/unlink, response creation, rollback, template/product onchange, timeline propagation, configured vendor-scope selection, Tender-linked RFQ creation, and RFQ-to-Bid submission now match the covered HMX contract. All extension-module Tender behavior remains to be verified. |
| Vendor onboarding and legal documents | `core_purchase` vendor models | Purchase vendor profile/legal/prequalification/change-proposal models | ADAPTED | Blocking documents, expiry, review, prequalification, blacklist restoration, company-safe similar-vendor detection, parent-vendor validation, and approval-gated data changes are covered. HMX address subrecords and bank-account master records remain adapted to local Contact/Profile fields. |
| Vendor pricelist | `core_purchase.vendorpricelist*` | Purchase pricelist, tier, amendment, import, and eligibility services | ADAPTED | Approval, tier lookup, eligibility, import, amendment, initial Blanket free-product synchronization, and bounded price traceability exist. The complete HMX edit-time/onchange behavior remains deferred. |
| Vendor performance and transaction history | `core_purchase.vendorperformance*`, `vendortransactionhistory` | Purchase performance models/services/tasks and materialized transaction history | ADAPTED | Template validation, qualitative approval, pure scoring formulas, fully-received expected-versus-actual delivery evidence, immutable HMX-shaped score history, latest-vendor score, read-only history UI, daily bounded recalculation, and Vendor-scoped PO/Tender/receipt/return history are covered. HMX transient collection is adapted to idempotent materialization with immediate 100-row pages and keyset background backfill. HMX quality-control evidence remains adapted to local Goods Receipt quantities; additional extension-owned sources remain to be audited. |
| Purchase Team and auto-routing | `core_purchase.purchaseteam*`, PR/PO `_auto_route_to_buyer` | Purchase team models, bounded routing services, and document action extensions | ADAPTED | Product-category, order-type, and vendor-category matching; active/company scope; newest-first conflict handling; one-team-per-batch; existing-team preservation; Team Lead membership; manual PR/RFQ/PO actions; and automatic PO-confirm routing are covered. ERP stores PO metadata in `PurchaseOrderControl`, preserves organization/branch scope, and uses bounded bulk writes. |
| Purchase settings and document configuration | `core_purchase.purchasesettings` | `PurchaseSetting`, order type/template/remark/milestone models | ADAPTED | Major configuration records exist. PO Template duplication, immutable Remark Template snapshots, vendor-default payment-term toggle, vendor/billing-address snapshots, module-owned PO control fields, and required structured cost-center guards are covered. Every HMX UI dependency is not yet verified. |
| Purchase Intelligence dashboards and analysis | `core_purchase` intelligence/report services | Purchase dashboard, AppHub dashboards, and `purchase_analysis` | ADAPTED | Bounded dashboards plus HMX-shaped PO and PR product-by-month analysis contracts exist. Confirmed/approved filters, real quantity/discount/tax/received measures, organization scope, report endpoints, and generic bounded percentage-bar visualizations are covered. |
| Accounting and inventory extensions | `core_purchase_accounting`, `core_purchase_inventory`, `core_inventory_purchase` | Purchase accounting, receiving, transfer, return, and three-way-match services | ADAPTED | Core bill/receipt/return effects are covered. Every HMX extension view, consignment, procurement-planning, and stock-demand workflow is not verified. |
| Purchase budget | `core_purchase_budget` + `kernel_purchase_budget` | `modules.purchase.budget`, `ProductBudget`, reservation/commitment ledger | ADAPTED | PR approval reserves budget idempotently; PO confirmation commits only its own value and transfers only the matching PR hold; cancel/reject releases PO commitment without reopening the PR hold; close retains received value and releases the unreceived remainder. HMX's full budget header/monthly-allocation UI and kernel currency-ledger internals remain adapted rather than 1:1. |
| Construction Purchase allocation | `core_construction_purchase` | `modules.construction.procurement`, Construction cost sheet/resource, Purchase lifecycle hooks | ADAPTED / HMX-PARTIAL | Material Demand creates/reconciles one PR and one resource allocation idempotently; approved PR exposure is reserved, confirmed PO exposure takes over the reservation, and cancel/reject/close paths rebuild the metrics. The full HMX construction header fields, tender/subcontract lanes, UoM policy, and budget wizard remain unverified. |
| Construction Purchase → Inventory receipt bridge | `core_construction_purchase_inventory` | `modules.construction.procurement`, Purchase receiving lifecycle | ADAPTED / HMX-PARTIAL | PO-line provenance carries the Construction allocation; posted receipt quantities update Construction delivered metrics and cancellation clears active exposure. The full HMX Stock Demand/Transfer extensions and backorder/view behavior remain unverified. |
| Manufacturing, intercompany, SG, MCP | `gs_manuf_purchase`, `gs_intercomp_sale_purchase`, `gs_purchase_sg`, `gs_purchase_mcp` | ADAPTED | Each lane now has a physical owner add-on, scoped workflow/API boundary, bounded side effects, and atomic failure behavior. Intercompany supports both Sale → Purchase Request and Purchase → Sale Order handoffs. Exact HMX source commit/runtime remains outside the local worktree evidence boundary. |
| Philippines Purchase print | `core_purchase_ph` | generic PDF hook + `modules.purchase.localized_reports` + Finance `CountryTaxProfile` | ADAPTED | PH taxpayer name, registered address, VAT REG TIN, printing actor/time, and configured software name/version are injected into Purchase Order and RFQ PDFs only when an active PH company tax profile exists. Focused DB test remains pending the reusable test-database rebuild. |

## Six-track execution record — 29 December 2026

- **Onchange/pricing:** executed the shared bounded read-only endpoint and
  document JavaScript for Purchase Request, RFQ, Purchase Order, and Blanket
  Order. Runtime registry refresh now makes late-installed module fields visible
  in generic document forms.
- **Multi-tax/global discount:** applied migration `0063_purchase_multitax_global_discount`
  to the local database. A rollback-only smoke fixture verified two additive tax
  components (10% + 5%) and a 10% document discount produce `103.50` from a
  `100.00` base for both RFQ and PO. RFQ selection smoke also verified the
  discount and both tax definitions propagate into PO control/provenance.
- **Purchase Team/branch actions:** PR, RFQ, and PO list actions route at most
  500 selected records, preserve existing assignments, and use the existing
  organization/branch scope.
- **Dashboard/visualisation:** analytics breakdowns expose bounded percentage
  shares and render a bar chart in the generic AppHub analytics shell.
- **Extension owners:** the owner ledger is recorded in
  `docs/hmx-purchase-extension-owner-audit.md`; Manufacturing, intercompany,
  SG, and MCP now have physical `gs_` owners with bounded local contracts. The
  adapted Construction Purchase/Inventory bridge and core Purchase Budget
  side-effect slice are recorded separately below as **ADAPTED / HMX-PARTIAL**.
- **Regression/performance:** `manage.py check`, Purchase migration drift,
  Python compilation, `git diff --check`, 13 focused registry/multi-tax/UI unit
  tests, rollback smoke, and native Scale Guard passed. The only finding is the
  pre-existing allowed fixed-three mail-template provisioning write. A
  read-only PostgreSQL `EXPLAIN` for the bounded recent-order query shows a
  `LIMIT 8` plan. Full DB-backed parity suites remain **NOT RUN** because the
  reusable test-schema bootstrap is unavailable; no production-scale claim is
  made from the EXPLAIN on the current small database.

## Purchase budget reservation and commitment slice — 30 December 2026

- Inspected the HMX `core_purchase_budget` and `kernel_purchase_budget` owners
  read-only. The covered side-effect contract is PR reservation, PO take-over,
  cancellation release, and close-time retention of received value.
- Added a Purchase-owned, company-scoped reservation/commitment ledger. PR
  approval creates one idempotent reservation per budget; retries reconcile
  instead of duplicating it. PO confirmation locks the budget rows, checks only
  the uncovered amount, transfers the exact sourced value from PR holds, and
  creates one idempotent commitment per PO/budget pair.
- PO cancellation/rejection releases the open commitment while leaving any
  remaining PR reservation closed. PO close keeps the received-value share and
  releases the unreceived share. All changes are transactional and emit an
  immutable `ProductBudgetMovement` audit row.
- Verification: focused Budget ledger and real PO integration suite **5/5
  PASS**, Purchase receiving regression **26/26 PASS**, Django system check
  **PASS**, Budget migrations `0064`–`0065` applied to the development DB, and
  `git diff --check` **PASS**. The broader approval parity suite remains
  blocked by the reusable test DB lacking active Approval Workflow fixtures;
  its failures are not Budget assertion failures.

## Construction Purchase and Inventory bridge slice — 30 December 2026

- Inspected HMX `core_construction_purchase` and
  `core_construction_purchase_inventory` read-only. The covered contract is
  Construction allocation propagation: a Material Demand must reconcile to its
  Purchase Request line, approved PR quantity is a Construction reservation,
  the matching PO line takes over that exposure, and posted receiving updates
  delivered quantity without duplicating allocation rows.
- Added `modules.construction.procurement` as the Construction owner of this
  bridge. It rebuilds resource/item/cost-sheet metrics from allocation rows,
  locks only the rows it owns, rejects an over-budget demand before commit, and
  keeps Material Demand → PR creation idempotent.
- Purchase lifecycle hooks now refresh Construction metrics after PR approval /
  rejection, PO confirmation / rejection / cancellation / close, and Goods
  Receipt posting. PO linkage uses the existing Purchase pricing provenance
  `purchase_request_line` rather than duplicating Purchase sourcing state.
- Added migration `gsshop_construction.0007` for the Construction procurement
  exposure fields and Material Demand line links. The local HMX-shaped metrics
  are intentionally adapted; the complete HMX Construction header/tender/
  subcontract/UoM/budget-wizard and Stock Demand/Transfer view surface remain
  **NOT VERIFIED**.
- Verification: focused Construction bridge **3/3 PASS**, Construction,
  Budget, and Receiving regression batch **43/43 PASS**, Django system check
  **PASS**, and the new migration applied to the development DB. `git diff
  --check` remains the final gate. No HMX source or database was changed.

## Purchase attachment, billing-tab, and Tender-widget slice completed on 16 November 2026

- Reinspected `basic/core_purchase` version `1.0.9` in the designated read-only
  HMX worktree. The resolver confirmed the source tree is readable but again
  returned `git_root: null` and `commit: null`; this slice is source-path
  verified and commit identity remains **NOT VERIFIED**.
- Adapted HMX's `multi=True` PR/PO `attachment_files` fields to bounded child
  records owned by `modules.purchase`. PDF/JPG/PNG extensions and file
  signatures are validated; each file is capped at 25 MB and each document at
  100 files/100 MB. Download resolves the scoped parent first and returns an
  attachment response with `nosniff`; a foreign PR/PO attachment ID cannot be
  used to cross the company or document boundary.
- Added the Attachment File tab at the HMX positions: after Order Lines for PR,
  and between Communication History and Other Information for PO. Draft PR/PO
  forms save attachment metadata in the document database transaction; PO
  attachments remain independently manageable while Sent or Waiting Approval,
  matching HMX's attachment-specific edit window without unlocking other PO
  fields.
- Completed the PO Billing Policy panel with HMX's Ordered/Delivered policy and
  With VAT/Without VAT treatment plus the existing GS fixed/percentage down
  payment plan. Percentage down payments use the tax-inclusive total for With
  VAT and the bounded Purchase pricing-provenance untaxed total for Without
  VAT. Policy fields lock after the first bill provenance and the first 100
  bill records render in deterministic order.
- Replaced the Tender participant tables with responsive vendor cards that
  combine invitation and RFQ state without per-card queries. PQTE alone exposes
  Document Completion; its persisted JSON columns/cells now render as the HMX
  status matrix with review links. Vendor Scoring is visible only in Bid
  Selection, Awarded, and Closed and presents weighted criteria plus vendor and
  product-line matrices.
- Interactive attachment lists and every tab history are capped at 100 rows;
  Tender vendors/documents retain their existing bounded workflow limits. The
  new reads use fixed-query maps rather than relation queries inside templates.
- Verification for this slice: Python compilation, Django system check, 18
  template compilations, migration drift (`No changes detected`), ten generic
  registry/Purchase UI unit tests, and `git diff --check` pass. The DB-backed
  Purchase attachment/render/query-growth suite is present but remains **NOT
  RUN** until an isolated reusable test schema is available; production-scale
  performance is not claimed.

## Tender evaluation and award-strategy slice completed in this audit

- Added the HMX default evaluation weights: Pricing 50%, Delivery 20%,
  Compliance 15%, Terms 5%, and History 10%, with an exact 100% validation
  before Tender submission and evaluation.
- Scores submitted bids in bounded batches, persists every component plus the
  weighted total and rank at both vendor-average and product-line level, and
  exposes the detailed vendor and line comparison in the Tender workspace.
- Matches HMX price and delivery normalization, adapts compliance to the local
  compliant-bid and approved-prequalification records, and reuses the latest
  bounded Vendor Performance score for history instead of scanning purchase
  history per vendor.
- Keeps Award and Apply Award Strategy as separate workflow actions. Single
  Rank fills each product line in its own score order; Split Ratio applies
  60/30/10 before filling remaining capacity in per-line rank order; Manual
  preserves user allocations.
- Creates award responses only for actual winners and wraps automatic
  reallocation in one transaction so insufficient capacity leaves allocations,
  bid statuses, and responses unchanged.
- Keeps Purchase-specific action visibility, context, and summary UI in the
  module-owned document extension registry; core now exposes generic action
  filtering, context-builder, and action-audit extension points. Applying a
  strategy records the strategy, allocation count, and winning vendors in the
  Tender audit details.
- Bounds evaluation at 500 Tender lines, 50 submitted vendors, and 5,000 bid
  lines/allocations. The 2-versus-12-vendor fixture confirms that query count
  does not grow with vendor count.
- Verification: 9 focused Tender scoring/strategy tests, 11 existing Tender
  workflow/document-completion tests, the Tender approval-cycle regression,
  and 3 generic document-registry tests passed on an isolated reusable test
  database. Native Scale Guard reported zero new SG001-SG004 findings.

## Tender Bid Comparison workspace slice completed in this audit

- Added a Purchase-owned Bid Comparison action that is available only from
  Bid Selection, Awarded, and Closed, matching the HMX status gate without
  adding a Tender branch to shared core views.
- Added the HMX-shaped supplier cards, recommended-vendor ordering, quoted
  value, average lead time, compliance and total scores, product-line matrix,
  no-quote cells, and lowest-price markers.
- Added line-item search plus print/PDF and Excel export controls. Awarding
  remains an explicit workflow step: Bid Selection enters Award and opens the
  allocation workspace, while Awarded reopens the same matrix when its
  decision state still permits changes.
- Kept view and action authorization company-scoped. An employee belonging to
  another company receives no access to the Tender comparison.
- Reads at most 500 Tender lines, 50 vendors, and 5,000 bid lines in fixed
  queries. The 2-versus-12-vendor fixture confirms the comparison query count
  does not grow with vendor count.
- Apply Award Strategy audit details retain immutable per-line allocation
  create/write/unlink-shaped values, vendor, quantity, strategy, price, score,
  and rank inside the action audit.
- Verification: 14/14 focused Tender scoring/comparison tests and 14/14 direct
  Tender sourcing, document-completion, and generic document-registry tests
  passed on the isolated reusable test database.

## Tender Bid Allocation Matrix and allocation-audit slice completed in this audit

- Added the HMX-shaped Award matrix with required quantity, every compliant
  supplier candidate, rank, score, offered quantity, editable allocated
  quantity, unit price, and live subtotal/balance feedback. The initial matrix
  mirrors HMX by displaying each candidate's full offered quantity; subsequent
  visits preserve saved winners and display zero for unallocated candidates.
- Bid Selection can enter Award without a preselected manual winner, then
  redirects to the matrix. The Tender document exposes a module-owned Bid
  Allocation Matrix action, and Bid Comparison reopens the matrix from Award.
- A matrix submission must contain exactly the displayed candidate identities,
  rejects foreign, omitted, negative, over-offer, and over-precision values,
  and requires each Tender line to be fully allocated before decision approval.
- Saves one locked Tender atomically. Positive allocations are batch-created or
  updated; zero quantities remove only exact, bounded allocation IDs belonging
  to that Tender. Winner status, percentage, and response rows are synchronized
  in the same transaction. An identical retry performs no allocation write and
  creates no audit noise.
- Records one immutable create/write/unlink Tender audit row per material
  allocation change, including old/new quantity, Tender line, Bid line, vendor,
  strategy, price, score, rank, award cycle, actor, and source. Automatic award
  strategies use the same per-allocation audit helper. Generic allocation CRUD
  is read-only so application writes cannot bypass the audited workflow.
- The local model stores only positive allocation rows; zero candidates are
  synthesized by the workspace. This is an architecture adaptation of HMX's
  persisted zero rows. ERP also generates Tender Purchase Orders directly at
  Close because its Tender Bid records are not draft RFQ records that can be
  trimmed in place during matrix submission.
- Bounds the workspace at 500 Tender lines, 50 vendors, and 5,000 candidates or
  saved allocations. A 2-versus-12-vendor fixture confirms query count does not
  grow with vendor count.
- Verification: 19/19 focused Tender tests and 8/8 selected Tender sourcing,
  approval-cycle, and generic document-registry regressions passed on the
  isolated reusable test database.

## Tender edit-time onchange and timeline slice completed in this audit

- Corrected the `pt_expiry_period_days` contract: it now defaults the new
  Tender `expiry_date`, matching HMX, instead of incorrectly overwriting the
  bid `close_date`. Tender lines carry their own expiry date and destination
  warehouse; the migration is additive and does not backfill ambiguous
  historical close dates.
- Added module-owned Order Template and Product onchange behavior. Selecting a
  template sets its Order Type and visibly replaces the draft formset with the
  bounded template lines; selecting a product fills the local product name as
  description. The endpoint validates Purchase permissions, company scope,
  active templates/products, and a 500-line limit.
- Added bidirectional Tender header/line synchronization for expiry date and
  destination warehouse. Header cost-center assignments fill only blank lines,
  while a blank header can inherit the first configured line. Server-side batch
  updates preserve the final values when JavaScript is unavailable.
- Tender-to-PO generation now uses a line destination warehouse when provided,
  with the Tender header warehouse as fallback. Purchase Request conversion
  copies request expiry/warehouse context into the generated Tender lines.
- Added a generic document `extra_js_assets` extension point in the shared
  template; all Tender-specific behavior remains owned and registered by
  `modules.purchase`.
- Query-growth fixtures cover both template onchange and batch header/line
  synchronization with small versus grown line sets. Vendor scope is derived
  from the existing GS Shop configuration rather than duplicated: PQTE maps to
  HMX Open Public, ITE or Invited Tender maps to Invited, and other Open
  Tenders map to Open Registered.
- Verification: 26/26 configuration and line-merge tests plus 27/27 Tender
  scoring, sourcing, approval, and document-registry regressions passed on the
  isolated reusable test database. Django system check and migration drift
  check passed; native Scale Guard reported zero new findings.

## Tender vendor-scope and RFQ submission slice completed in this audit

- Reused existing configuration instead of adding a competing scope field:
  `PurchaseTender.method`, `tender_type`, `TenderInvitation`, Vendor Profiles,
  Document Completion, and `PurchaseSetting.rfq_vendor_eligibility` remain the
  source of truth.
- Open Registered exposes active Draft, Waiting Approval, and Confirmed Vendor
  Profiles; Invited uses the Tender Invitation set and rechecks the configured
  RFQ approval policy; Open Public uses only vendors that passed the existing
  Tender Document Completion matrix.
- Added immutable service-owned Tender and Tender-line provenance to RFQ
  headers/lines. One atomic bounded batch creates at most 50 vendor RFQs with
  at most 500 lines each, skips vendors with an active Tender RFQ, and records
  the created and skipped vendor identities in Tender audit history.
- Receiving a complete Tender RFQ creates or refreshes the vendor's submitted
  Tender Bid and all Bid lines in the same transaction. Missing, duplicate,
  zero-price, or foreign Tender-line responses roll back the RFQ transition.
- Tender RFQs cannot use ordinary RFQ selection to create a PO. They must pass
  Bid Selection, allocation, decision approval, award response, and Tender
  Close. Tender and RFQ workspaces expose reciprocal scoped smart actions.
- Submission visibility follows the configured bid window. Candidate and RFQ
  creation fixtures confirm fixed query shape for 1 versus 11 vendors and 2
  versus 12 Tender lines.
- Verification: 8/8 focused Tender RFQ tests, 34/34 combined Tender RFQ,
  scoring, and document-completion tests, and 11/11 RFQ plus generic document
  registry tests passed. The broader approval suite is currently `NOT RUN`
  after its reusable test database entered a migration rebuild; no PASS is
  claimed for that interrupted gate.

## Philippines Purchase report slice completed in this audit

- Audited the complete `core_purchase_ph` owner. Its behavioral delta is a PH
  Purchase Order/RFQ report with taxpayer, address, VAT REG TIN, printing
  actor/time, and software identity metadata.
- Reused Finance `CountryTaxProfile` as the authoritative company/country/TIN
  configuration. `configuration.software_name` and `software_version` carry
  the two HMX software fields; no duplicate Purchase settings were added.
- Added one generic `pdf_context_builder` document extension point. The core
  PDF renderer only consumes a generic localization metadata mapping; PH
  profile lookup and mapping remain owned by `modules.purchase` and are
  registered for PO and RFQ documents.
- PDF rendering remains query-free. The profile is resolved once before
  rendering and existing organization/view permission scoping remains intact.
- Django system check and Python compilation pass. The focused database test
  is present but `NOT RUN` while the reusable test database completes its
  interrupted migration rebuild; this slice is not represented as fully
  verified yet.

## Vendor Performance scoring slice completed in this audit

- Extracted the HMX delivery, rejection, quantitative, and final-score formulas
  into an ORM-independent service so the scoring contract runs as true unit
  tests without Django or a database.
- Replaced the manually selected Goods Receipt delivery-status label as the
  scoring source. Delivery accuracy now compares the immutable PO-line expected
  date (with header fallback) to the actual completed receipt date and excludes
  partially received lines, matching HMX behavior.
- Retained local-native Goods Receipt quantities for rejection scoring and
  records the source explicitly as `goods_receipt` rather than claiming the HMX
  quality-control model exists locally.
- Stores the HMX-shaped nested delivery/rejection evidence, transaction count,
  and template snapshot in immutable score history; the Purchase registry
  exposes final score and status while keeping history create/edit/delete
  actions disabled.
- Verified the existing daily scheduler and its keyset fan-out: only companies
  with scoring and automatic recalculation enabled participate, at most 100
  vendors are queued per task, and the next page continues after the last
  scheduled primary key.
- Keeps template evaluation at 500 lines and transaction evidence at 5,000 PO
  lines. The 1-versus-20-receipt-line fixture confirms non-growing query count.
- Verification: 6 ORM-free formula/evidence unit tests and 7 focused Django
  integration tests pass on the reusable isolated test database.

## Vendor Transaction History slice completed in this audit

- The Vendor `Transactions` smart action is now always visible and prepares
  history only after the user opens the scoped action. The generic smart-action
  layer exposes a preparer extension point while all Purchase behavior remains
  registered and implemented inside `modules.purchase`.
- Materializes HMX-shaped Purchase Order line, Tender participation, Goods
  Receipt, and Vendor Return rows with product, value, ordered/received/
  remaining quantities, expected/actual dates, delivery variance, rejection
  evidence, company, and branch snapshots.
- Keeps the history list and details read-only, company/vendor scoped, and
  idempotent through the existing vendor/type/reference uniqueness contract.
  Reopening the action refreshes changed source values without duplicating
  history.
- The request path reads at most 100 recent rows from each fixed source. Older
  rows are completed with retry-safe keyset tasks at 100 rows per invocation,
  preserving complete history without an unbounded interactive query.
- The list uses joined Product/Company/Branch reads and a vendor/date ordering
  index. An estimated `EXPLAIN` on the empty reusable test table selected a
  sequential scan because the table had no retained fixture rows; a
  representative production-scale plan remains `NOT RUN`.
- Verification: 6 ORM-free delivery-contract unit tests and 6 Django
  integration tests pass, including all four sources, smart-action behavior,
  idempotency, company isolation, 100-row pagination/continuation, and a
  non-growing 1-versus-21-line query-count fixture. Native Scale Guard reports
  zero SG001-SG004 findings for the changed history path.

## Blanket Order slice completed in this audit

- Added `quantity_period` and `period_only` agreement policy.
- Enforced HMX's exclusive End Date and active-period release gate.
- Allowed over-agreement release only for period-only agreements.
- Prevented explicit wizard selections from silently releasing omitted lines.
- Kept period-only agreements running after full release/PO selection.
- Cancelled open RFQs and restored quantities on manual close using bounded
  aggregate reads and bulk writes.
- Reopened auto-closed agreements only when the period and quantity policy
  allow it; Purchase Order cancellation now propagates to the source RFQ.
- Hid Remaining Quantity in the period-only RFQ wizard.

## Purchase Team auto-routing slice completed in this audit

- Added the Purchase Team relation to Purchase Requests and exposed it through
  the module-owned document extension registry.
- Matched HMX routing by product category, order type, and vendor category.
- Matched active-team filtering, company isolation, newest-team priority,
  one-team-per-batch conflict handling, and preservation of existing routing.
- Added manual PR/PO workflow actions without changing document state and
  automatic routing during Purchase Order confirmation.
- Kept Purchase Order routing metadata in `PurchaseOrderControl`, preserving
  ERP GS Shop module ownership while exposing the team in the Purchase UI.
- Ensured the Team Lead is a member for new and existing teams, enforced
  primary-buyer category requirements, and allowed the HMX-supported category
  overlap between primary and non-primary buyers.
- Bounded each routing batch and candidate-team pool at 500 records and used
  prefetched matching plus bulk writes instead of ORM calls per document.

## Blanket pricing and free-product slice completed in this audit

- Added stored price-source, applied-pricelist, applied-tier, source-note, and
  discount-formula traceability to Blanket and RFQ lines.
- Preserved the ERP adaptation that stores the tier's effective discounted
  unit price while retaining the original formula as trace evidence.
- Marked Purchase Request estimated-cost fallback as a manual source instead
  of falsely attributing it to a vendor pricelist.
- Generated one zero-price free-product benefit line per matched tier, linked
  it to the paid line, defaulted a missing/non-positive benefit quantity to
  one, and kept it out of Purchase Request consumption and agreement value.
- Kept generated benefit lines out of the release wizard selection, then
  propagated them automatically to RFQ and Purchase Order as zero-price lines.
- Added a Purchase-owned PO-line provenance model so traceability remains
  available without adding Purchase fields to the core PO-line model.
- Excluded free-product lines from quantity-policy auto-close decisions and
  vendor-pricelist eligibility blocking.
- Added a draft-only Update Prices document action and line form behavior that
  reprices changed quantities/products, preserves explicit manual prices, and
  removes stale tier benefits.
- Bounded paid plus benefit lines at 500 and retained fixed-query batch reads
  and bulk writes.

## Blanket tax-snapshot slice completed in this audit

- Added editable percentage tax to Blanket lines and untaxed, tax, and total
  amounts to the Blanket header while preserving `agreement_value` as the
  untaxed compatibility value.
- Captured immutable HMX-shaped tax snapshots on Blanket approval, including
  tax metadata and untaxed, tax, discount, and total amount keys.
- Propagated the tax percentage to partial Blanket RFQ releases and calculated
  the RFQ amount from the released quantity instead of the full agreement
  snapshot.
- Froze the selected RFQ tax amounts and copied percentage-tax and discount
  provenance into the Purchase-owned PO-line provenance record.
- Captured the PO provenance snapshot only on actual PO confirmation; a PO
  moved to Waiting Approval remains live and unsnapshotted.
- Kept generated free-product lines at zero taxable, tax, and total amounts.
- Added a module-owned line-field extension so the Blanket tax field is visible
  without hard-coding Purchase behavior into the core document configuration.
- Bounded every snapshot and total recalculation at 500 lines and used batch
  reads and bulk snapshot writes.

## Compare RFQ slice completed in this audit

- Added a module-owned bulk Compare RFQs action to the Purchase Quotation list.
- Enforced HMX's minimum two-RFQ rule, allowed only active RFQ lifecycle
  states, required at least one product quoted by two vendors, and isolated
  comparisons to one company and the user's scoped records.
- Preserved products quoted by only some vendors while comparing matching
  products side by side and marking unique lowest/highest normalized unit
  prices as Best and Highest.
- Included vendor contact, delivery-on-schedule, fulfillment, performance
  rating, expected/expiry dates, discount, tax-inclusive totals, summary rows,
  target budget, and bid deadline evidence.
- Normalized mixed-currency quotes to company currency using the latest local
  Finance Currency Rate on or before the comparison date, while retaining the
  source amount and conversion rate.
- Routed a comparison winner through RFQ selection, PO provenance creation,
  approval/confirmation, routing, tax snapshot, and vendor-limit services
  instead of introducing a shortcut state change.
- Bounded one comparison at 25 RFQs and 5,000 total lines; the 2-versus-12 RFQ
  fixture confirmed a non-growing query count.

## Purchase Request to RFQ pricing slice completed in this audit

- Preserved a positive Purchase Request estimated cost as the authoritative RFQ
  unit price with an explicit `purchase_request` source, no false pricelist
  attribution, and no generated tier benefit.
- Fell back to the active vendor pricelist when estimated cost is zero,
  retaining applied pricelist, tier, discount formula, and source-note trace.
- Generated a linked zero-price free-product RFQ line for a matching tier and
  kept the generated line outside Purchase Request quantity consumption.
- Applied the same behavior for every selected vendor through fixed-query batch
  resolution rather than one pricelist query chain per vendor.
- Integrated RFQ repricing into the module-owned document line saver: quantity
  or product changes refresh the tier, replace or remove the linked benefit,
  and recalculate the quote total when the user saves the document.
- Preserved unmatched manual RFQ prices across quantity changes, while a manual
  value equal to the current effective tier price is recognized and traced as
  pricelist-derived.
- Bounded each RFQ at 500 paid-plus-benefit lines and used bulk update/create/
  delete operations for price and benefit synchronization.

## Direct Purchase Order pricing and MOQ slice completed in this audit

- Added bounded draft/revised PO price refresh using the same PR-cost-first,
  vendor-pricelist fallback, manual-price preservation, and generated
  free-product semantics as RFQ pricing.
- Retained price source, pricelist, tier, formula, tax, and free-benefit
  provenance for direct/manual PO lines without requiring an RFQ source line.
- Matched HMX MOQ behavior: below-first-tier remains no-match when enforcement
  is disabled; enabled MOQ warns in draft, preserves manual prices, uses the
  first tier by sequence, and blocks every confirmation path below MOQ.
- Excluded generated benefit lines from eligibility and MOQ confirmation
  checks and kept refresh queries constant in the 2-versus-12-line fixture.

## Purchase rental and timeline slice completed in this audit

- Detects rental orders from the trimmed, case-insensitive Order Type name,
  without adding an HMX-only boolean to the shared core PO model.
- Added a Purchase-owned Product rental profile and immutable PO-line rental
  snapshots; rental orders reject non-rental paid products.
- Supports global and per-line rental duration, day/week/month/year periods,
  global or per-line expected dates, first-line-to-header defaults, persistent
  line overrides, and calendar-correct month-end/leap-year return dates.
- Multiplies untaxed, discount, tax, and total snapshots by rental duration and
  carries rental/timeline provenance into PO revisions while reopening the
  draft tax snapshot.
- Added module-owned header and line form fields, expected/expiry propagation
  that updates inherited lines but preserves overrides, and selected-RFQ
  timeline propagation into the generated PO.
- Confirmation requires rental eligibility, expected date, and complete
  global/per-line duration data. Generated free benefits stay outside rental
  eligibility and duration totals.
- Rental synchronization remains bounded at 500 lines and the 2-versus-12
  fixture confirms non-growing query count.

## Purchase configuration UI slice completed in this audit

- The generic document registry now accepts module-owned header and line form
  classes, allowing Purchase fields to be shown and persisted without adding
  them to core PO/PO-line models.
- Added PO expiry, expected date, cost center, contract terms, rental controls,
  and Remark Template fields to the Purchase-owned document forms.
- Remark Templates now create immutable code/name/content snapshots on PR and
  PO; later template edits do not rewrite existing transaction remarks, and
  inactive, cross-company, or wrong-document templates are rejected.
- PO Templates can be duplicated from a scoped list action. Header terms and
  all bounded line data are copied to new records with deterministic unique
  copy names.
- Vendor Categories now retain the HMX description field and generate a local
  company-scoped code when callers omit one.

## Purchase Request timeline and commercial-default slice completed in this audit

- Added nullable PR header defaults plus per-line expected date, destination
  warehouse, and expiry date. Header changes update inherited lines while
  preserving explicit overrides; the first populated line can initialize an
  empty header.
- Propagated the per-line timeline into RFQs and selected Purchase Orders,
  rather than collapsing every line back to one header date.
- Added the HMX `Use Vendor Default Payment Terms` setting and Vendor payment
  terms. PO creation snapshots payment terms plus vendor/billing addresses so
  later Vendor edits do not rewrite historical orders.
- PO Template payment, delivery, and legal terms are immutable transaction
  snapshots and all commercial fields survive Purchase Order revision.
- Applied the same commercial-default behavior to manual, RFQ, Tender, Direct
  Purchase, and Template-generated Purchase Orders with a fixed-query batch
  helper.

## Purchase cost-center distribution slice completed in this audit

- Added HMX-shaped cost-center mode, distribution IDs/data, and analytic-tag
  IDs to PR, Tender, and Blanket headers/lines and to Purchase-owned PO
  control/provenance records.
- Validates company ownership, unique rows, bounded relation counts, single
  versus distribution mode, and an exact 100% distribution total.
- Preserves line overrides with header fallback and carries assignments through
  PR-to-Blanket, PR-to-Tender, RFQ selection, Tender award, Direct Purchase,
  and PO revision paths.
- Materializes Purchase assignments as Finance
  `JournalLineCostCenterAllocation` rows and immutable Purchase journal-line
  snapshots, including analytic tags. Full down-payment settlement uses the
  same path.
- The journal materialization fixture confirms a fixed query shape for 2 versus
  12 lines; assignment and journal batches are explicitly bounded.

## Purchase analysis slice completed in this audit

- Added PO and PR analysis contracts with the HMX product row and expected
  month column defaults.
- PO analysis exposes quantity, discount, untaxed, tax, total, and gross
  subtotal measures and excludes Draft/RFQ records.
- PR analysis exposes requested, approved, RFQ, PO, and received quantities and
  excludes unapproved headers and lines.
- Both reports are organization-scoped, bounded to 366 inclusive days and 500
  product-month groups, and exposed through Purchase Report UI endpoints.

## Vendor similarity and controlled-change slice completed in this audit

- Similar-vendor detection checks normalized email, phone, tax identifiers,
  mobile number, and bank account in one bounded company-scoped query and keeps
  blacklisted matches visible.
- Added parent-vendor company validation and a single-open-proposal constraint.
- Vendor change proposals snapshot the current values and keep live Contact and
  Vendor Profile data unchanged until approval.
- Approval uses row locks and optimistic snapshot checks so an out-of-band live
  edit cannot be overwritten; rejection/cancellation leave live data intact.

## RFQ mail and Purchase print slice completed in this audit

- Added company-scoped Standard RFQ, Urgent RFQ, and Follow-up RFQ templates
  matching the three HMX template identities. Missing defaults are provisioned
  idempotently and later customer edits are never overwritten.
- Added an RFQ composer with template onchange, editable recipients, CC,
  subject, and HTML body. Vendor/company eligibility and bounded recipient
  validation run before delivery.
- Every attempt retains immutable template, sender, recipient, subject, body,
  actor, timestamp, and failure evidence. A Draft RFQ advances to Sent only
  after the email backend confirms delivery.
- RFQ delivery attaches the existing scoped server-side RFQ PDF. Purchase
  Request, Tender, Blanket, RFQ, and Purchase Order PDF reports are available
  from their document workspaces.
- Purchase Order prints now include immutable vendor/billing addresses plus
  payment, delivery, legal, and contract terms; Blanket and PR prints include
  agreement terms and approval justification.
- Mail Templates and RFQ Communication History are exposed in the Purchase
  workspace, while communication history remains read-only.

## HMX document tabs and mobile-input slice completed in this audit

- Re-read the complete `core_purchase` manifest and the directly participating
  Purchase extension manifests from the designated HMX source. The tab contract
  was traced from `purchase_request_views.xml`, `purchase_order_views.xml`,
  `tender_views.xml`, and `blanket_order_views.xml`.
- Added a generic, deterministic document-tab registry with stable keys,
  explicit ordering anchors, collision checks, form-field ownership checks,
  line-section ownership checks, and module-owned templates. Shared core does
  not import Purchase tab implementations or branch on individual Purchase tab
  keys.
- Added real tab panels for Purchase Request, RFQ, Purchase Order, Tender, and
  Blanket Order. Existing line formsets remain editable inside the Order Lines
  tab; fields such as Billing Policy, Agreement Policy, Team, PIC, and Milestone
  Template remain part of the original form submission rather than duplicated
  display values.
- Added RFQ and Tender Team/PIC fields as an additive migration. The team must
  belong to the document company and PIC must be an active team member. Existing
  rows remain valid because all four new foreign keys are nullable.
- Exposed bounded read-only tab data: at most 100 PO milestones, Service Work
  Orders, communication records, Tender invitations, Tender RFQs, or document
  completion vendor rows are loaded per section. A `has_more` indicator prevents
  the UI from implying the page contains complete history. The relevant path is
  a bounded interactive page, ordered deterministically; it is not a complete-
  data report.
- Added accessible keyboard/click behavior (`tablist`, `tab`, `tabpanel`, arrow,
  Home, and End navigation), URL-hash restoration, and automatic activation of
  the tab containing a validation error. Mobile tab buttons have touch-sized
  targets, horizontal scroll, one-column fields, 16px inputs, and touch-friendly
  editable line-table controls.
- Verification: six registry/builder invariant tests pass without a database;
  all 15 changed templates compile; Django system check, migration drift, Python
  compilation, and native Scale Guard pass. The focused PostgreSQL suite was
  started against an isolated ephemeral database, but the first-time all-app
  schema bootstrap did not reach the test cases after 20 minutes and was
  stopped; DB-backed form/render and 2-versus-12 communication query tests are
  therefore **NOT RUN**, not PASS.

## Verification snapshot

### HMX Staging `core_purchase_inventory` stock-check slice (2026-12-29)

The designated HMX source was checked out on `Staging` and was already up to
date at commit `5bed827001548b9e3936e8e922501a020e056562`. The first parity
slice is now isolated in the physical `gs-purchase-inventory` add-on, preserving
the HMX ownership boundary instead of adding inventory logic to Purchase core:

- PR, RFQ, and PO stock checks use one grouped `InventoryStockBalance` query per
  check, plus one grouped incoming-quantity query. The stock calculations use
  HMX's `on_hand - reserved`, shortage, potential-overstock, and recommended
  quantity contract.
- PR checks create immutable line snapshots, preserve re-check history, and
  enforce the active-warehouse, required-reason, and block/exception behavior
  before Purchase Request submission/approval, including the line-decision
  approval form path.
- RFQ and PO checks expose HMX-style availability states and an explicit
  `Use Recommended Qty` workflow action. Manual quantities remain unchanged
  until that action is submitted with CSRF protection.
- Stock snapshots are marked pending in the UI when product, quantity, or
  warehouse lines change after the check; workflow validation reruns the check
  before the document proceeds.
- The add-on owns its settings, snapshot models, workflow hooks, document
  actions, Stock Check tabs, and a CSRF-protected Purchase Inventory Settings
  workspace scoped to the active company. `modules.purchase` and
  `modules.inventory` remain unaware of the add-on.

Current evidence for this slice: Django system check PASS, migrations applied,
model migration drift clean for the new add-on, Python compilation PASS, native
Scale Guard PASS with zero new findings, and a rollback-only Django smoke test
PASS (`PR proceed`, `RFQ partially_available`, `PO partially_available`,
recommended quantity `5`) and the settings workspace smoke test PASS. The
isolated PostgreSQL unit test was **NOT RUN** to completion because the full
ERP test-database bootstrap stayed CPU-bound in existing HR post-migrate work
for more than 38 minutes; it was stopped and the temporary test database was
removed.

This slice is not a full 1:1 claim. The shared Purchase document onchange path is
now implemented and verified, while extension-specific inventory inline fields
and workflows beyond the modular add-on remain NOT VERIFIED.

- Django system check: PASS.
- Migration drift check: PASS.
- Purchase sourcing tests: 50/50 PASS, including Blanket price traceability,
  draft refresh/manual preservation, free-product propagation, tax snapshot
  propagation, PR-to-RFQ price precedence, RFQ form-save tier refresh,
  immutability, validation, UI exposure, and query growth.
- Purchase sourcing plus Purchase line-merge integration: 55/55 PASS in 69.197
  seconds.
- Direct approval, eligibility, line-merge, and receiving integration tests:
  36/36 PASS.
- Combined current-source rerun: 69/69 PASS in 101.337 seconds.
- Purchase Team routing suite: 7/7 PASS.
- Compare RFQ suite: 5/5 PASS, including payload, UI, winner confirmation,
  mixed currency, and query growth.
- Current focused regression rerun across registry, routing, sourcing, RFQ
  comparison, KPI, approval, line merge, receiving, and vendor credit: 108/108 PASS in 152.841
  seconds.
- Current broad affected regression across registry, sourcing, receiving,
  eligibility, approval, RFQ comparison, routing, rental, direct PO pricing,
  line merge, and configuration: 125/125 PASS in 172.504 seconds.
- Current sourcing, configuration, rental, and PO timeline rerun after the
  latest migrations and form wiring: 74/74 PASS in 91.650 seconds.
- Purchase mail/print suite: 7/7 PASS, including no-update template behavior,
  composer UI, PDF delivery, SMTP failure evidence, company/recipient guards,
  four scoped Purchase print types, and fixed 2-versus-12-line query shape.
- Focused registry, navigation, analytics, and mail/print correction rerun:
  10/10 PASS.
- Purchase revision plus PO timeline regression: 10/10 PASS, including rental
  and price/timeline provenance copy into a revision.
- Query-growth fixtures: 2 versus 12 lines for Blanket creation and manual-close
  cancellation; PASS with non-growing query assertions.
- Purchase Team query-growth fixture: 2 versus 12 Purchase Requests; PASS with
  a non-growing query-count assertion.
- Blanket free-product creation fixture: 2 versus 12 paid/benefit lines; PASS
  with a non-growing query-count assertion.
- Blanket draft price-refresh fixture: 2 versus 12 paid/benefit lines; PASS
  with a non-growing query-count assertion.
- Blanket approval tax-snapshot fixture: 2 versus 12 lines; PASS with a
  non-growing query-count assertion.
- Compare RFQ fixture: 2 versus 12 RFQs; PASS with a non-growing query-count
  assertion.
- Multi-vendor PR-to-RFQ pricing fixture: 2 versus 12 vendors; PASS with a
  non-growing query-count assertion.
- Purchase Order line merge fixture: 2 versus 12 lines; 17 queries for both
  fixture sizes after adding the fixed provenance relation checks.
- Native Scale Guard SG001-SG004: PASS with zero new findings. The only reported
  item is an explicitly allowed SG003 for provisioning exactly three fixed mail
  template identities per company.
- Working-tree pre-commit wrapper: PASS. Native Scale Guard reported zero new
  SG001-SG004 findings; the one reported SG003 is the existing allowed fixed
  three-template provisioning loop.
- Million-row benchmark and representative PostgreSQL EXPLAIN: NOT RUN.

## Honest completion state

The complete Purchase application is **not yet 1:1**. Only rows marked MATCHED
or ADAPTED have current evidence. Rows marked DEFERRED or NOT VERIFIED must be
implemented and tested before a full 1:1 claim is allowed.
