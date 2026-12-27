from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Company, Employee

from .models import Department, JobPosition, ManpowerRequisition, ManpowerRequisitionFulfillment
from .recruitment import record_manpower_requisition_fulfillment


class ManpowerRequisitionFulfillmentTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user("fulfillment-user", password="test-password-123")
        self.company = Company.objects.create(code="MPF", name="Fulfillment Company")
        department = Department.objects.create(company=self.company, code="OPS", name="Operations")
        self.position = JobPosition.objects.create(
            company=self.company,
            department=department,
            code="OPS-FULFILL",
            name="Operations Associate",
        )
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="MPF-001",
            name="Fulfillment Employee",
            department_record=department,
            job_position=self.position,
        )
        self.requisition = ManpowerRequisition.objects.create(
            company=self.company,
            request_type=ManpowerRequisition.RequestType.REPLACEMENT,
            department=department,
            job_position=self.position,
            requested_headcount=1,
            expected_join_date=date(2027, 2, 1),
            reason="Replacement demand",
            status="approved",
        )

    def test_fulfillment_records_employee_and_closes_slot(self):
        fulfillment = record_manpower_requisition_fulfillment(
            self.requisition,
            self.employee,
            self.user,
            note="Employee handoff completed",
        )

        self.requisition.refresh_from_db()
        self.assertEqual(fulfillment.employee_id, self.employee.pk)
        self.assertEqual(self.requisition.fulfilled_headcount, 1)
        self.assertEqual(self.requisition.fulfilled_by_id, self.user.pk)
        self.assertIsNotNone(self.requisition.fulfilled_at)
        self.assertEqual(ManpowerRequisitionFulfillment.objects.count(), 1)

    def test_duplicate_or_over_capacity_fulfillment_is_rejected(self):
        record_manpower_requisition_fulfillment(self.requisition, self.employee, self.user)

        with self.assertRaisesMessage(ValidationError, "already fulfills"):
            record_manpower_requisition_fulfillment(self.requisition, self.employee, self.user)
