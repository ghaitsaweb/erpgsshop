# HMX Purchase extension-owner execution audit

This is the owner-level parity ledger for the six-track Purchase pass. HMX is
the read-only reference; ERP GS Shop keeps each concern in the smallest local
module that owns its data and workflow. “ADAPTED” means the local owner is
implemented and bounded, not that the source code is identical.

| HMX extension owner | ERP GS Shop owner | Status | Evidence / boundary |
| --- | --- | --- | --- |
| `core_purchase_accounting` | `modules.purchase.invoice_extension`, `modules.finance` | ADAPTED | Purchase bill/accounting provenance and scoped document actions are module-owned; multi-tax/global-discount hooks now feed Purchase totals. |
| `core_purchase_inventory` | `addons.purchase.gs_purchase_inventory`, `modules.inventory` | ADAPTED | Stock-check settings, snapshots, PR/RFQ/PO tabs/actions, and bounded workflow guards remain a separate installable add-on; inventory models are not folded into Purchase. |
| `core_inventory_purchase` | `modules.inventory`, `modules.purchase` receiving/return services | ADAPTED | Receipt, return, transfer, three-way-match, and purchase-side inventory effects are kept at their respective owners. |
| `core_purchase_budget` | `modules.purchase.budget`, `ProductBudget`, reservation/commitment ledger, and budget report | ADAPTED / HMX-PARTIAL | PR reservation, PO commitment take-over, cancel/reject release, close-time received-value retention, idempotency, row locking, and movement audit are covered by the focused Budget suite. HMX's full header/monthly-allocation/kernel-currency UI remains adapted rather than 1:1. |
| `core_construction_purchase` | `modules.construction.procurement` + Purchase lifecycle hooks | ADAPTED / HMX-PARTIAL | Material Demand → PR is idempotent; approved PR reservation, PO take-over, budget blocking, and terminal-state rebuilds are covered by the focused Construction bridge suite. Full HMX construction header/tender/subcontract/UoM/budget-wizard behavior remains unverified. |
| `core_construction_purchase_inventory` | `modules.construction.procurement` + Purchase receiving lifecycle | ADAPTED / HMX-PARTIAL | PO provenance updates Construction delivered metrics on receipt and clears active exposure on cancellation. Full HMX Stock Demand/Transfer, backorder, and view behavior remains unverified. |
| `core_manuf_purchase` | No local manufacturing Purchase owner found | NOT VERIFIED | No manufacturing-specific Purchase module is present in this repository. |
| `intercomp_sale_purchase` | No local intercompany Purchase owner found | NOT VERIFIED | No intercompany sale/Purchase workflow owner is present; this must not be silently inferred from ordinary Purchase. |
| `core_localization_purchase` | `modules.localization`, `modules.finance.localization_packs`, `addons.purchase.gs_localization_purchase` | ADAPTED | Localization hooks stay outside core Purchase; country-specific behavior is opt-in and company-scoped. |
| `core_purchase_ph` | `addons.purchase.gs_purchase_ph`, `modules.purchase.localized_reports` | ADAPTED | PH Purchase PDF metadata uses Finance `CountryTaxProfile`; focused DB regression remains pending. |
| `core_purchase_sg` | No Singapore-specific Purchase owner found | NOT VERIFIED | No SG owner is present in this repository. |
| `core_purchase_mcp` | No MCP-specific Purchase owner found | NOT VERIFIED | No MCP owner is present in this repository. |

## Executed cross-cutting tracks

1. **Onchange/pricing:** bounded read-only document onchange endpoint and shared
   client asset for PR/RFQ/PO/Blanket template/product/header defaults; normal
   server-side form saves remain authoritative.
2. **Tax/discount:** `PurchaseTax` supports up to 20 ordered components per
   line, inclusive or additive calculation, immutable line snapshots, and
   document-level global discounts for RFQ, Blanket Order, and Purchase Order.
3. **Team/branch actions:** bounded Purchase Team routing actions are available
   on PR, RFQ, and PO lists; existing organization scope remains the branch
   boundary, without adding a competing branch field to Purchase.
4. **Dashboard visualization:** every Purchase analytics breakdown now exposes
   bounded percentage shares and a bar visualization in the generic analytics
   shell.
5. **Owner audit:** this ledger records the actual local owner and explicitly
   leaves absent or unverified extension owners unresolved.
6. **Regression/performance:** static checks, migration drift, rollback-only
   smoke checks, and native Scale Guard are the release gate. Full DB-backed
   suites remain reported separately when the reusable test schema is absent.

