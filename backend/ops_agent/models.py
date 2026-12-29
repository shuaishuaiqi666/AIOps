"""3-table lean data model for alerts, diagnosis runs, tool audits, and human approvals."""

from __future__ import annotations

from django.db import models
from django.utils import timezone


class AlertEvent(models.Model):
    STATUS_CHOICES = [
        ("firing", "告警中"),
        ("diagnosing", "诊断中"),
        ("diagnosed", "已诊断"),
        ("inconclusive", "证据不足"),
        ("resolved", "已恢复"),
    ]

    fingerprint = models.CharField(max_length=128, db_index=True)
    alert_name = models.CharField(max_length=128)
    severity = models.CharField(max_length=32, default="warning")
    service = models.CharField(max_length=128, blank=True, default="")
    instance = models.CharField(max_length=128, blank=True, default="")
    summary = models.TextField(blank=True, default="")
    raw_payload = models.JSONField(default=dict)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="firing")
    hit_count = models.PositiveIntegerField(default=1)
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-last_seen_at"]

    def __str__(self) -> str:
        return f"[{self.severity}] {self.alert_name} ({self.service or self.instance})"


class DiagnosisRun(models.Model):
    STATUS_CHOICES = [
        ("running", "运行中"),
        ("diagnosed", "已定位根因"),
        ("inconclusive", "证据不足拒答"),
        ("failed", "执行失败"),
    ]

    alert = models.ForeignKey(AlertEvent, on_delete=models.CASCADE, related_name="runs")
    skill_name = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="running")
    step_count = models.PositiveIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(default=0)
    root_cause = models.TextField(blank=True, default="")
    confidence = models.CharField(max_length=32, default="low")
    report_json = models.JSONField(default=dict)
    trace_json = models.JSONField(default=list)
    evidence_json = models.JSONField(default=list)
    token_usage = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Run#{self.id} [{self.status}] {self.alert.alert_name}"


class AuditAndApproval(models.Model):
    RECORD_TYPE_CHOICES = [
        ("tool_audit", "工具调用审计"),
        ("approval", "高危处置审批"),
    ]
    APPROVAL_STATUS_CHOICES = [
        ("n/a", "不适用"),
        ("pending", "待人工审批"),
        ("approved", "已批准"),
        ("rejected", "已拒绝"),
        ("executed", "已执行"),
    ]

    run = models.ForeignKey(DiagnosisRun, on_delete=models.CASCADE, related_name="audits")
    record_type = models.CharField(max_length=32, choices=RECORD_TYPE_CHOICES, default="tool_audit")
    tool_name = models.CharField(max_length=128)
    permission = models.CharField(max_length=32, default="read_only")
    args_json = models.JSONField(default=dict)
    output_summary = models.TextField(blank=True, default="")
    latency_ms = models.PositiveIntegerField(default=0)
    success = models.BooleanField(default=True)
    approval_status = models.CharField(max_length=32, choices=APPROVAL_STATUS_CHOICES, default="n/a")
    reviewer = models.CharField(max_length=64, blank=True, default="")
    execution_output = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.record_type}:{self.tool_name} ({self.approval_status})"
