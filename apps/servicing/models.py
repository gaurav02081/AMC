"""Servicing domain: enrollments (segments), AMC years and service tasks.

Design notes
- Money is stored as integer paise, never floats.
- A task stores only *facts* (state + due date). "Upcoming", "Due" and
  "Overdue" are derived from today's date, so no nightly job can leave them
  stale. See ``ServiceTask.display_status``.
- Business rules live in ``services.py``, not in models or views.
"""

from datetime import date, timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.accounts.models import TenantModel
from apps.customers.models import Customer, Product


class Segment(models.TextChoices):
    AMC_WITH_SYSTEM = "amc_with_system", "AMC with System"
    AMC = "amc", "AMC"
    ONE_TIME = "one_time", "One-Time Service"


AMC_SEGMENTS = {Segment.AMC_WITH_SYSTEM, Segment.AMC}


class Enrollment(TenantModel):
    """One customer in one segment, e.g. AMC with System for their RO unit.

    A customer can have several enrollments; each has its own assigned user,
    product, dates and amounts.
    """

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="enrollments")
    segment = models.CharField(max_length=20, choices=Segment.choices)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, null=True, blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="enrollments")
    # AMC with System only
    product_amount_paise = models.PositiveBigIntegerField(null=True, blank=True)
    product_sale_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return f"{self.customer} · {self.get_segment_display()}"

    @property
    def current_amc_year(self) -> "AMCYear | None":
        return self.amc_years.order_by("-year_number").first()


class AMCYear(TenantModel):
    """One contract year. Renewal creates the next one; history is kept."""

    enrollment = models.ForeignKey(Enrollment, on_delete=models.PROTECT, related_name="amc_years")
    year_number = models.PositiveSmallIntegerField(help_text="1 for the first year")
    start_date = models.DateField()
    end_date = models.DateField()
    fee_paise = models.PositiveBigIntegerField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["enrollment", "year_number"], name="uniq_amc_year"),
            models.CheckConstraint(condition=Q(end_date__gt=models.F("start_date")), name="amc_end_after_start"),
        ]
        ordering = ["enrollment", "year_number"]

    @property
    def renewal_count(self) -> int:
        return self.year_number - 1

    def is_active_on(self, day: date) -> bool:
        return self.start_date <= day <= self.end_date

    def __str__(self) -> str:
        return f"{self.enrollment} · year {self.year_number}"


class ServiceTask(TenantModel):
    class Kind(models.TextChoices):
        INCLUDED = "included", "Included AMC service"
        EXTRA = "extra", "Extra chargeable service"
        ONE_TIME = "one_time", "One-time service"

    class State(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    class DisplayStatus(models.TextChoices):
        UPCOMING = "upcoming", "Upcoming"
        DUE = "due", "Due"
        OVERDUE = "overdue", "Overdue"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    OPEN_STATES = (State.OPEN, State.IN_PROGRESS)

    enrollment = models.ForeignKey(Enrollment, on_delete=models.PROTECT, related_name="tasks")
    amc_year = models.ForeignKey(AMCYear, on_delete=models.PROTECT, null=True, blank=True, related_name="tasks")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    sequence = models.PositiveSmallIntegerField(null=True, blank=True, help_text="1..N for included services")
    description = models.TextField(blank=True)

    due_date = models.DateField(db_index=True)
    # One-time services book a time block.
    slot_start = models.DateTimeField(null=True, blank=True)
    slot_end = models.DateTimeField(null=True, blank=True)

    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="tasks")
    state = models.CharField(max_length=20, choices=State.choices, default=State.OPEN, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_reason = models.TextField(blank=True)

    # Extra and one-time services carry a charge; included services do not.
    amount_billed_paise = models.PositiveBigIntegerField(null=True, blank=True)
    amount_collected_paise = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["amc_year", "sequence"],
                condition=Q(kind="included"),
                name="uniq_included_service_per_year",
            ),
        ]
        ordering = ["due_date", "id"]

    def __str__(self) -> str:
        label = f"service {self.sequence}" if self.kind == self.Kind.INCLUDED else self.get_kind_display()
        return f"{self.enrollment.customer.name} · {label} · {self.due_date}"

    def display_status(self, today: date, visible_days: int) -> str:
        if self.state != self.State.OPEN:
            return self.state  # in_progress / completed / cancelled map 1:1
        if self.due_date < today:
            return self.DisplayStatus.OVERDUE
        if self.due_date <= today + timedelta(days=visible_days):
            return self.DisplayStatus.DUE
        return self.DisplayStatus.UPCOMING
