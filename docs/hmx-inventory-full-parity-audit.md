# HMX Inventory parity audit

## Evidence boundary

- Designated HMX source: `/home/yusufmjt/hmx-human-resources-port8000-latest`
  on `192.168.0.108`.
- Read-only HMX commit re-verified for the Stock Count and Outbound Picking continuations on 16
  November 2026: `af5184484b17fd08b4e201e0c66065254a6b379c`.
  The live HMX worktree was additionally inspected read-only on 30 December 2026 at
  `43a537a326974f5c38a3f27849f7a799f38a8177` for the Stock Count accounting
  and Inventory accounting contracts.
  The earlier foundation inspection recorded
  `eed14195cc2b8710bb49e6a4a02cff2315d09742`; the reference advanced between
  the two read-only inspections.
- Base owner inspected: `core_inventory` version `1.0.1.0.124`; the accounting
  companion metadata reports `core_inventory_accounting` version `1.1.23`.
- The base manifest, security groups, menu tree, location, lot/serial, stock
  balance, principal views, and related tests were inspected. The source has
  107 model/service Python files, 63 XML view files, 19 wizard Python files,
  and 228 tests under `core_inventory`.
- Nineteen HMX Inventory-related add-ons are catalogued in
  `docs/hmx-inventory-addon-owner-audit.md`. The table distinguishes adapted
  ownership from partial mappings and NOT VERIFIED extension behavior.

The HMX worktree is a read-only reference. No HMX source, runtime, or database
was modified.

## Inventory implementation slice — 29 December 2026

### Completion slice

- A responsive `/app/inventory-scanner/` page now provides company-scoped
  location/lot/package barcode lookup, camera `BarcodeDetector` support where
  available, and a direct record link. `/app/inventory-import/barcodes/` accepts
  the bounded `entity_type,id,barcode` CSV contract (1,000 rows maximum), while
  `/app/inventory-reports/overview/` exposes on-hand, reserved, vendor-owned,
  valuation, and due-replenishment metrics.
- `InventoryRouteExecution` and `InventoryRouteStep` materialize receipt /
  delivery chains. Cross-dock rules create source → intermediate → destination
  steps; each step posts paired immutable Stock Moves and exact provenance.
  Transfers, landed costs, and route executions use the shared Approval
  Workflow adapters.
- `InventoryCostLayer`, `InventoryLandedCost`, allocation/cost-line records,
  and `InventoryValuationReconciliation` own receipt cost layers, quantity /
  value / equal landed-cost allocation, Finance integration journal payloads,
  reversal, and bounded reconciliation. Reversal preserves documents and rolls
  adjusted layer/balance cost back; warehouse accounting comparison is
  explicitly company-scoped until Finance exposes a warehouse dimension.
- Vendor-owned receipt posting/reversal creates vendor ownership balances
  without changing global company stock. Reservations select and consume a
  specific vendor ownership pool, including exact location/lot provenance.
- The new models, ownership fields, and Inventory Transfer approval state are
  in migrations `0013` and `0014`, applied to
  the local development database. Admin, workspace, entity registry, forms,
  reports, imports, and management commands are wired to the same Inventory
  owner; no separate Inventory truth was introduced in Purchase.

- Location capacity now refreshes automatically after batch stock-movement
  synchronization and Stock Count balance adjustments. The bounded service
  aggregates `qty_on_hand × lot.unit_volume` in SQL and recalculates occupied,
  available, fulfilment, and capacity state in one bulk update. A rollback-only
  PostgreSQL smoke test verified 2 units of a 1×2×3 lot produce 12 occupied and
  988 available volume in a 10×10×10 location.
- The local entity-registry contract now includes the existing package and
  proof-of-delivery entities. Five no-database registry tests pass.
- A Due snapshot on the Buy route can now create one linked Draft Purchase
  Request, including a destination warehouse, need-by date, and suggested
  quantity. Retries return the existing request instead of creating duplicate
  demand. The local development database has migration `0007` applied, and a
  rollback-only PostgreSQL smoke test passed this hand-off.
- Internal warehouse transfer ownership now lives in `InventoryTransfer` and
  `InventoryTransferLine`. The native workflow posts two immutable Stock Moves
  atomically and synchronizes Inventory balances; the local migration is `0008`.
- Stock-movement provenance now persists exact location and optional lot on
  `InventoryMovementDetail`. Transfer lines carry source location, destination
  location, and lot; completion posts both exact positions atomically. The
  local migration is `0009`.
- Due Internal replenishment snapshots now create one linked native Inventory
  Transfer idempotently. Product/default put-away rules and explicit route
  rules are owned by Inventory; incoming movements resolve a bounded rule set
  without per-move ORM queries. The local migration is `0010` and the route/
  put-away migration is `0011`.
- Inventory valuation snapshots materialize company-owned quantity, weighted
  unit cost, and total value by warehouse/product/date. Bounded valuation,
  barcode lookup/import, operational refresh, and Finance StockMove replay
  commands are available; the local migrations are `0013` and `0014`.
- Python compilation, `git diff --check`, Django system checks, migration drift,
  and native Scale Guard pass with zero new findings. The focused foundation
  suite (15 tests) and the remaining Inventory database modules (28 tests)
  pass using the isolated PostgreSQL test database with `--keepdb`.

This slice closes the local native implementation path for the requested
barcode/mobile adapter, multi-step route execution, landed-cost/cost-layer
posting and rollback, vendor-owned reservation, and bounded reporting/import
surfaces. HMX-specific UI choreography, warehouse-dimension accounting, and
the NOT VERIFIED add-ons remain explicit evidence gaps in the matrix below.

## Stock Count barcode scanner slice — 30 December 2026

- The live HMX `productbarcodescanner` contract was inspected read-only. HMX only
  accepts Stock Count imports while the count is In Progress, rejects products
  outside the count scope, increments an existing product/location line, and
  creates a new manual line at the first selected location with system quantity
  zero.
- ERP GS Shop now stores a company-scoped product barcode, exposes
  `/app/inventory-stock-counts/<id>/scanner/`, and accepts one or a bounded JSON
  list of barcode scans. Product barcode, SKU, and explicit product-id payloads
  are supported by the mobile adapter; non-stockable, inactive, cross-company,
  out-of-scope, invalid-quantity, and non-In-Progress imports are rejected
  before any write.
- Existing counting lines are incremented and new lines are bulk-created as
  manual lines. The endpoint and page remain Inventory-owned; no scanner truth
  is introduced in Purchase or a shared core workflow.
- Verification: Django system check, `git diff --check`, and the focused Stock
  Count/scanner regression suite pass (10 tests). HMX's broader multi-barcode,
  lot/serial marker, package, and UoM-conversion scanner flows remain outside
  this slice.

## Picking scan event slice — 31 December 2026

- The live HMX Scan & Complete source was re-read for the accepted-scan event,
  idempotent request, and controlled Undo contracts. HMX requires an operator
  and client request ID, resolves UPC-A/EAN-13 equivalents, keeps accepted scan
  history immutable, exposes the accepted log for review, and reverses Done Qty
  atomically without deleting the event.
- GS Shop `InventoryPickingScanEvent` now carries the Picking/line/product/lot,
  operator, accepted quantity and unit snapshot, scan time, client request ID,
  immutable event guard, indexed operator request idempotency, and audited Undo
  fields. The mobile Picking scanner passes a client request ID, supports the
  same UPC-A/EAN-13 fallback, shows accepted-vs-Done review state, and exposes
  Undo only for the operator or Inventory Administrator/Manager/Supervisor.
  `/app/inventory-picking-scanner/` now supplies a company/branch-scoped work
  queue and exact Picking-reference opener before the scan screen.
- Undo locks the event, Picking, and line in one transaction; repeated Undo with
  the same request ID is idempotent, while direct event mutation and deletion
  are rejected. No test, migration, build, or deployment was run for this
  source-only slice.
- GS Shop now owns an `InventoryPickingBatch` work queue with Confirmed/Ready/
  Done/Cancelled lifecycle, member Pickings, deterministic multi-document scan
  routing, batch-scoped accepted events, review, and Undo. Accepted scans now
  also create an unposted `InventoryPickingScanMove` staging row, which is the
  local equivalent of HMX's scan-created Move; Validate closes those staged
  rows and continues to post the existing reservation ledger exactly once.
  Product scan barcodes support an active quantity factor and unit snapshot,
  including UPC-A/EAN-13 fallback. HMX-compatible Batch Operation detail,
  scan, Undo, and lifecycle API paths are now exposed under
  `/api/batch-operations/`; the local session/CSRF boundary remains the
  platform adapter for HMX's mobile auth. Product master now also exposes
  None/Lot/Serial tracking so scan-time lot requirements and serial quantity
  rules can follow the HMX product contract.

## Mobile device and shipment-chain slice — 31 December 2026

- Inventory scanner devices now have company/branch/warehouse scope, assigned
  operator, active flag, hashed bearer credential, last-seen audit, and a
  privileged one-time token rotation endpoint. Picking and Batch Operation APIs
  accept either the existing session/CSRF boundary or a scoped `Authorization:
  Bearer` device token.
- `InventoryShipmentChain` and `InventoryShipmentChainLine` persist HMX-style
  Pick → Pack → Delivery demand links. Creation validates same-company and
  same-warehouse stages, matches product/lot demand deterministically, prevents
  target over-allocation, and exposes create/detail/start/refresh/cancel API
  contracts. Released chain identity and demand links are immutable.
- These additions remain source-only in this worktree. No migration, test,
  build, or deployment was run.

## Background Validate and operation wizard slice — 31 December 2026

- Batch Operation Validate now queues an idempotent
  `InventoryPickingValidationJob` through Celery. The Batch lifecycle moves
  through `Validating` to `Done` or `Failed`; the job stores attempts, timestamps,
  error text, result IDs, and the client request ID. Repeated requests with the
  same request ID return the original job instead of duplicating stock posting.
- The Validate wizard now accepts `immediate_transfer`, `create_backorder`,
  `package_policy` (`preserve`, `require_packed`, or `skip`), and `route_policy`
  (`native` or `defer`). Immediate transfer fills Done from reserved quantities;
  backorder creation and package validation/dispatch follow the selected policy.
  Job polling is available at `/api/batch-operations/<batch>/validation/<job>`.
- This remains source-only until the pending migration and runtime verification
  are explicitly approved.

## Ownership and adaptation

`modules.inventory` is the ERP GS Shop owner for new Inventory capability.
Existing `core.Product`, `core.Warehouse`, and immutable `core.StockMove` are
retained as shared master/ledger contracts so Purchase, Construction, POS, and
Manufacturing do not fork stock truth. The older
`modules.purchase.PurchaseInventoryTransfer` remains available for legacy
receipt-linked flows as an explicit adapter; the Inventory workspace now uses
`InventoryTransfer` as its native owner. The adapter is migration input, not a
second parallel Inventory implementation.

## Inventory Accounting parity slice — 30 December 2026

- The live HMX `core_inventory_accounting` source was inspected read-only at
  version `1.1.23`. Its accounting owner covers receipt/issue valuation,
  immutable stock-finance provenance, landed cost, and Stock Count gain/loss
  accounts. The GS Shop implementation remains adapted rather than a 1:1 port.
- GS Shop Finance now consumes outbound receipt layers FIFO and records the
  layer-to-StockMove relationship in `InventoryCostLayerConsumption`. Valuation
  snapshots prefer remaining receipt-layer value and retain balance cost only
  as the legacy fallback for unreplayed positions.
- Stock Count lines snapshot unit cost and allow a final unit-cost snapshot;
  count gains create an inbound cost layer, count gain/loss events can use
  dedicated accounts, and a changed final cost creates an idempotent Finance
  `stock_count_revaluation` event with separate revaluation gain/loss accounts.
  The Stock Count now carries an accounting cost block with manager/admin
  approval, warehouse account resolution, and a separate reversal action that
  reverses posted cost journals without rewriting immutable movement history.
- Product accounting rules now accept an Inventory account and the Finance
  resolver applies explicit product mapping → variant/product rule → product
  category rule → company Inventory setting fallback in one bounded lookup.
  The category fallback is covered by the Inventory accounting regression suite.
- Verification is code-only: `py_compile`, `git diff --check`, migration apply,
  Django system checks, the FIFO/negative-stock/warehouse-reconciliation
  accounting regressions, Stock Count approval/reversal regressions, and the
  focused accounting/inventory suite (65 tests) pass. Native Scale Guard reports
  zero new findings. No HMX UI/browser fixture comparison was possible in the
  current environment, so this remains an implementation-complete adapted slice,
  not a runtime-certified 1:1 claim.

## Current verification matrix

| Concern | HMX reference | ERP GS Shop owner | Status | Evidence / remaining work |
| --- | --- | --- | --- | --- |
| Location hierarchy | `core_inventory.stocklocation` | `InventoryLocation` | ADAPTED | Company/branch/warehouse scope, bounded ancestry, View/Internal/Virtual usage, barcodes, packing/delivery/expired flags, sequence, and recursive-parent guards exist. Virtual locations are model-supported but intentionally hidden from the operator form. |
| Capacity | Location capacity fields and states | `InventoryLocation` | ADAPTED | Length/width/height, volume, occupied/available volume, fulfilment percentage, and Not Configured/Incomplete/Empty/Available/Full/Over Capacity states exist. `refresh_inventory_location_capacity` now refreshes occupied volume from dimensional lot balances after stock writes and Stock Count adjustments. |
| Removal strategy | FIFO / FEFO | `InventoryLocation` | ADAPTED | Policy is stored, validated, and applied by the reservation allocator after location priority. Picking-batch allocation remains deferred. |
| Lot and serial identity | HMX stock lot/serial | `InventoryLotSerial` | ADAPTED | Product/company identity, unique name, barcode, lot/serial type, expiry/alert date, active/out state, dimensional volume, and expiry flags exist. Movement details now carry optional lot identity; specialized serial scanning remains deferred. |
| Stock balances | HMX on-hand/reserved/available positions | `InventoryStockBalance` | ADAPTED | Product, warehouse, internal location, optional lot, company/vendor ownership, cost, incoming date, and last movement are represented. Reservation, release, consumption, put-away, vendor receipt/reversal, and exact movement provenance keep on-hand/reserved/available consistent under row locks. |
| Immutable movement integration | HMX inventory transactions | `core.StockMove` + `InventoryBalanceEvent` | ADAPTED | One idempotency event per immutable movement updates warehouse/location balances. Single saves use a signal; every known bulk writer in Purchase and Construction explicitly invokes the batch synchronizer. A bounded replay command migrates legacy ledger rows. |
| Internal transfer | HMX transfer workflow | `InventoryTransfer`, `InventoryTransferLine` | ADAPTED | Inventory-owned Draft → Ready → In Transit → Done/Cancelled workflow, bounded product lines, source-stock validation, exact source/destination location and lot fields, two immutable stock moves, and Inventory balance synchronization are implemented. Picking chains and legacy Purchase adapter migration remain deferred. |
| Reordering rules | HMX replenishment policy | `InventoryReorderRule` | ADAPTED | Per-product/warehouse minimum, maximum, fixed-or-up-to-max quantity, Buy/Internal route, source warehouse, vendor, lead time, branch scope, and active state exist. |
| Replenishment review | HMX replenishment planning | `InventoryReplenishmentSnapshot` + Purchase Request/Inventory Transfer hand-offs | ADAPTED | Bounded evaluation materializes Due/Healthy/Inactive, available quantity, suggested quantity, route, source/vendor, and need-by date. Due Buy snapshots create one linked Draft Purchase Request and Due Internal snapshots create one linked native Inventory Transfer idempotently. Automatic approval/RFQ conversion remains deferred. |
| Inventory roles | HMX Administrator/Manager/Supervisor/User | `modules.inventory.security` | ADAPTED | Four corresponding groups are provisioned after migration with Inventory, shared ledger/master, and adapted transfer permissions. Exact HMX record-rule semantics remain deferred. |
| Workspace and mobile shell | HMX menu/views | module-owned entity/workspace registries + barcode adapter | ADAPTED / HMX-PARTIAL | The Inventory workspace now links a responsive scanner, overview dashboard, barcode CSV import, stock controls, route executions, landed costs, cost layers, reconciliation, and vendor receipts. Stock Count and Picking records expose a GS Shop mobile scanner flow with Camera/browser fallback; scanner devices have scoped bearer auth, while exact HMX hardware integration remains unverified. |
| Counts and adjustments | HMX `stock_count`, `stock_count_line`, warehouse freeze, and product barcode scanner | `InventoryStockCount`, `InventoryStockCountLine`, `InventoryStockFreeze`, Stock Count scanner adapter | ADAPTED / HMX-PARTIAL | Draft → Confirm → In Progress → Complete → Validate and In Progress/Completed → Cancel are implemented. Confirm freezes the warehouse and creates a bounded balance snapshot; Validate posts exact location/lot gains or losses as immutable Stock Moves, updates product/balance/lot snapshots, records idempotency events, and releases the freeze atomically. Product, lot/serial, and package-content barcode scanning now match HMX's In Progress/scope/increment/new-manual-line contract. Stock Count unit-cost snapshots, dedicated gain/loss accounts, warehouse-aware cost revaluation, manager/admin approval, and a separate reversal action are adapted; the local freeze conservatively locks the whole warehouse instead of permitting non-overlapping scopes. Background generation above 1,000 lines, category scanner flows, and exact HMX runtime verification remain deferred. |
| Reservations | HMX balance reservation services | `InventoryReservation`, `InventoryReservationAllocation` | ADAPTED | Draft → Reserve (full or explicit partial) → Release/Consume and Draft → Cancel are implemented. Candidate balance rows are bounded and locked in primary-key order, company- and vendor-owned active/non-expired stock is allocated by location priority plus FIFO/FEFO, ordinary outbound movements cannot consume reserved stock, and Consume posts one immutable Stock Move and balance event per exact allocation. Whole-warehouse Stock Count freeze blocks Reserve, Release, and Consume. Allocation amendment, backorder creation, and automatic order linkage remain deferred. |
| Outbound picking | HMX `transfer` / `stock_demand` outbound workflow | `InventoryPicking`, `InventoryPickingLine`, `InventoryPickingBatch` + Picking Scanner | ADAPTED / HMX-PARTIAL | Draft → Confirm → Check Availability → Partially Available/Ready → Validate/Done, Unreserve, Cancel, and Reset to Draft are implemented. Demand lines carry requested, reserved, and operator-entered done quantities. Availability uses bounded batch reservation with deterministic locks; Validate posts immutable outbound moves/events and creates a Draft backorder for unmet demand. The responsive entity shell and HMX-compatible Batch Operation API expose single-Picking and multi-document Batch Picking scanners that resolve product/lot/multibarcode inputs into exact demand lines, apply quantity factors, stage scan moves without double-posting the ledger, increment Done quantity with reserved caps, record immutable accepted scan events with operator/request idempotency, review Accepted-vs-Done mismatches, and support controlled atomic Undo before Validate. Batch approval, shipment-chain demand links, scoped device bearer auth, background Validate jobs, and wizard policies are implemented; runtime certification remains open. |
| Packing and delivery | HMX packages, multi-step shipment chains, POD | `InventoryPackage`, `InventoryPackageAllocation`, `InventoryPackageMovementHistory`, `InventoryProofOfDelivery`, `InventoryShipmentChain` | ADAPTED / HMX-PARTIAL | Package type/master data, bounded package allocation, append-only package/content history, lifecycle updates during Picking validation, carrier/tracking metadata, signature/evidence validation, mobile POD capture, and Pick → Pack → Delivery demand-chain persistence/API are implemented and exposed by the Inventory owner. Carrier dispatch integration, specialized barcode execution, and runtime/browser parity remain open. |
| Routes and put-away | HMX routes/rules | `InventoryRouteRule`, `InventoryPutawayRule`, `InventoryRouteExecution` | ADAPTED / HMX-PARTIAL | Explicit receipt-putaway/internal-pull/cross-dock route contracts, product/default put-away rules, and persisted multi-step execution exist. HMX-specific route wizard and asynchronous chain behavior remain unverified. |
| Valuation and accounting | Inventory accounting extensions | `InventoryValuationSnapshot`, cost layers, landed cost, reconciliation + `modules.finance` | ADAPTED / HMX-PARTIAL | FIFO outbound valuation now consumes and records receipt layers; remaining-layer values drive valuation snapshots; Stock Count gain/loss and final-cost revaluation journals are supported. Product/variant/category/warehouse Inventory account resolution, immutable stock-finance ledger checks, negative-stock COGS settlement/revaluation, manager/admin cost approval, reversal, and warehouse-dimension reconciliation are implemented. Exact HMX fixture/runtime verification remains open. |
| Goods Receipt → Accounting | HMX receiving/payables hand-off | Purchase Goods Receipt + Finance StockMove adapter + existing Invoice/Payment workflow | ADAPTED / MODULAR | All native StockMove writers (receipt, transfer/route, reservation/picking, stock count, vendor-owned receipt, and return) emit through one bounded, idempotent Finance valuation adapter. The received receipt exposes Purchase-owned `Create Vendor Bill`, which reuses PO provenance and creates a Draft vendor bill. Invoice posting and outgoing payment remain Finance-owned; Inventory has no bill or payment engine and standard receipt validation does not auto-pay. |
| Barcode, dashboards, reports, imports, schedulers | Base and extension UI/services | Inventory scanner/overview/import views + management commands | ADAPTED / HMX-PARTIAL | Barcode lookup and responsive scanner are company-scoped; CSV import is bounded to 1,000 rows; Stock Count and Picking now have basic GS Shop mobile scan choreography with product/lot input, camera fallback, and scoped device bearer auth; overview/report/reconciliation commands and operational refresh are available. HMX-specific dashboards and scheduler payloads are not source-verified 1:1. |
| Inventory extension add-ons | HMX extension manifests | `docs/hmx-inventory-addon-owner-audit.md` | PARTIAL / NOT VERIFIED | 19 directories are catalogued with local owners where a defensible mapping exists; NOT VERIFIED rows explicitly remain open for source-level workflow, security, rollback, UI, and scale parity. |

## Scale and migration contract

- Movement synchronization accepts at most 1,000 saved movements per
  transaction, locks immutable ledger rows, loads locations and balances in
  fixed queries, aggregates deltas in memory, and uses bulk create/update.
- `sync_inventory_balances` performs a complete legacy replay by bounded
  primary-key cursor batches. `InventoryBalanceEvent` makes retries idempotent.
- Replenishment evaluation accepts at most 250 rules per transaction, builds
  exact product/warehouse predicates, aggregates available stock in one query,
  and bulk-creates or bulk-updates the latest snapshots.
- `evaluate_inventory_replenishment` performs complete evaluation by bounded
  keyset batches.
- Stock Count confirmation and validation accept at most 1,000 lines, 100
  selected locations, and 1,000 selected products. Snapshot and adjustment
  writes are bulk operations. Larger counts fail explicitly and remain
  complete-data background-workflow work, rather than silently dropping lines.
- Counting Lines use the shared 25-row paginated entity list and exact-record
  edits instead of rendering an unbounded inline formset.
- Reservation allocation considers at most 1,000 matching stock positions per
  transaction and fails explicitly above that bound. Header, warehouse,
  allocation, balance, product, and lot rows use deterministic locks; balance,
  movement, event, and allocation writes are bulk operations. Reservation
  Allocations are read-only in the operator UI.
- Outbound Picking accepts at most 250 demand lines and 5,000 candidate stock
  positions per transaction. Check Availability reserves all lines in fixed
  query batches; Unreserve and Validate aggregate by balance and product and use
  bulk writes. The 2-versus-12 line fixture proves Check Availability and
  Validate query counts do not grow with line count.
- Interactive lists continue through the shared scoped, searched, paginated
  entity view; no Inventory service returns an unbounded result set.
- Stock Count barcode imports accept at most 1,000 scan rows and resolve products
  in bounded set-based queries before bulk-creating or bulk-updating lines.

## Verification recorded for the current foundation

- Five no-database Inventory registry/domain tests pass.
- Seven PostgreSQL Inventory integration tests pass, covering idempotent replay,
  single-movement synchronization, scope validation, reorder policy, Due to
  Healthy replenishment changes, and query-growth fixtures.
- The 2-versus-12 movement fixture proves balance-sync query count does not grow
  with movement count.
- The 2-versus-12 rule fixture proves replenishment-evaluation query count does
  not grow with rule count.
- Six PostgreSQL Stock Count tests pass: full variance lifecycle, freeze and
  cancel behavior, stale-snapshot rollback, exact manual-line editing, generic
  entity action dispatch, and 2-versus-12 line query-growth checks for both
  Confirm and Validate.
- Nine PostgreSQL Reservation tests pass: location-priority allocation,
  FIFO/FEFO behavior, sequential anti-oversell with explicit partial reserve,
  concurrent row-lock anti-oversell, release (including a newly expired lot),
  immutable movement/event consumption, lot and product updates,
  Stock Count freeze interoperability, reserved-stock protection for ordinary
  outbound movements, generic workflow dispatch, and 2-versus-12 allocation
  query-growth checks for Reserve and Release.
- Five no-database registry tests, 15 Inventory foundation PostgreSQL tests, and
  28 reservation/picking/count/package/POD PostgreSQL tests pass with the local
  migration applied (48 focused tests total). The test database is reused with
  `--keepdb` because the existing disposable database name already exists in
  this environment.
- Eight PostgreSQL Outbound Picking tests pass: full reserve-to-ledger lifecycle,
  partial availability and Draft backorder, unreserve/recheck replacement,
  cancel/reset, Stock Count freeze rollback, responsive line-form input,
  generic workflow dispatch, and 2-versus-12 line query-growth checks.
- The focused foundation and remaining Inventory module suites pass together
  for 48 tests, including the real PostgreSQL reservation concurrency test.
- Rollback-only PostgreSQL smokes passed for cross-dock source → intermediate →
  destination execution, vendor receipt posting/reversal, vendor-owned
  reservation consumption, and landed-cost allocation/reversal. Each smoke ran
  inside a transaction and rolled its temporary rows back.
- Six directly affected Purchase receipt, return, and transfer regressions pass,
  including their existing query-growth fixtures.
- Python compilation, Django system check, migration drift (`No changes
  detected`), and `git diff --check` pass.
- Native Scale Guard passes with zero new SG001-SG004 findings. It reports the
  replenishment aggregate as one allowed SG002 because its grouped output is
  bounded by the validated 250-rule transaction limit, and the two Stock Count
  exact-position reads as allowed SG002 findings bounded by the validated
  1,000-line limit. The pre-commit executable is unavailable, so configured
  pre-commit is **NOT RUN**.

## Deployment state

Purchase commit `c5eaab4` is deployed. Inventory foundation commit `e253611`,
Stock Count commit `6f1f625`, Reservation commit `9754656`, and migrations
`0001` through `0006` are in the same repository/worktree. Migrations `0007`
through `0014` are applied to the local development database. Production
Inventory migration, legacy replay, replenishment evaluation, accounting
replay, and deployment remain pending; this document does not claim Inventory
is deployed or 1:1.
