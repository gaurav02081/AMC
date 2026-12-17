from django.contrib.auth.models import AbstractUser
from django.db import models


class Organization(models.Model):
    """A business using AMCFlow (one tenant). All business data belongs to one."""

    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    is_active = models.BooleanField(default=True)

    # Scheduling rules. Defaults follow the PRD; the Process Master will
    # later manage these per segment.
    services_per_year = models.PositiveSmallIntegerField(default=4)
    service_gap_months = models.PositiveSmallIntegerField(default=3)
    visible_days_before_due = models.PositiveSmallIntegerField(default=15)
    renewal_window_days = models.PositiveSmallIntegerField(default=30)

    # Reminders
    whatsapp_enabled = models.BooleanField(default=False)
    customer_reminder_days_before = models.PositiveSmallIntegerField(
        default=2, help_text="WhatsApp the customer this many days before a visit is due."
    )
    staff_daily_digest = models.BooleanField(
        default=True, help_text="WhatsApp each service user a daily summary of due/overdue tasks."
    )

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.name


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        MANAGER = "manager", "Manager"
        SERVICE = "service", "Service user"

    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, related_name="users", null=True, blank=True
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.SERVICE)
    mobile = models.CharField(max_length=20, blank=True, help_text="E.164, e.g. +919876543210")

    @property
    def is_manager_or_admin(self) -> bool:
        return self.role in {self.Role.ADMIN, self.Role.MANAGER}

    @property
    def is_org_admin(self) -> bool:
        return self.role == self.Role.ADMIN


class TenantModel(models.Model):
    """Base for every business table: tenant FK plus timestamps.

    Every query on these models must be filtered by organization. The API layer
    does this in one place (``apps.api.views.TenantScopedMixin``).
    """

    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
