from django.db import models

from apps.accounts.models import TenantModel


class ReminderLog(TenantModel):
    """One row per reminder that should be sent exactly once.

    ``dedupe_key`` makes the reminder job idempotent: it can run every hour,
    run twice, or be re-run after a crash without double-messaging anyone.
    Failed sends are retried on the next run.
    """

    class Kind(models.TextChoices):
        SERVICE_DUE = "service_due", "Service due (customer)"
        RENEWAL_DUE = "renewal_due", "AMC renewal due (customer)"
        STAFF_DIGEST = "staff_digest", "Daily task digest (staff)"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    dedupe_key = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    to_number = models.CharField(max_length=20, blank=True)
    template = models.CharField(max_length=100)
    params = models.JSONField(default=list)
    task = models.ForeignKey("servicing.ServiceTask", null=True, blank=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    provider_message_id = models.CharField(max_length=100, blank=True)
    error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.kind} → {self.to_number} [{self.status}]"
