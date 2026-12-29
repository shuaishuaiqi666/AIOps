from django.urls import path
from ops_agent import views

urlpatterns = [
    path("health/", views.health_check, name="health-check"),
    path("alerts/webhook/", views.alertmanager_webhook, name="alertmanager-webhook"),
    path("alerts/diagnose/", views.manual_diagnose, name="manual-diagnose"),
    path("alerts/", views.list_alerts, name="list-alerts"),
    path("alerts/<int:alert_id>/", views.alert_detail, name="alert-detail"),
    path("runs/<int:run_id>/stream/", views.stream_run_sse, name="stream-run-sse"),
    path("approvals/", views.list_approvals, name="list-approvals"),
    path("approvals/<int:approval_id>/decide/", views.decide_approval, name="decide-approval"),
    path("audit-logs/", views.list_audit_logs, name="list-audit-logs"),
    path("ontology/check/", views.ontology_check, name="ontology-check"),
]
