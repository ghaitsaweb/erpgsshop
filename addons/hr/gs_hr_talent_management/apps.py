from django.apps import AppConfig


class GSHRTalentManagementConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "addons.hr.gs_hr_talent_management"
    label = "gs_hr_talent_management"
    verbose_name = "GS HR Talent Management"

    def ready(self):
        from core.import_wizard import ImportWizardSpec, register_import_wizard
        from modules.hr.dashboard import register_hr_analytics_action, register_hr_analytics_builder
        from modules.hr.access import register_hr_access_extension

        from .dashboard import (
            build_talent_growth_dashboard,
            build_talent_job_position_workspace_dashboard,
            build_talent_manager_workspace_dashboard,
            build_talent_performance_dashboard,
        )
        from .workspace import register_talent_workspace
        from .job_position_workspace import save_job_position_workspace
        from .review_workspace import save_talent_performance_evaluation_workspace
        from .imports import (
            IMPORT_CONFIG,
            KPI_LIBRARY_IMPORT_CONFIG,
            KPI_TEMPLATE_IMPORT_CONFIG,
            QUESTIONNAIRE_IMPORT_CONFIG,
            QUESTIONNAIRE_TEMPLATE_IMPORT_CONFIG,
            COMPETENCY_TEMPLATE_IMPORT_CONFIG,
            PERFORMANCE_CYCLE_IMPORT_CONFIG,
            PERFORMANCE_GOAL_IMPORT_CONFIG,
            PERFORMANCE_REVIEW_IMPORT_CONFIG,
            FEEDBACK_REQUEST_IMPORT_CONFIG,
            apply_talent_import,
            apply_kpi_library_import,
            apply_questionnaire_import,
            apply_questionnaire_template_import,
            apply_competency_template_import,
            apply_performance_cycle_import,
            apply_performance_goal_import,
            apply_performance_review_import,
            apply_feedback_request_import,
            talent_import_preview_rows,
            talent_import_template_rows,
            validate_talent_import,
            kpi_library_import_preview_rows,
            kpi_library_import_response,
            validate_kpi_library_import,
            questionnaire_import_preview_rows,
            questionnaire_template_import_preview_rows,
            competency_template_import_preview_rows,
            questionnaire_template_import_response,
            competency_template_import_response,
            questionnaire_template_response,
            performance_cycle_import_preview_rows,
            performance_cycle_template_response,
            performance_goal_import_preview_rows,
            performance_goal_template_response,
            performance_review_import_preview_rows,
            performance_review_template_response,
            feedback_request_import_preview_rows,
            feedback_request_template_response,
            validate_questionnaire_import,
            validate_questionnaire_template_import,
            validate_competency_template_import,
            validate_performance_cycle_import,
            validate_performance_goal_import,
            validate_performance_review_import,
            validate_feedback_request_import,
        )
        from .views import _active_company, _is_import_operator
        from .kpi_template_import import (
            apply_kpi_template_import,
            kpi_template_import_preview_rows,
            kpi_template_import_response,
            validate_kpi_template_import,
        )
        from .job_position_template_assignment_import import (
            JOB_POSITION_ASSIGNMENT_IMPORT_CONFIG,
            apply_job_position_template_assignment_import,
            job_position_template_assignment_import_preview_rows,
            job_position_template_assignment_import_response,
            validate_job_position_template_assignment_import,
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-kpi-library",
                label=KPI_LIBRARY_IMPORT_CONFIG["label"],
                headers=tuple(KPI_LIBRARY_IMPORT_CONFIG["headers"]),
                sheet_name=KPI_LIBRARY_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=kpi_library_import_response,
                validator=validate_kpi_library_import,
                preview_rows=kpi_library_import_preview_rows,
                apply_import=apply_kpi_library_import,
                wizard_kicker="Talent Management · KPI Library Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-job-position-template-assignments",
                label=JOB_POSITION_ASSIGNMENT_IMPORT_CONFIG["label"],
                headers=tuple(JOB_POSITION_ASSIGNMENT_IMPORT_CONFIG["headers"]),
                sheet_name=JOB_POSITION_ASSIGNMENT_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=job_position_template_assignment_import_response,
                validator=validate_job_position_template_assignment_import,
                preview_rows=job_position_template_assignment_import_preview_rows,
                apply_import=apply_job_position_template_assignment_import,
                wizard_kicker="Talent Management · Job Position Template Assignment Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-kpi-template",
                label=KPI_TEMPLATE_IMPORT_CONFIG["label"],
                headers=tuple(KPI_TEMPLATE_IMPORT_CONFIG["headers"]),
                sheet_name=KPI_TEMPLATE_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=kpi_template_import_response,
                validator=validate_kpi_template_import,
                preview_rows=kpi_template_import_preview_rows,
                apply_import=apply_kpi_template_import,
                wizard_kicker="Talent Management · KPI Template Import",
            )
        )

        for kind in ("kpi", "competency"):
            register_import_wizard(
                ImportWizardSpec(
                    key=f"talent-{kind}",
                    label=IMPORT_CONFIG[kind]["label"],
                    headers=tuple(IMPORT_CONFIG[kind]["headers"]),
                    sheet_name="Talent Import",
                    access_check=_is_import_operator,
                    company_resolver=_active_company,
                    template_rows=lambda company, include_example=False, kind=kind: talent_import_template_rows(
                        company, kind, include_example=include_example
                    ),
                    validator=lambda company, content, kind=kind: validate_talent_import(company, kind, content),
                    preview_rows=lambda payload, kind=kind: talent_import_preview_rows(kind, payload),
                    apply_import=apply_talent_import,
                    wizard_kicker="Talent Management · Master Data Import",
                )
            )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-competency-template",
                label=COMPETENCY_TEMPLATE_IMPORT_CONFIG["label"],
                headers=tuple(COMPETENCY_TEMPLATE_IMPORT_CONFIG["headers"]),
                sheet_name=COMPETENCY_TEMPLATE_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=competency_template_import_response,
                validator=validate_competency_template_import,
                preview_rows=competency_template_import_preview_rows,
                apply_import=apply_competency_template_import,
                wizard_kicker="Talent Management · Competency Template Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-questionnaire",
                label=QUESTIONNAIRE_IMPORT_CONFIG["label"],
                headers=tuple(QUESTIONNAIRE_IMPORT_CONFIG["headers"]),
                sheet_name=QUESTIONNAIRE_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=questionnaire_template_response,
                validator=validate_questionnaire_import,
                preview_rows=questionnaire_import_preview_rows,
                apply_import=apply_questionnaire_import,
                wizard_kicker="Talent Management · Questionnaire Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-performance-review",
                label=PERFORMANCE_REVIEW_IMPORT_CONFIG["label"],
                headers=tuple(PERFORMANCE_REVIEW_IMPORT_CONFIG["headers"]),
                sheet_name=PERFORMANCE_REVIEW_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=performance_review_template_response,
                validator=validate_performance_review_import,
                preview_rows=performance_review_import_preview_rows,
                apply_import=apply_performance_review_import,
                wizard_kicker="Talent Management · Performance Review Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-feedback-request",
                label=FEEDBACK_REQUEST_IMPORT_CONFIG["label"],
                headers=tuple(FEEDBACK_REQUEST_IMPORT_CONFIG["headers"]),
                sheet_name=FEEDBACK_REQUEST_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=feedback_request_template_response,
                validator=validate_feedback_request_import,
                preview_rows=feedback_request_import_preview_rows,
                apply_import=apply_feedback_request_import,
                wizard_kicker="Talent Management · 360 Feedback Request Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-performance-goal",
                label=PERFORMANCE_GOAL_IMPORT_CONFIG["label"],
                headers=tuple(PERFORMANCE_GOAL_IMPORT_CONFIG["headers"]),
                sheet_name=PERFORMANCE_GOAL_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=performance_goal_template_response,
                validator=validate_performance_goal_import,
                preview_rows=performance_goal_import_preview_rows,
                apply_import=apply_performance_goal_import,
                wizard_kicker="Talent Management · Performance Goal Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-performance-cycle",
                label=PERFORMANCE_CYCLE_IMPORT_CONFIG["label"],
                headers=tuple(PERFORMANCE_CYCLE_IMPORT_CONFIG["headers"]),
                sheet_name=PERFORMANCE_CYCLE_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=performance_cycle_template_response,
                validator=validate_performance_cycle_import,
                preview_rows=performance_cycle_import_preview_rows,
                apply_import=apply_performance_cycle_import,
                wizard_kicker="Talent Management · Performance Cycle Import",
            )
        )

        register_import_wizard(
            ImportWizardSpec(
                key="talent-questionnaire-template",
                label=QUESTIONNAIRE_TEMPLATE_IMPORT_CONFIG["label"],
                headers=tuple(QUESTIONNAIRE_TEMPLATE_IMPORT_CONFIG["headers"]),
                sheet_name=QUESTIONNAIRE_TEMPLATE_IMPORT_CONFIG["sheet_name"],
                access_check=_is_import_operator,
                company_resolver=_active_company,
                template_rows=lambda _company, include_example=False: [],
                template_response=questionnaire_template_import_response,
                validator=validate_questionnaire_template_import,
                preview_rows=questionnaire_template_import_preview_rows,
                apply_import=apply_questionnaire_template_import,
                wizard_kicker="Talent Management · Questionnaire Template Import",
            )
        )

        register_hr_access_extension(
            "gs_hr_talent_management",
            scoped_entities={
                "performance-cycles",
                "performance-cycle-participants",
                "performance-cycle-phases",
                "performance-cycle-phase-reviewers",
                "performance-kpis",
                "performance-kpi-scoring-classes",
                "performance-kpi-templates",
                "performance-kpi-template-lines",
                "performance-kpi-job-template-assignments",
                "performance-competency-job-template-assignments",
                "competency-categories",
                "competencies",
                "competency-levels",
                "competency-templates",
                "competency-template-lines",
                "feedback-questions",
                "feedback-templates",
                "feedback-template-sections",
                "feedback-template-reviewer-rules",
                "feedback-template-lines",
                "performance-feedback-answers",
                "performance-rating-scales",
                "performance-rating-bands",
                "performance-goals",
                "performance-goal-check-ins",
                "performance-reviews",
                "performance-review-phases",
                "performance-review-snapshots",
                "performance-review-competencies",
                "performance-review-kpis",
                "performance-feedback-requests",
                "individual-development-plans",
                "individual-development-plan-actions",
                "talent-career-transitions",
                "talent-pools",
                "talent-pool-members",
                "succession-plans",
                "succession-candidates",
                "performance-feedback-answers",
                "calibration-frameworks",
                "calibration-range-classes",
                "calibration-box-classes",
                "calibration-adjustments",
                "calibration-approvals",
                "calibration-results",
            },
            self_service_entities={
                "performance-cycle-participants",
                "performance-goals",
                "performance-goal-check-ins",
                "performance-reviews",
                "performance-review-competencies",
                "performance-review-kpis",
                "performance-feedback-requests",
            },
            self_mutable_entities={"performance-goals", "performance-goal-check-ins", "performance-reviews", "performance-review-competencies", "performance-review-kpis", "performance-feedback-requests"},
            model_scope_lookups={
                "performancecycleparticipant": ("employee_id", "employee"),
                "talentkpiscoringclass": ("kpi__company_id", "company"),
                "talentkpitemplate": ("company_id", "company"),
                "talentkpitemplateline": ("template__company_id", "company"),
                "talentkpijobtemplateassignment": ("company_id", "company"),
                "talentcompetencyjobtemplateassignment": ("company_id", "company"),
                "performancegoal": ("employee_id", "employee"),
                "performancegoalcheckin": ("goal__employee_id", "employee"),
                "performancereview": ("employee_id", "employee"),
                "performancecyclephase": ("cycle__company_id", "company"),
                "performancecyclephasereviewer": ("phase__cycle__company_id", "company"),
                "performancereviewphase": ("review__employee_id", "employee"),
                "individualdevelopmentplan": ("employee_id", "employee"),
                "individualdevelopmentplanaction": ("plan__employee_id", "employee"),
                "talentcareertransition": ("employee_id", "employee"),
                "talentpool": ("company_id", "company"),
                "talentpoolmember": ("employee_id", "employee"),
                "successionplan": ("company_id", "company"),
                "successioncandidate": ("employee_id", "employee"),
                "performancereviewsnapshot": ("review__employee_id", "employee"),
                "performancereviewkpi": ("review__employee_id", "employee"),
                "competencycategory": ("company_id", "company"),
                "competency": ("company_id", "company"),
                "competencylevel": ("competency__company_id", "company"),
                "competencytemplate": ("company_id", "company"),
                "competencytemplateline": ("template__company_id", "company"),
                "feedbackquestion": ("company_id", "company"),
                "feedbacktemplate": ("company_id", "company"),
                "feedbacktemplatesection": ("template__company_id", "company"),
                "feedbacktemplatereviewerrule": ("template__company_id", "company"),
                "feedbacktemplateline": ("template__company_id", "company"),
                "performancefeedbackanswer": ("request__reviewer_id", "employee"),
                "performanceratingscale": ("company_id", "company"),
                "performanceratingband": ("scale__company_id", "company"),
                "performancereviewcompetency": ("review__employee_id", "employee"),
                "performancefeedbackrequest": ("reviewer_id", "employee"),
                "calibrationframework": ("company_id", "company"),
                "calibrationrangeclass": ("framework__company_id", "company"),
                "calibrationboxclass": ("framework__company_id", "company"),
                "calibrationadjustment": ("result__review__employee_id", "employee"),
                "calibrationapproval": ("result__review__employee_id", "employee"),
                "calibrationresult": ("review__employee_id", "employee"),
            },
        )
        register_hr_analytics_builder(
            "talent-performance-dashboard",
            build_talent_performance_dashboard,
        )
        register_hr_analytics_builder(
            "talent-growth-dashboard",
            build_talent_growth_dashboard,
        )
        register_hr_analytics_builder(
            "talent-manager-workspace",
            build_talent_manager_workspace_dashboard,
        )
        register_hr_analytics_builder(
            "talent-job-position-workspace",
            build_talent_job_position_workspace_dashboard,
        )
        register_hr_analytics_action(
            "talent-job-position-workspace",
            save_job_position_workspace,
        )
        from .review_workspace import build_talent_performance_evaluation_workspace
        register_hr_analytics_builder(
            "talent-performance-evaluation",
            build_talent_performance_evaluation_workspace,
        )
        register_hr_analytics_action(
            "talent-performance-evaluation",
            save_talent_performance_evaluation_workspace,
        )
        register_talent_workspace()
