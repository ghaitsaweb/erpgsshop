# Purchase parity modularity contract

Purchase parity is split by behavior owner. The base Purchase module owns the
common PR/RFQ/PO, vendor pricelist, receiving, stock demand, transfer, billing,
and approval behavior. HMX extension owners stay in physical `gs_` add-ons:

| Owner | Add-on | Contract |
| --- | --- | --- |
| `core_manuf_purchase` | `gs-manuf-purchase` | Generic after-workflow hook converts bounded direct MRP shortages into one idempotent draft PR. |
| `intercomp_sale_purchase` | `gs-intercomp-sale-purchase` | Confirmed Sale Order → Purchase Request and approved Purchase Order → Sale Order handoffs use explicit target company/customer/warehouse selection; product mapping is SKU-scoped and atomic. |
| `core_purchase_sg` | `gs-purchase-sg` | Active SG tax profile validates Purchase currency and GST registration before PO approval. |
| `core_purchase_mcp` | `gs-purchase-mcp` | Authenticated, company-scoped, read-only Purchase catalog/snapshot API; writes remain behind the governed workflow boundary. |

Cross-module behavior is delivered through the generic AppHub workflow hook
registry. Add-ons do not modify another module's models or central entity
tables. All interactive API reads are bounded and all handoff writes are
transactional and idempotent.
