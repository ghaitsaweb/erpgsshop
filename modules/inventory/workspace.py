from modules.apphub.workspaces import register_workspace_contribution


def register_inventory_workspace():
    register_workspace_contribution(
        "inventory",
        group_label="Warehouse Execution",
        group_icon="W",
        items=[
            {"url": "/app/inventory-picking-scanner/", "label": "Picking Scanner"},
            {"url": "/app/inventory-scanner/", "label": "Mobile Barcode Scanner"},
            {"entity": "inventory-scanner-profiles", "label": "Picking Scanner Profiles"},
            {"entity": "inventory-scanner-devices", "label": "Scanner Devices"},
            {"entity": "inventory-product-barcodes", "label": "Product Scan Barcodes"},
            {"url": "/app/inventory-reports/overview/", "label": "Inventory Overview"},
            {"url": "/app/inventory-import/barcodes/", "label": "Import Barcodes"},
            {"entity": "inventory-pickings", "label": "Outbound Pickings"},
            {"entity": "inventory-picking-batches", "label": "Picking Batches"},
            {"entity": "inventory-shipment-chains", "label": "Shipment Chains"},
            {"entity": "inventory-picking-validation-jobs", "label": "Validation Jobs"},
            {"entity": "inventory-picking-lines", "label": "Picking Lines"},
            {"entity": "inventory-packages", "label": "Packages"},
            {"entity": "inventory-package-allocations", "label": "Package Allocations"},
            {"entity": "inventory-proof-of-deliveries", "label": "Proof of Delivery"},
        ],
    )
    register_workspace_contribution(
        "inventory",
        group_label="Inventory Control",
        group_icon="I",
        items=[
            {"entity": "inventory-stock-balances", "label": "Stock Balance"},
            {"entity": "inventory-reservations", "label": "Reservations"},
            {"entity": "inventory-reservation-allocations", "label": "Reservation Allocations"},
            {"entity": "inventory-stock-counts", "label": "Stock Counts"},
            {"entity": "inventory-stock-count-lines", "label": "Counting Lines"},
            {"entity": "inventory-replenishment", "label": "Replenishment Review"},
            {"entity": "inventory-vendor-receipts", "label": "Vendor-Owned Receipts"},
        ],
    )
    register_workspace_contribution(
        "inventory",
        group_label="Planning & Transfers",
        group_icon="P",
        items=[
            {"entity": "inventory-reorder-rules", "label": "Reordering Rules"},
            {"entity": "inventory-putaway-rules", "label": "Put-away Rules"},
            {"entity": "inventory-route-rules", "label": "Route Rules"},
            {"entity": "inventory-valuation-snapshots", "label": "Inventory Valuation"},
            {"entity": "inventory-transfers", "label": "Internal Transfers"},
            {"entity": "inventory-route-executions", "label": "Route Executions"},
            {"entity": "inventory-route-steps", "label": "Route Steps"},
            {"entity": "inventory-landed-costs", "label": "Landed Costs"},
            {"entity": "inventory-valuation-reconciliations", "label": "Valuation Reconciliation"},
            {"entity": "inventory-cost-layers", "label": "Cost Layers"},
        ],
    )
    register_workspace_contribution(
        "inventory",
        group_label="Master Data",
        group_icon="M",
        items=[
            {"entity": "inventory-locations", "label": "Locations"},
            {"entity": "inventory-lots", "label": "Lot / Serial Numbers"},
            {"entity": "inventory-movement-details", "label": "Movement Location/Lot Details"},
            {"entity": "inventory-package-types", "label": "Package Types"},
            {"entity": "inventory-package-history", "label": "Package History"},
        ],
    )
