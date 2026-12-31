from django.contrib import admin

from addons.manufacturing.gs_manuf.models import (
    BillOfMaterial,
    BillOfMaterialLine,
    ManufacturingByproduct,
    ManufacturingCostActualization,
    ManufacturingJobOrderSplit,
    ManufacturingLabor,
    ManufacturingMasterSchedule,
    ManufacturingMaterialConsumption,
    ManufacturingReworkOrder,
    ManufacturingScrap,
    ManufacturingUnbuildOrder,
    ManufacturingOrder,
    ManufacturingOrderMaterial,
    ManufacturingJobOrder,
    ManufacturingOperation,
    ManufacturingOutput,
    ManufacturingPlan,
    ManufacturingPlanLine,
    ManufacturingRecord,
    ManufacturingWorkCenter,
    ManufacturingWorkCenterGroup,
    ManufacturingWorkCenterSchedule,
)

from .models import (
    ConstructionProject,
    MaintenanceRequest,
    Project,
    ProjectTask,
    QualityInspection,
    WorkPackage,
)


class BOMLineInline(admin.TabularInline):
    model = BillOfMaterialLine
    extra = 1


@admin.register(BillOfMaterial)
class BillOfMaterialAdmin(admin.ModelAdmin):
    list_display = ("code", "company", "product", "output_quantity", "active")
    inlines = [BOMLineInline]


@admin.register(ManufacturingWorkCenter)
class ManufacturingWorkCenterAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "status", "capacity", "hourly_cost", "active")


@admin.register(ManufacturingOperation)
class ManufacturingOperationAdmin(admin.ModelAdmin):
    list_display = ("bom", "sequence", "name", "work_center", "duration_minutes", "active")
    list_filter = ("active",)


@admin.register(ManufacturingByproduct)
class ManufacturingByproductAdmin(admin.ModelAdmin):
    list_display = ("bom", "product", "quantity", "produced_quantity", "warehouse", "stock_move")
    readonly_fields = ("produced_quantity", "stock_move")


@admin.register(ManufacturingMaterialConsumption)
class ManufacturingMaterialConsumptionAdmin(admin.ModelAdmin):
    list_display = ("material", "quantity", "unit_cost", "stock_move", "consumed_at")
    readonly_fields = ("material", "reservation", "stock_move", "quantity", "unit_cost", "consumed_at")


@admin.register(ManufacturingOutput)
class ManufacturingOutputAdmin(admin.ModelAdmin):
    list_display = ("manufacturing_order", "kind", "product", "quantity", "stock_move", "produced_at")
    readonly_fields = ("manufacturing_order", "byproduct", "product", "warehouse", "kind", "quantity", "stock_move", "produced_at", "created_by")


for model in [
    ManufacturingScrap,
    ManufacturingUnbuildOrder,
    ManufacturingReworkOrder,
    ManufacturingWorkCenterGroup,
    ManufacturingLabor,
    ManufacturingWorkCenterSchedule,
    ManufacturingPlan,
    ManufacturingPlanLine,
    ManufacturingMasterSchedule,
    ManufacturingCostActualization,
    ManufacturingJobOrderSplit,
]:
    admin.site.register(model)


@admin.register(ManufacturingJobOrder)
class ManufacturingJobOrderAdmin(admin.ModelAdmin):
    list_display = ("name", "manufacturing_order", "operation", "work_center", "status", "planned_quantity", "produced_quantity")
    list_filter = ("status",)


@admin.register(ManufacturingRecord)
class ManufacturingRecordAdmin(admin.ModelAdmin):
    list_display = ("name", "job_order", "status", "processed_quantity", "rejected_quantity", "operator")
    list_filter = ("status",)


class ProjectTaskInline(admin.TabularInline):
    model = ProjectTask
    extra = 1


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "status", "progress", "start_date", "end_date")
    inlines = [ProjectTaskInline]


class WorkPackageInline(admin.TabularInline):
    model = WorkPackage
    extra = 1


@admin.register(ConstructionProject)
class ConstructionProjectAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "company", "customer", "status", "progress", "contract_value")
    inlines = [WorkPackageInline]


for model in [ManufacturingOrder, QualityInspection, MaintenanceRequest]:
    admin.site.register(model)


@admin.register(ManufacturingOrderMaterial)
class ManufacturingOrderMaterialAdmin(admin.ModelAdmin):
    list_display = ("manufacturing_order", "component", "required_quantity", "consumed_quantity", "unit_cost", "stock_move")
    readonly_fields = ("stock_move",)

