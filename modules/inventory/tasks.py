"""Celery workers for Inventory background operations."""

from celery import shared_task

from .batch_picking_scanner import run_inventory_picking_batch_validation


@shared_task(name="inventory.validate_picking_batch", ignore_result=True)
def validate_inventory_picking_batch_task(job_id):
    run_inventory_picking_batch_validation(job_id)
    return job_id

