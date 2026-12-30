# HMX Inventory add-on owner audit

This is a clean-room ownership audit of the Inventory-related HMX add-ons found
under `/home/yusufmjt/hmx-human-resources-port8000-latest` on
`192.168.0.108`. It records the local owner and verification state; it does not
copy HMX code and does not claim behavioral parity without local tests.

The reference currently contains 19 Inventory-related directories (including
the asset accounting companion; the earlier foundation note counted 15
additional add-ons before the master/portal and companion variants were
included).

| HMX add-on | Local owner | Status | Boundary |
| --- | --- | --- | --- |
| `core_inventory` | `modules.inventory` | ADAPTED | Base locations, lots, balances, counts, reservations, picking, packages, POD, replenishment, transfer, put-away, routes and valuation slices are owned here. |
| `core_inventory_accounting` | `modules.finance` + `modules.inventory` | ADAPTED / HMX-PARTIAL | Finance owns the batched, idempotent StockMove valuation adapter and journal/payment lifecycle; Inventory owns valuation snapshots, receipt cost layers, landed-cost journal payloads, reconciliation, and reversal. Purchase owns the Goods Receipt → Draft Vendor Bill hand-off. Warehouse-dimension parity and exact HMX journal screens remain unverified 1:1. |
| `core_inventory_intelligence` | — | NOT VERIFIED | No local owner or clean-room workflow mapping verified. |
| `core_inventory_ph` | — | NOT VERIFIED | No local owner or clean-room workflow mapping verified. |
| `core_inventory_purchase` | `modules.purchase` + `addons/purchase/gs_purchase_inventory` | PARTIAL | Purchase receipt/return adapters exist; complete extension-specific workflow and reports are not verified. |
| `core_inventory_reconstruct` | — | NOT VERIFIED | No local owner or clean-room workflow mapping verified. |
| `core_inventory_sale` | `modules.sales` | PARTIAL | Sales stock/accounting integration exists; extension-specific inventory workflow and rollback are not verified. |
| `core_asset_inventory` | — | NOT VERIFIED | Asset inventory ownership and reconciliation are not verified. |
| `core_asset_inventory_accounting` | — | NOT VERIFIED | Asset inventory accounting ownership and reconciliation are not verified. |
| `core_catering_inventory` | — | NOT VERIFIED | No local catering inventory owner verified. |
| `core_construction_inventory` | `modules.construction` | PARTIAL | Construction material stock integration exists; extension-specific inventory workflow and reports are not verified. |
| `core_construction_purchase_inventory` | `modules.construction` + `modules.purchase` | PARTIAL | Construction purchasing bridge exists; extension-specific approval, receipt and rollback are not verified. |
| `core_it_inventory` | — | NOT VERIFIED | No local IT inventory owner or workflow mapping verified. |
| `core_pos_inventory` | `modules.pos` + `modules.inventory` | PARTIAL | POS inventory/accounting integration exists; barcode/mobile and extension-specific reconciliation are not verified. |
| `core_purchase_inventory` | `modules.purchase` + `addons/purchase/gs_purchase_inventory` | PARTIAL | Purchase inventory adapter is owned and isolated; all HMX extension behaviors are not verified. |
| `core_rental_inventory` | — | NOT VERIFIED | No local rental inventory owner or lifecycle mapping verified. |
| `core_tms_inventory` | — | NOT VERIFIED | No local TMS inventory owner or transport hand-off mapping verified. |
| `master_sale_inventory` | `modules.sales` | PARTIAL | Shared sales owner exists; master extension parity is not verified. |
| `master_sale_inventory_portal` | — | NOT VERIFIED | No local portal-specific owner or permission mapping verified. |

## Stop condition

The adapted/partial rows are ownership mappings, not a claim that every HMX
screen, report, security rule, reconciliation path, or rollback is 1:1. The
remaining NOT VERIFIED rows require a separate source inspection and focused
tests before they can be promoted to ADAPTED.
