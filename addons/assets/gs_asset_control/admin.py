from django.contrib import admin

from .models import (
    AssetMissingHistory,
    AssetMovement,
    AssetMovementLine,
    AssetPhysicalVerification,
    AssetPhysicalVerificationLine,
    AssetUsage,
    AssetUsageLine,
    EmployeeAssetRequest,
    EmployeeAssetRequestLine,
    EmployeeAssetReturn,
    EmployeeAssetReturnLine,
)


for model in (
    AssetMovement,
    AssetMovementLine,
    AssetUsage,
    AssetUsageLine,
    AssetPhysicalVerification,
    AssetPhysicalVerificationLine,
    AssetMissingHistory,
    EmployeeAssetRequest,
    EmployeeAssetRequestLine,
    EmployeeAssetReturn,
    EmployeeAssetReturnLine,
):
    admin.site.register(model)
