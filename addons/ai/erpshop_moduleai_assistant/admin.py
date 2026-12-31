from django.contrib import admin

from .models import (
    AIDigestCategory,
    AIDigestRecord,
    AIDigestRun,
    AIDigestRule,
    AIDigestRuleSource,
    AIDigestRuleSourceAction,
    AIHashyInteractionSignalOutbox,
    AIBaileysConversation,
    AIBaileysMessage,
    AIBaileysPartner,
    AIBaileysSalesDigest,
    AIBaileysSalesPerson,
    AIBaileysTranscriptOutbox,
    AIBaileysWhatsAppQRWizard,
    AIKnowledgeChunk,
    AIKnowledgeBusinessFlow,
    AIKnowledgeBusinessFlowGenerationJob,
    AIKnowledgeCategory,
    AIKnowledgeCompanyProfile,
    AIKnowledgeDocument,
    AIWorkEpisode,
    AIWorkEpisodeEvent,
    AIWorkEpisodeInteractionSignal,
    AIWorkProfileRefreshRun,
    AIWorkProfileRefreshSetting,
    AIWorkProfileSignal,
    AIWorkSignalOutbox,
    AIWorkflowInteractionAggregate,
    AIWorkflowScopeAggregate,
    AssistantAttachment,
    AssistantAuditEvent,
    AssistantConfiguration,
    AssistantMessage,
    AssistantSession,
    HashyOSConnection,
)


@admin.register(AssistantConfiguration)
class AssistantConfigurationAdmin(admin.ModelAdmin):
    list_display = ("company", "display_name", "provider", "model_name", "active")
    list_filter = ("provider", "active")
    search_fields = ("company__name", "display_name", "model_name")


@admin.register(HashyOSConnection)
class HashyOSConnectionAdmin(admin.ModelAdmin):
    fields = ("company", "account_email", "workspace_identifier")
    list_display = ("company", "account_email", "workspace_identifier")


@admin.register(AssistantSession)
class AssistantSessionAdmin(admin.ModelAdmin):
    list_display = ("title", "company", "user", "status", "last_activity_at")
    list_filter = ("status", "company")
    search_fields = ("title", "user__username")


@admin.register(AssistantMessage)
class AssistantMessageAdmin(admin.ModelAdmin):
    list_display = ("session", "role", "state", "created_at", "input_tokens", "output_tokens")
    list_filter = ("role", "state")
    search_fields = ("content", "session__title")


admin.site.register(AssistantAttachment)
admin.site.register(AssistantAuditEvent)


@admin.register(AIBaileysPartner)
class AIBaileysPartnerAdmin(admin.ModelAdmin):
    list_display = ("contact", "mobile_number_normalized", "updated_at")
    search_fields = ("contact__name", "contact__code", "contact__phone", "mobile_number_normalized")


@admin.register(AIBaileysSalesPerson)
class AIBaileysSalesPersonAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "owner_user", "wa_session_id", "status", "active")
    list_filter = ("company", "status", "active")
    search_fields = ("name", "wa_session_id", "phone_number", "owner_user__username")


@admin.register(AIBaileysConversation)
class AIBaileysConversationAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "sales_person", "customer", "customer_validation_status", "digest_status", "last_message_at")
    list_filter = ("company", "customer_validation_status", "digest_status")
    search_fields = ("name", "chat_ref", "chat_phone_number", "normalized_chat_phone_number", "customer__name")
    readonly_fields = tuple(field.name for field in AIBaileysConversation._meta.fields)


@admin.register(AIBaileysMessage)
class AIBaileysMessageAdmin(admin.ModelAdmin):
    list_display = ("conversation", "direction", "message_type", "provider_message_id", "message_timestamp")
    list_filter = ("direction", "message_type")
    search_fields = ("text", "provider_message_id", "idempotency_key", "conversation__chat_ref")
    readonly_fields = tuple(field.name for field in AIBaileysMessage._meta.fields)


@admin.register(AIBaileysSalesDigest)
class AIBaileysSalesDigestAdmin(admin.ModelAdmin):
    list_display = ("conversation", "customer", "status", "next_action", "confidence_score", "created_at")
    list_filter = ("status", "company")
    search_fields = ("summary", "customer_intent", "next_action", "conversation__chat_ref")
    readonly_fields = tuple(field.name for field in AIBaileysSalesDigest._meta.fields)


@admin.register(AIBaileysTranscriptOutbox)
class AIBaileysTranscriptOutboxAdmin(admin.ModelAdmin):
    list_display = ("projection_key", "conversation", "state", "attempts", "next_attempt_at", "processed_at")
    list_filter = ("state",)
    search_fields = ("projection_key", "error")
    readonly_fields = tuple(field.name for field in AIBaileysTranscriptOutbox._meta.fields)


@admin.register(AIBaileysWhatsAppQRWizard)
class AIBaileysWhatsAppQRWizardAdmin(admin.ModelAdmin):
    list_display = ("sales_person", "user", "login_status", "login_success", "created_at", "closed_at")
    list_filter = ("login_status", "login_success")
    readonly_fields = tuple(field.name for field in AIBaileysWhatsAppQRWizard._meta.fields)


@admin.register(AIKnowledgeBusinessFlow)
class AIKnowledgeBusinessFlowAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "status", "updated_at")
    list_filter = ("status", "company")
    search_fields = ("name", "trigger", "description")
    readonly_fields = ("created_at", "updated_at")


@admin.register(AIKnowledgeBusinessFlowGenerationJob)
class AIKnowledgeBusinessFlowGenerationJobAdmin(admin.ModelAdmin):
    list_display = ("job_id", "company", "state", "result_flow", "requested_by", "created_at")
    list_filter = ("state", "company")
    search_fields = ("job_id", "result_flow__name", "requested_by__username")
    readonly_fields = tuple(field.name for field in AIKnowledgeBusinessFlowGenerationJob._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AIWorkEpisode)
class AIWorkEpisodeAdmin(admin.ModelAdmin):
    list_display = ("workflow_scope", "company", "actor", "state", "started_at", "completed_at")
    list_filter = ("state", "company", "workflow_scope")
    search_fields = ("episode_id", "source_ref", "summary")
    readonly_fields = tuple(field.name for field in AIWorkEpisode._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AIWorkEpisodeEvent, AIWorkEpisodeInteractionSignal, AIWorkSignalOutbox, AIHashyInteractionSignalOutbox)
class AIWorkAuditAdmin(admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AIWorkflowInteractionAggregate, AIWorkflowScopeAggregate, AIWorkProfileSignal, AIWorkProfileRefreshRun)
class AIWorkDerivedAdmin(admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AIWorkProfileRefreshSetting)
class AIWorkProfileRefreshSettingAdmin(admin.ModelAdmin):
    list_display = ("company", "enabled", "interval_minutes", "batch_size", "last_run_at")
    list_filter = ("enabled",)


class AIDigestSourceInline(admin.TabularInline):
    model = AIDigestRuleSource
    extra = 0


@admin.register(AIDigestRule)
class AIDigestRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "trigger_type", "schedule_frequency", "active", "last_run_at")
    list_filter = ("trigger_type", "schedule_frequency", "active")
    search_fields = ("name", "company__name")
    filter_horizontal = ("categories",)
    inlines = (AIDigestSourceInline,)


@admin.register(AIDigestCategory)
class AIDigestCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "active")
    list_filter = ("active", "company")


@admin.register(AIDigestRuleSourceAction)
class AIDigestRuleSourceActionAdmin(admin.ModelAdmin):
    list_display = ("friendly_label", "source", "canonical_action_key", "validity_state")
    list_filter = ("validity_state", "source_type")


@admin.register(AIDigestRecord)
class AIDigestRecordAdmin(admin.ModelAdmin):
    list_display = ("summary", "company", "rule", "urgency", "confidence_score", "created_at")
    list_filter = ("urgency", "company")
    search_fields = ("summary", "trace_id", "source_ref")
    readonly_fields = tuple(field.name for field in AIDigestRecord._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AIDigestRun)
class AIDigestRunAdmin(admin.ModelAdmin):
    list_display = ("run_key", "rule_key", "trigger_type", "status", "result_count", "started_at", "finished_at")
    list_filter = ("status", "trigger_type", "owner_module")
    search_fields = ("run_key", "rule_key", "detector_key", "idempotency_key")
    readonly_fields = tuple(field.name for field in AIDigestRun._meta.fields)


@admin.register(AIKnowledgeDocument)
class AIKnowledgeDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "company", "category", "status", "active", "updated_at")
    list_filter = ("status", "active", "company", "category")
    search_fields = ("title", "category", "original_name")
    readonly_fields = ("content_sha256", "byte_size", "created_at", "updated_at")


@admin.register(AIKnowledgeChunk)
class AIKnowledgeChunkAdmin(admin.ModelAdmin):
    list_display = ("document", "company", "ordinal", "updated_at")
    list_filter = ("company",)
    search_fields = ("document__title", "content")
    readonly_fields = tuple(field.name for field in AIKnowledgeChunk._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AIKnowledgeCompanyProfile)
class AIKnowledgeCompanyProfileAdmin(admin.ModelAdmin):
    list_display = ("company", "active", "updated_at")
    list_filter = ("active",)


@admin.register(AIKnowledgeCategory)
class AIKnowledgeCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "active")
    list_filter = ("active", "company")
    search_fields = ("name", "description")
