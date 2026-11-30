from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import connection
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Company, Employee
from modules.apphub.workspaces import APP_MENU_GROUPS
from modules.organization.models import UserOrganizationAccess

from .access import HR_MANAGER, HR_SUPERVISOR, HR_USER
from .dashboard import build_hr_analytics
from .lifecycle_checklists import (
    confirm_lifecycle_task,
    mark_overdue_lifecycle_processes,
    review_lifecycle_task,
    transition_lifecycle_process,
    update_lifecycle_task_deadline,
)
from .document_lifecycle import expire_employee_documents, transition_employee_document
from .forms import EmployeeDocumentForm
from .models import (
    DocumentType,
    Department,
    EmployeeChecklist,
    EmployeeChecklistTemplate,
    EmployeeDocument,
    EmployeeDocumentHistory,
    EmployeeLifecycleTask,
    EmployeeOffboarding,
    EmployeeOnboarding,
    LifecycleStatus,
)


class EmployeeLifecycleChecklistTests(TestCase):
    def setUp(self):
        self.manager = get_user_model().objects.create_superuser(
            username="lifecycle-manager", email="lifecycle@example.test", password="test-password-123"
        )
        self.client.force_login(self.manager)
        self.company = Company.objects.create(code="LCA", name="Lifecycle Company A")
        self.other_company = Company.objects.create(code="LCB", name="Lifecycle Company B")
        self.today = timezone.localdate()
        self.employee_user = get_user_model().objects.create_user(
            username="lifecycle-employee", email="employee@example.test", password="test-password-123"
        )
        self.department = Department.objects.create(
            company=self.company, code="PEOPLE", name="People"
        )
        self.foreign_department = Department.objects.create(
            company=self.other_company, code="OTHER", name="Other"
        )
        self.employee = Employee.objects.create(
            company=self.company,
            employee_id="LC-1",
            name="Lifecycle Employee",
            join_date=self.today,
            department_record=self.department,
            user=self.employee_user,
        )
        self.foreign_employee = Employee.objects.create(
            company=self.other_company,
            employee_id="LC-2",
            name="Foreign Employee",
            join_date=self.today,
            department_record=self.foreign_department,
        )
        self.onboarding = EmployeeOnboarding.objects.create(
            employee=self.employee,
            owner=self.manager,
            end_date=self.today + timedelta(days=30),
            checklist_weight=100,
        )

    def _template(
        self,
        number,
        *,
        lifecycle=EmployeeChecklist.Lifecycle.ONBOARDING,
        company=None,
        requires_evidence=False,
        activity_type=EmployeeChecklist.ActivityType.TO_DO,
        responsible_user=None,
    ):
        return EmployeeChecklist.objects.create(
            company=company or self.company,
            name=f"Lifecycle task {number}",
            lifecycle=lifecycle,
            sequence=number,
            activity_type=activity_type,
            responsible_user=responsible_user or self.manager,
            requires_evidence=requires_evidence or activity_type == EmployeeChecklist.ActivityType.UPLOAD_DOCUMENT,
        )

    def _assign_template(self, process, lines, *, name="Lifecycle Template"):
        lifecycle = (
            EmployeeChecklist.Lifecycle.ONBOARDING
            if isinstance(process, EmployeeOnboarding)
            else EmployeeChecklist.Lifecycle.OFFBOARDING
        )
        template = EmployeeChecklistTemplate.objects.create(
            company=process.employee.company,
            name=name,
            lifecycle=lifecycle,
        )
        template.departments.add(process.employee.department_record)
        template.checklist_lines.add(*lines)
        process.checklist_template = template
        process.checklist_weight = 100
        process.save(update_fields=["checklist_template", "checklist_weight", "updated_at"])
        return template

    def test_onboarding_offboarding_menu_matches_hmx_order_and_configuration(self):
        group = next(
            item
            for item in APP_MENU_GROUPS["hr"]
            if item["label"] == "Onboarding & Offboarding"
        )

        self.assertEqual(
            [item["label"] for item in group["items"][:4]],
            [
                "Onboarding Dashboard",
                "Offboarding Dashboard",
                "Employee Onboarding",
                "Employee Offboarding",
            ],
        )
        self.assertEqual(group["items"][4]["label"], "Reporting")
        self.assertEqual(
            [item["label"] for item in group["items"][4]["children"]],
            ["Onboarding & Offboarding Analysis"],
        )
        self.assertEqual(
            [item["label"] for item in group["items"][5]["children"]],
            [
                "Employee Checklists",
                "Employee Onboarding Checklists",
                "Employee Offboarding Checklists",
            ],
        )

    def test_lifecycle_record_commands_are_only_in_the_top_action_bar(self):
        self._assign_template(self.onboarding, [self._template(1)])
        draft_response = self.client.get(
            f"/app/employee-onboarding/{self.onboarding.pk}/edit/"
        )
        self.assertEqual(draft_response.status_code, 200)
        draft_html = draft_response.content.decode()
        draft_commandbar = draft_html.split("data-record-commandbar", 1)[1].split(
            "</header>", 1
        )[0]

        self.assertIn('form="entity-main-form"', draft_commandbar)
        self.assertIn("Submit", draft_commandbar)
        self.assertEqual(draft_html.count(">Submit</button>"), 1)

        transition_lifecycle_process(self.onboarding, "submit", self.manager)
        submitted_response = self.client.get(
            f"/app/employee-onboarding/{self.onboarding.pk}/edit/"
        )
        submitted_html = submitted_response.content.decode()
        submitted_commandbar = submitted_html.split("data-record-commandbar", 1)[1].split(
            "</header>", 1
        )[0]

        self.assertIn("Run Onboarding", submitted_commandbar)
        self.assertIn("Cancel", submitted_commandbar)
        self.assertEqual(submitted_html.count(">Run Onboarding</button>"), 1)

    def test_lifecycle_lists_match_hmx_visible_columns(self):
        expected = [
            "code",
            "employee",
            "department",
            "responsible_user",
            "template_checklist",
            "overall_progress",
            "status",
        ]
        for entity in ("employee-onboarding", "employee-offboarding"):
            response = self.client.get(f"/app/{entity}/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                [column["name"] for column in response.context["columns"]],
                expected,
            )

    def test_modular_checklist_views_filter_lifecycle_and_guard_used_master(self):
        onboarding_line = self._template(1)
        offboarding_line = self._template(
            2,
            lifecycle=EmployeeChecklist.Lifecycle.OFFBOARDING,
        )
        onboarding_template = EmployeeChecklistTemplate.objects.create(
            company=self.company, name="Onboarding Template", lifecycle=EmployeeChecklist.Lifecycle.ONBOARDING
        )
        onboarding_template.departments.add(self.department)
        onboarding_template.checklist_lines.add(onboarding_line)
        offboarding_template = EmployeeChecklistTemplate.objects.create(
            company=self.company, name="Offboarding Template", lifecycle=EmployeeChecklist.Lifecycle.OFFBOARDING
        )
        offboarding_template.departments.add(self.department)
        offboarding_template.checklist_lines.add(offboarding_line)

        onboarding_list = self.client.get("/app/onboarding-checklists/")
        self.assertContains(onboarding_list, onboarding_template.name)
        self.assertNotContains(onboarding_list, offboarding_template.name)
        offboarding_list = self.client.get("/app/offboarding-checklists/")
        self.assertContains(offboarding_list, offboarding_template.name)
        self.assertNotContains(offboarding_list, onboarding_template.name)

        self.onboarding.checklist_template = onboarding_template
        self.onboarding.save(update_fields=["checklist_template", "updated_at"])
        with self.assertRaisesMessage(ValidationError, "already used in a transaction"):
            onboarding_line.delete()

    def test_onboarding_parent_embeds_bounded_checklist_lines(self):
        lines = [self._template(number) for number in range(1, 52)]
        self._assign_template(self.onboarding, lines)
        self.client.post(f"/app/employee-onboarding/{self.onboarding.pk}/action/submit/")
        response = self.client.get(
            f"/app/employee-onboarding/{self.onboarding.pk}/edit/?tab=checklist"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ">Onboarding Checklist</a>")
        self.assertContains(response, "Lifecycle task 50")
        self.assertNotContains(response, "Lifecycle task 51")
        self.assertContains(response, "Showing the first 50 lines")

    def _document(self, *, employee=None, document_type=None, verified=True, expiry_date=None,
                  attachment_url="https://example.test/evidence.pdf", document_number="EVID-001"):
        employee = employee or self.employee
        sequence = DocumentType.objects.count() + 1
        kind = document_type or DocumentType.objects.create(
            company=employee.company,
            code=f"EVIDENCE-{sequence}",
            name=f"Evidence {sequence}",
        )
        return EmployeeDocument.objects.create(
            employee=employee, document_type=kind, verified=verified,
            status=EmployeeDocument.Status.ACTIVE, expiry_date=expiry_date,
            attachment_url=attachment_url, document_number=document_number,
        )

    def test_onboarding_snapshots_employee_confirmation_pic_review_and_auto_completion(self):
        first = self._template(
            1, activity_type=EmployeeChecklist.ActivityType.UPLOAD_DOCUMENT
        )
        second = self._template(2)
        self._assign_template(self.onboarding, [first, second])
        transition_lifecycle_process(self.onboarding, "submit", self.manager)
        transition_lifecycle_process(self.onboarding, "run", self.manager)
        tasks = list(self.onboarding.checklist_tasks.order_by("sequence", "pk"))
        self.assertEqual(len(tasks), 2)

        first.name = "Changed after snapshot"
        first.save(update_fields=["name", "updated_at"])
        tasks[0].refresh_from_db()
        self.assertEqual(tasks[0].name, "Lifecycle task 1")
        with self.assertRaisesMessage(ValidationError, "upload the required document"):
            confirm_lifecycle_task(tasks[0], self.employee_user)
        with self.assertRaisesMessage(ValidationError, "previous checklist item"):
            confirm_lifecycle_task(tasks[1], self.employee_user)

        attachment = SimpleUploadedFile(
            "identity.pdf", b"%PDF-1.4\nonboarding proof\n%%EOF", content_type="application/pdf"
        )
        confirm_lifecycle_task(tasks[0], self.employee_user, attachment=attachment)
        tasks[0].refresh_from_db()
        self.assertEqual(tasks[0].status, EmployeeLifecycleTask.Status.WAITING_FOR_CONFIRMATION)
        review_lifecycle_task(tasks[0], self.manager, approve=True, reason="Verified")
        self.onboarding.refresh_from_db()
        self.assertEqual((self.onboarding.progress, self.onboarding.status), (50, LifecycleStatus.CONFIRM))

        confirm_lifecycle_task(tasks[1], self.employee_user)
        review_lifecycle_task(tasks[1], self.manager, approve=True)
        self.onboarding.refresh_from_db()
        self.assertEqual((self.onboarding.progress, self.onboarding.status), (100, LifecycleStatus.COMPLETED))
        self.assertTrue(self.onboarding.activity_logs.filter(description__icontains="Completed").exists())

        download = self.client.get(
            f"/app/employee-lifecycle-tasks/{tasks[0].pk}/attachment/"
        )
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, b"%PDF-1.4\nonboarding proof\n%%EOF")

    def test_offboarding_rejection_requires_feedback_and_manual_complete_is_available(self):
        line = self._template(1, lifecycle=EmployeeChecklist.Lifecycle.OFFBOARDING)
        offboarding = EmployeeOffboarding.objects.create(
            employee=self.employee,
            owner=self.manager,
            last_working_date=self.today,
            checklist_weight=100,
        )
        self._assign_template(offboarding, [line])
        transition_lifecycle_process(offboarding, "submit", self.manager)
        with self.assertRaises(ValidationError):
            transition_lifecycle_process(offboarding, "complete", self.manager)
        transition_lifecycle_process(offboarding, "run", self.manager)
        task = offboarding.checklist_tasks.get()
        confirm_lifecycle_task(task, self.employee_user)
        with self.assertRaisesMessage(ValidationError, "required when rejecting"):
            review_lifecycle_task(task, self.manager, approve=False)
        review_lifecycle_task(task, self.manager, approve=False, reason="Needs correction")
        task.refresh_from_db()
        self.assertEqual(task.status, EmployeeLifecycleTask.Status.NOT_COMPLETED)
        self.assertEqual(task.feedback, "Needs correction")
        transition_lifecycle_process(offboarding, "complete", self.manager)
        offboarding.refresh_from_db()
        self.assertEqual(offboarding.status, LifecycleStatus.COMPLETED)
        with self.assertRaises(ValidationError):
            transition_lifecycle_process(offboarding, "cancel", self.manager)

    def test_start_requires_template_and_workflow_cannot_skip_or_retry_steps(self):
        with self.assertRaises(ValidationError):
            transition_lifecycle_process(self.onboarding, "submit", self.manager)
        self._assign_template(self.onboarding, [self._template(1), self._template(2)])
        transition_lifecycle_process(self.onboarding, "submit", self.manager)
        transition_lifecycle_process(self.onboarding, "run", self.manager)
        first = self.onboarding.checklist_tasks.order_by("pk").first()
        confirm_lifecycle_task(first, self.employee_user)
        review_lifecycle_task(first, self.manager, approve=True)
        with self.assertRaises(ValidationError):
            transition_lifecycle_process(self.onboarding, "submit", self.manager)
        self.onboarding.refresh_from_db()
        self.assertEqual(self.onboarding.progress, 50)
        self.assertEqual(self.onboarding.checklist_tasks.count(), 2)

    def test_role_and_company_scope_reject_foreign_process_and_task(self):
        local_line = self._template(1)
        self._assign_template(self.onboarding, [local_line])
        foreign_line = self._template(1, company=self.other_company)
        foreign_process = EmployeeOnboarding.objects.create(
            employee=self.foreign_employee,
            owner=self.manager,
            end_date=self.today + timedelta(days=10),
            checklist_weight=100,
        )
        self._assign_template(foreign_process, [foreign_line], name="Foreign Template")
        ordinary = get_user_model().objects.create_user(username="lc-ordinary", password="test-password-123")
        with self.assertRaises(ValidationError):
            transition_lifecycle_process(self.onboarding, "submit", ordinary)
        scoped_manager = get_user_model().objects.create_user(username="lc-scoped", password="test-password-123")
        scoped_manager.groups.add(Group.objects.get_or_create(name=HR_MANAGER)[0])
        branch = self.company.branches.get(is_main=True)
        profile = UserOrganizationAccess.objects.create(
            user=scoped_manager, default_company=self.company, default_branch=branch
        )
        profile.companies.add(self.company)
        profile.branches.add(branch)
        with self.assertRaises(ValidationError):
            transition_lifecycle_process(foreign_process, "submit", scoped_manager)
        transition_lifecycle_process(foreign_process, "submit", self.manager)
        with self.assertRaises(ValidationError):
            review_lifecycle_task(
                foreign_process.checklist_tasks.get(), scoped_manager, approve=True
            )

    def test_workspace_cannot_forge_or_edit_generated_tasks(self):
        self._assign_template(self.onboarding, [self._template(1)])
        self.client.post(f"/app/employee-onboarding/{self.onboarding.pk}/action/submit/")
        task = self.onboarding.checklist_tasks.get()
        self.assertEqual(self.client.post("/app/employee-lifecycle-tasks/new/", {
            "onboarding": self.onboarding.pk, "name": "Forged", "status": "completed",
        }).status_code, 302)
        self.assertEqual(self.onboarding.checklist_tasks.count(), 1)
        self.assertEqual(self.client.post(f"/app/employee-lifecycle-tasks/{task.pk}/edit/", {
            "status": "completed",
        }).status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, EmployeeLifecycleTask.Status.NOT_COMPLETED)
        self.assertEqual(self.client.get(
            f"/app/employee-lifecycle-tasks/?onboarding={self.onboarding.pk}"
        ).status_code, 200)

    def test_employee_cannot_reverify_or_change_verified_document(self):
        document = self._document()
        worker = get_user_model().objects.create_user(
            username="lc-worker", password="test-password-123", is_staff=True
        )
        worker.groups.add(Group.objects.get_or_create(name=HR_USER)[0])
        worker.user_permissions.add(Permission.objects.get(
            content_type__app_label="gsshop_hr", codename="change_employeedocument"
        ))
        self.employee.user = worker
        self.employee.save(update_fields=["user", "updated_at"])
        branch = self.company.branches.get(is_main=True)
        profile = UserOrganizationAccess.objects.create(
            user=worker, default_company=self.company, default_branch=branch
        )
        profile.companies.add(self.company)
        profile.branches.add(branch)
        self.client.force_login(worker)
        response = self.client.post(f"/app/employee-documents/{document.pk}/edit/", {
            "employee": self.employee.pk,
            "document_type": document.document_type_id,
            "attachment_url": "https://example.test/forged.pdf",
            "verified": "",
            "status": EmployeeDocument.Status.EXPIRED,
        })
        self.assertEqual(response.status_code, 302)
        document.refresh_from_db()
        self.assertEqual(document.attachment_url, "https://example.test/evidence.pdf")
        another_type = DocumentType.objects.create(
            company=self.company, code="ANOTHER", name="Another Evidence"
        )
        another = EmployeeDocument.objects.create(
            employee=self.employee, document_type=another_type,
            attachment_url="https://example.test/draft.pdf",
        )
        self.assertEqual(self.client.post(
            f"/app/employee-documents/{another.pk}/action/verify/"
        ).status_code, 404)
        another.refresh_from_db()
        self.assertEqual((another.status, another.verified), (EmployeeDocument.Status.ACTIVE, True))
        self.assertFalse(another.history.exists())
        self.assertTrue(document.verified)
        self.assertEqual(document.status, EmployeeDocument.Status.ACTIVE)
        self.assertEqual(self.client.post(
            f"/admin/gsshop_hr/employeedocument/{document.pk}/change/",
            {"attachment_url": "https://example.test/admin-forged.pdf", "verified": "on"},
        ).status_code, 403)
        document.refresh_from_db()
        self.assertEqual(document.attachment_url, "https://example.test/evidence.pdf")

    def test_start_query_count_is_fixed_for_two_and_twelve_templates(self):
        small_lines = [self._template(number) for number in range(2)]
        with CaptureQueriesContext(connection) as small:
            self._assign_template(self.onboarding, small_lines, name="Small Template")
        second = EmployeeOnboarding.objects.create(
            employee=self.employee,
            owner=self.manager,
            end_date=self.today + timedelta(days=30),
            checklist_weight=100,
        )
        large_lines = [self._template(number) for number in range(2, 14)]
        with CaptureQueriesContext(connection) as large:
            self._assign_template(second, large_lines, name="Large Template")
        self.assertEqual(len(small), len(large))
        self.assertEqual(second.checklist_tasks.count(), 12)

    def test_scoring_deadline_and_overdue_contract_matches_hmx(self):
        self._assign_template(self.onboarding, [self._template(1)])
        self.onboarding.checklist_weight = 80
        self.onboarding.training_weight = 0
        self.onboarding.save(update_fields=["checklist_weight", "training_weight", "updated_at"])
        with self.assertRaisesMessage(ValidationError, "must be 100"):
            transition_lifecycle_process(self.onboarding, "submit", self.manager)
        self.onboarding.training_weight = 20
        self.onboarding.save(update_fields=["training_weight", "updated_at"])
        transition_lifecycle_process(self.onboarding, "submit", self.manager)
        transition_lifecycle_process(self.onboarding, "run", self.manager)
        task = self.onboarding.checklist_tasks.get()
        update_lifecycle_task_deadline(
            task, self.manager, deadline=(self.today + timedelta(days=1)).isoformat()
        )
        task.refresh_from_db()
        self.assertEqual(task.deadline, self.today + timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, "between the process start and end"):
            update_lifecycle_task_deadline(
                task, self.manager, deadline=(self.today + timedelta(days=31)).isoformat()
            )

        EmployeeOnboarding.objects.filter(pk=self.onboarding.pk).update(
            end_date=self.today - timedelta(days=1)
        )
        self.assertEqual(mark_overdue_lifecycle_processes(today=self.today), 1)
        self.onboarding.refresh_from_db()
        self.assertEqual(self.onboarding.status, LifecycleStatus.OVERDUE)

    def test_employee_and_pic_task_commands_stay_in_top_action_bar(self):
        self._assign_template(self.onboarding, [self._template(1)])
        transition_lifecycle_process(self.onboarding, "submit", self.manager)
        transition_lifecycle_process(self.onboarding, "run", self.manager)
        task = self.onboarding.checklist_tasks.get()
        self.employee_user.groups.add(Group.objects.get_or_create(name=HR_USER)[0])
        self.employee_user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="gsshop_hr", codename="view_employeelifecycletask"
            ),
            Permission.objects.get(
                content_type__app_label="gsshop_hr", codename="change_employeelifecycletask"
            ),
        )
        self.client.force_login(self.employee_user)
        employee_response = self.client.get(
            f"/app/employee-lifecycle-tasks/{task.pk}/edit/"
        )
        self.assertEqual(employee_response.status_code, 200)
        employee_html = employee_response.content.decode()
        commandbar = employee_html.split("data-record-commandbar", 1)[1].split("</header>", 1)[0]
        self.assertIn("Confirm Task", commandbar)
        self.assertEqual(employee_html.count(">Confirm Task</button>"), 1)
        self.assertNotIn("Save Lifecycle Checklist Task", employee_html)

        confirm_lifecycle_task(task, self.employee_user)
        self.client.force_login(self.manager)
        pic_response = self.client.get(f"/app/employee-lifecycle-tasks/{task.pk}/edit/")
        pic_html = pic_response.content.decode()
        pic_commandbar = pic_html.split("data-record-commandbar", 1)[1].split("</header>", 1)[0]
        self.assertIn("Approve", pic_commandbar)
        self.assertIn("Reject", pic_commandbar)
        self.assertEqual(pic_html.count(">Approve</button>"), 1)

    def test_dashboard_shows_only_pic_confirmation_queue(self):
        self._assign_template(self.onboarding, [self._template(1)])
        transition_lifecycle_process(self.onboarding, "submit", self.manager)
        transition_lifecycle_process(self.onboarding, "run", self.manager)
        task = self.onboarding.checklist_tasks.get()
        confirm_lifecycle_task(task, self.employee_user)

        analytics = build_hr_analytics("onboarding-dashboard", self.manager, {})
        self.assertEqual(analytics["template_name"], "hr/lifecycle_dashboard.html")
        self.assertEqual(analytics["action_required"], 1)
        self.assertEqual([row.pk for row in analytics["page"].object_list], [task.pk])
        self.assertEqual(analytics["metrics"][1]["value"], 1)

    def test_supervisor_has_scoped_readonly_process_access(self):
        supervisor_user = get_user_model().objects.create_user(
            username="lifecycle-supervisor", password="test-password-123"
        )
        supervisor_user.groups.add(Group.objects.get_or_create(name=HR_SUPERVISOR)[0])
        supervisor_user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="gsshop_hr", codename="view_employeeonboarding"
            )
        )
        supervisor = Employee.objects.create(
            company=self.company,
            employee_id="LC-SUP",
            name="Lifecycle Supervisor",
            join_date=self.today,
            department_record=self.department,
            user=supervisor_user,
        )
        self.employee.supervisor = supervisor
        self.employee.save(update_fields=["supervisor", "updated_at"])
        self._assign_template(self.onboarding, [self._template(1)])

        self.client.force_login(supervisor_user)
        list_response = self.client.get("/app/employee-onboarding/")
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(
            list_response,
            f'/app/employee-onboarding/{self.onboarding.pk}/edit/',
        )
        detail = self.client.get(f"/app/employee-onboarding/{self.onboarding.pk}/edit/")
        self.assertEqual(detail.status_code, 200)
        html = detail.content.decode()
        self.assertIn("Locked · Draft", html)
        self.assertNotIn("Save Onboarding Process", html)
        self.assertNotIn(">Submit</button>", html)

    def test_broken_email_delivery_does_not_block_lifecycle(self):
        self._assign_template(self.onboarding, [self._template(1)])
        transition_lifecycle_process(self.onboarding, "submit", self.manager)
        with patch(
            "modules.hr.lifecycle_checklists.send_mail", side_effect=RuntimeError("SMTP unavailable")
        ):
            transition_lifecycle_process(self.onboarding, "run", self.manager)
        self.onboarding.refresh_from_db()
        self.assertEqual(self.onboarding.status, LifecycleStatus.CONFIRM)

    def test_document_is_active_on_create_and_expiry_is_audited(self):
        kind = DocumentType.objects.create(company=self.company, code="ID", name="Identity")
        document = EmployeeDocument.objects.create(
            employee=self.employee, document_type=kind,
            expiry_date=self.today + timedelta(days=1),
        )
        self.assertEqual((document.status, document.verified), (EmployeeDocument.Status.ACTIVE, True))
        self.assertFalse(EmployeeDocumentHistory.objects.exists())
        response = self.client.post(f"/app/employee-documents/{document.pk}/action/verify/")
        self.assertEqual(response.status_code, 404)
        EmployeeDocument.objects.filter(pk=document.pk).update(expiry_date=self.today - timedelta(days=1))
        self.assertEqual(expire_employee_documents(today=self.today), 1)
        document.refresh_from_db()
        self.assertEqual(document.status, EmployeeDocument.Status.EXPIRED)
        self.assertEqual(document.history.get().action, "auto_expire")

    def test_uploaded_employee_document_is_downloadable(self):
        kind = DocumentType.objects.create(company=self.company, code="ID", name="Identity")
        content = b"%PDF-1.4\nlocal evidence\n%%EOF"
        response = self.client.post("/app/employee-documents/new/", {
            "employee": self.employee.pk,
            "document_type": kind.pk,
            "document_number": "ID-1",
            "attachment": SimpleUploadedFile("identity.pdf", content, content_type="application/pdf"),
        })
        self.assertEqual(response.status_code, 302)
        document = EmployeeDocument.objects.get(document_number="ID-1")
        self.assertEqual(document.attachment_name, "identity.pdf")
        download = self.client.get(f"/app/employee-documents/{document.pk}/attachment/")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, content)
        self.assertIn("attachment", download["Content-Disposition"])

    def test_document_download_is_scoped_to_employee_company(self):
        local = self._document()
        foreign = self._document(employee=self.foreign_employee)
        EmployeeDocument.objects.filter(pk__in=[local.pk, foreign.pk]).update(
            attachment_name="identity.pdf", attachment_content_type="application/pdf",
            attachment_content=b"%PDF-1.4\nprivate",
        )
        scoped_manager = get_user_model().objects.create_user(
            username="lc-download-scoped", password="test-password-123"
        )
        scoped_manager.groups.add(Group.objects.get_or_create(name=HR_MANAGER)[0])
        scoped_manager.user_permissions.add(Permission.objects.get(
            content_type__app_label="gsshop_hr", codename="view_employeedocument"
        ))
        branch = self.company.branches.get(is_main=True)
        profile = UserOrganizationAccess.objects.create(
            user=scoped_manager, default_company=self.company, default_branch=branch
        )
        profile.companies.add(self.company)
        profile.branches.add(branch)
        self.client.force_login(scoped_manager)
        self.assertEqual(self.client.get(f"/app/employee-documents/{local.pk}/attachment/").status_code, 200)
        self.assertEqual(self.client.get(f"/app/employee-documents/{foreign.pk}/attachment/").status_code, 404)

    def test_document_upload_rejects_mismatched_content(self):
        kind = DocumentType.objects.create(company=self.company, code="ID", name="Identity")
        form = EmployeeDocumentForm({
            "employee": self.employee.pk,
            "document_type": kind.pk,
            "document_number": "ID-2",
        }, {"attachment": SimpleUploadedFile("identity.pdf", b"not a PDF")})
        self.assertFalse(form.is_valid())
        self.assertIn("attachment", form.errors)

    def test_document_dates_follow_hmx_ordering(self):
        kind = DocumentType.objects.create(company=self.company, code="DATE", name="Date limited")
        document = EmployeeDocument(
            employee=self.employee, document_type=kind,
            attachment_url="https://example.test/evidence.pdf",
            issued_date=self.today, expiry_date=self.today,
        )
        with self.assertRaises(ValidationError):
            document.full_clean()
        document.issued_date = self.today + timedelta(days=1)
        document.expiry_date = self.today + timedelta(days=2)
        with self.assertRaises(ValidationError):
            document.full_clean()
        document.issued_date = self.today - timedelta(days=1)
        document.full_clean()

    def test_attached_duplicate_auto_replaces_latest_document(self):
        kind = DocumentType.objects.create(company=self.company, code="SINGLE", name="Single Version")
        old = self._document(document_type=kind)
        replacement = self._document(
            document_type=kind,
            document_number="EVID-002",
            attachment_url="https://example.test/replacement.pdf",
        )
        old.refresh_from_db()
        replacement.refresh_from_db()
        self.assertEqual((old.status, old.replaced_by_id), (EmployeeDocument.Status.REPLACED, replacement.pk))
        self.assertEqual((replacement.status, replacement.verified), (EmployeeDocument.Status.ACTIVE, True))
        self.assertEqual((replacement.version, replacement.parent_document_id), (old.version + 1, old.pk))
        self.assertEqual(old.history.get().action, "replace")
        self.assertFalse(replacement.history.exists())

    def test_multiple_version_type_keeps_independent_active_documents(self):
        kind = DocumentType.objects.create(
            company=self.company, code="MULTI", name="Multiple Version", allow_multiple_versions=True
        )
        old = self._document(document_type=kind)
        another = self._document(document_type=kind, document_number="EVID-002")
        old.refresh_from_db()
        another.refresh_from_db()
        self.assertEqual((old.status, another.status), (EmployeeDocument.Status.ACTIVE, EmployeeDocument.Status.ACTIVE))
        self.assertTrue(old.is_latest_version)
        self.assertTrue(another.is_latest_version)

    def test_archived_document_restores_to_active(self):
        kind = DocumentType.objects.create(company=self.company, code="RESTORE", name="Restore")
        old = self._document(document_type=kind)
        transition_employee_document(old, "archive", self.manager)
        old.refresh_from_db()
        self.assertEqual(old.status, EmployeeDocument.Status.ARCHIVED)
        transition_employee_document(old, "unarchive", self.manager)
        old.refresh_from_db()
        self.assertEqual(old.status, EmployeeDocument.Status.ACTIVE)
        self.assertEqual(list(old.history.order_by("pk").values_list("action", flat=True)), ["archive", "unarchive"])

    def test_restoring_archived_due_document_returns_active_with_expired_validity(self):
        expired = self._document(expiry_date=self.today)
        transition_employee_document(expired, "archive", self.manager)
        transition_employee_document(expired, "unarchive", self.manager)
        expired.refresh_from_db()
        self.assertEqual(expired.status, EmployeeDocument.Status.ACTIVE)
        self.assertEqual(expired.document_status, EmployeeDocument.DocumentStatus.EXPIRING)

    def test_document_status_cannot_be_forged_through_edit_form(self):
        kind = DocumentType.objects.create(company=self.company, code="ID", name="Identity")
        document = EmployeeDocument.objects.create(employee=self.employee, document_type=kind)
        response = self.client.post(f"/app/employee-documents/{document.pk}/edit/", {
            "employee": self.employee.pk,
            "document_type": kind.pk,
            "document_number": "ID-001",
            "attachment_url": "https://example.test/id.pdf",
            "verified": "on",
            "status": EmployeeDocument.Status.ACTIVE,
        })
        self.assertEqual(response.status_code, 302)
        document.refresh_from_db()
        self.assertEqual((document.status, document.verified), (EmployeeDocument.Status.ACTIVE, True))
        self.assertFalse(document.history.exists())

    def test_document_validation_rejects_wrong_company_and_inactive_type_action(self):
        foreign_type = DocumentType.objects.create(
            company=self.other_company, code="ID", name="Foreign Identity"
        )
        document = EmployeeDocument.objects.create(
            employee=self.employee, document_type=foreign_type,
            attachment_url="https://example.test/foreign.pdf",
        )
        with self.assertRaises(ValidationError):
            document.full_clean()
        inactive_type = DocumentType.objects.create(
            company=self.company, code="OLD", name="Inactive Identity", active=False
        )
        inactive_document = EmployeeDocument.objects.create(
            employee=self.employee, document_type=inactive_type,
            attachment_url="https://example.test/old.pdf",
        )
        with self.assertRaises(ValidationError):
            transition_employee_document(inactive_document, "archive", self.manager)
        self.assertFalse(EmployeeDocumentHistory.objects.exists())

    def test_due_documents_expire_in_bounded_batches_once(self):
        due_first = self._document(expiry_date=self.today - timedelta(days=1))
        due_today = self._document(expiry_date=self.today)
        due_other_company = self._document(
            employee=self.foreign_employee, expiry_date=self.today
        )
        future = self._document(expiry_date=self.today + timedelta(days=1))
        replaced = self._document(expiry_date=self.today - timedelta(days=1))
        replaced.status = EmployeeDocument.Status.REPLACED
        replaced.save(update_fields=["status", "updated_at"])
        first_count = expire_employee_documents(today=self.today, batch_size=2, max_batches=1)
        self.assertEqual(first_count, 2)
        self.assertEqual(expire_employee_documents(today=self.today, batch_size=2, max_batches=1), 1)
        self.assertEqual(expire_employee_documents(today=self.today, batch_size=2, max_batches=1), 0)
        for document in (due_first, due_today, due_other_company):
            document.refresh_from_db()
            self.assertEqual(document.status, EmployeeDocument.Status.EXPIRED)
            history = document.history.get()
            self.assertEqual((history.action, history.previous_status, history.new_status),
                             ("auto_expire", "active", "expired"))
            self.assertIsNone(history.actor_id)
        future.refresh_from_db()
        replaced.refresh_from_db()
        self.assertEqual(future.status, EmployeeDocument.Status.ACTIVE)
        self.assertEqual(replaced.status, EmployeeDocument.Status.REPLACED)
        self.assertEqual(EmployeeDocumentHistory.objects.count(), 3)

    def test_document_expiry_query_count_is_fixed_for_two_and_twelve(self):
        for _number in range(2):
            self._document(expiry_date=self.today)
        with CaptureQueriesContext(connection) as small:
            self.assertEqual(expire_employee_documents(today=self.today, batch_size=100, max_batches=1), 2)
        for _number in range(12):
            self._document(expiry_date=self.today)
        with CaptureQueriesContext(connection) as large:
            self.assertEqual(expire_employee_documents(today=self.today, batch_size=100, max_batches=1), 12)
        self.assertEqual(len(small), len(large))
