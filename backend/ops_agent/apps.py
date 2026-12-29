from django.apps import AppConfig


class OpsAgentConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ops_agent"
    verbose_name = "AIOps 智能告警诊断"
