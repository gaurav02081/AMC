"""Business rules for AMCs and services.

Every state change goes through a function here so the rules (and permission
checks) are enforced in one place, whether the call comes from the API,
the admin, a management command or a test.
"""

import calendar
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.accounts.models import User

from .models import AMC_SEGMENTS, AMCYear, Enrollment, Segment, ServiceTask

Role = User.Role
State = ServiceTask.State
Kind = ServiceTask.Kind


class DomainError(Exception):
    """A business rule was broken. The API turns this into HTTP 400."""


class PermissionDenied(DomainError):
    """The actor's role does not allow this action. The API returns 403."""


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def add_months(day: date, months: int) -> date:
    """Add calendar months, clamping to month end (31 Jan + 1 month = 28/29 Feb)."""
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def included_due_date(amc_start: date, sequence: int, gap_months: int) -> date:
    """Due date of the n-th included service.

    Anchored to the AMC start date, not to when the previous visit happened,
    so a late visit does not push the remaining services past the AMC year.
    """
    return add_months(amc_start, gap_months * sequence)


def _today() -> date:
    return timezone.localdate()


def _require_manager(actor: User) -> None:
    if not actor.is_manager_or_admin:
        raise PermissionDenied("Only an Admin or Manager can do this.")


def _require_same_org(actor: User, obj) -> None:
    if actor.organization_id != obj.organization_id:
        # Same message as "not found" so other tenants' IDs are not revealed.
        raise PermissionDenied("Not found.")


def _require_task_access(actor: User, task: ServiceTask) -> None:
    _require_same_org(actor, task)
    if not actor.is_manager_or_admin and task.assigned_to_id != actor.pk:
        raise PermissionDenied("Not found.")


# --------------------------------------------------------------------------
# queries
# --------------------------------------------------------------------------


def visible_tasks(user: User) -> QuerySet[ServiceTask]:
    """Tasks a user may see: whole org for Admin/Manager, own tasks for service users."""
    qs = ServiceTask.objects.filter(organization_id=user.organization_id).select_related(
        "enrollment__customer", "assigned_to", "amc_year"
    )
    if not user.is_manager_or_admin:
        qs = qs.filter(assigned_to=user)
    return qs


def filter_by_status(qs: QuerySet[ServiceTask], status: str, today: date, visible_days: int):
    """DB-level equivalent of ``ServiceTask.display_status``."""
    window_end = today + timedelta(days=visible_days)
    D = ServiceTask.DisplayStatus
    if status == D.OVERDUE:
        return qs.filter(state=State.OPEN, due_date__lt=today)
    if status == D.DUE:
        return qs.filter(state=State.OPEN, due_date__gte=today, due_date__lte=window_end)
    if status == D.UPCOMING:
        return qs.filter(state=State.OPEN, due_date__gt=window_end)
    if status in {D.IN_PROGRESS, D.COMPLETED, D.CANCELLED}:
        return qs.filter(state=status)
    raise DomainError(f"Unknown status '{status}'.")


def task_list_for_user(user: User, today: date | None = None) -> QuerySet[ServiceTask]:
    """The field team's list: open tasks that are overdue or within the visibility window."""
    today = today or _today()
    org = user.organization
    window_end = today + timedelta(days=org.visible_days_before_due)
    return visible_tasks(user).filter(state__in=ServiceTask.OPEN_STATES, due_date__lte=window_end)


# --------------------------------------------------------------------------
# AMC lifecycle
# --------------------------------------------------------------------------


def _create_included_service(amc_year: AMCYear, sequence: int) -> ServiceTask:
    org = amc_year.organization
    enrollment = amc_year.enrollment
    return ServiceTask.objects.create(
        organization=org,
        enrollment=enrollment,
        amc_year=amc_year,
        kind=Kind.INCLUDED,
        sequence=sequence,
        due_date=included_due_date(amc_year.start_date, sequence, org.service_gap_months),
        assigned_to=enrollment.assigned_to,
    )


@transaction.atomic
def start_amc(actor: User, enrollment: Enrollment, start_date: date, fee_paise: int) -> AMCYear:
    """Start the first AMC year and create service 1."""
    _require_manager(actor)
    _require_same_org(actor, enrollment)
    if enrollment.segment not in AMC_SEGMENTS:
        raise DomainError("Only AMC segments have an AMC contract.")
    if enrollment.amc_years.exists():
        raise DomainError("AMC already started. Use renew for the next year.")
    if enrollment.segment == Segment.AMC_WITH_SYSTEM and enrollment.product_amount_paise is None:
        raise DomainError("Record the product sale amount before starting an AMC with System.")
    return _create_amc_year(actor, enrollment, 1, start_date, fee_paise)


def _create_amc_year(actor, enrollment, year_number, start_date, fee_paise) -> AMCYear:
    if fee_paise is None or fee_paise <= 0:
        raise DomainError("AMC amount must be greater than zero.")
    amc_year = AMCYear.objects.create(
        organization=enrollment.organization,
        enrollment=enrollment,
        year_number=year_number,
        start_date=start_date,
        end_date=add_months(start_date, 12) - timedelta(days=1),
        fee_paise=fee_paise,
        created_by=actor,
    )
    _create_included_service(amc_year, 1)
    return amc_year


def can_renew(amc_year: AMCYear, today: date | None = None) -> bool:
    """Renewed button: 30 days before AMC end, or once the last included service is closed."""
    today = today or _today()
    org = amc_year.organization
    if amc_year.enrollment.current_amc_year != amc_year:
        return False  # only the latest year can be renewed
    if today >= amc_year.end_date - timedelta(days=org.renewal_window_days):
        return True
    return amc_year.tasks.filter(kind=Kind.INCLUDED, sequence=org.services_per_year, state=State.COMPLETED).exists()


@transaction.atomic
def renew_amc(
    actor: User, enrollment: Enrollment, start_date: date, fee_paise: int, today: date | None = None
) -> AMCYear:
    _require_manager(actor)
    _require_same_org(actor, enrollment)
    current = enrollment.current_amc_year
    if current is None:
        raise DomainError("No AMC to renew. Start one first.")
    if not can_renew(current, today):
        raise DomainError("Renewal opens 30 days before the AMC ends or after the last service is closed.")
    if start_date <= current.start_date:
        raise DomainError("New AMC year must start after the current one.")
    return _create_amc_year(actor, enrollment, current.year_number + 1, start_date, fee_paise)


# --------------------------------------------------------------------------
# task lifecycle
# --------------------------------------------------------------------------


@transaction.atomic
def start_visit(actor: User, task: ServiceTask) -> ServiceTask:
    _require_task_access(actor, task)
    if task.state != State.OPEN:
        raise DomainError(f"Cannot start a task that is {task.get_state_display().lower()}.")
    task.state = State.IN_PROGRESS
    task.started_at = timezone.now()
    task.save(update_fields=["state", "started_at", "updated_at"])
    return task


@transaction.atomic
def complete_service(
    actor: User, task: ServiceTask, amount_collected_paise: int = 0
) -> tuple[ServiceTask, ServiceTask | None]:
    """Close a task. For included services, create the next one until N are done.

    Returns ``(closed_task, next_task_or_None)``.
    """
    task = ServiceTask.objects.select_for_update().get(pk=task.pk)  # guard double submit
    _require_task_access(actor, task)
    if task.state not in ServiceTask.OPEN_STATES:
        raise DomainError("Task is already closed.")
    if amount_collected_paise < 0:
        raise DomainError("Amount collected cannot be negative.")

    now = timezone.now()
    task.state = State.COMPLETED
    task.started_at = task.started_at or now
    task.completed_at = now
    task.amount_collected_paise = amount_collected_paise
    task.save()

    return task, _create_next_included_if_needed(task)


@transaction.atomic
def add_extra_service(
    actor: User,
    amc_year: AMCYear,
    due_date: date,
    amount_billed_paise: int,
    description: str = "",
    assigned_to: User | None = None,
    today: date | None = None,
) -> ServiceTask:
    """Chargeable visit on an active AMC. Does not count towards the included services."""
    _require_manager(actor)
    _require_same_org(actor, amc_year)
    today = today or _today()
    if amc_year.end_date < today:
        raise DomainError("Extra services can only be added to an active AMC.")
    if not amount_billed_paise or amount_billed_paise <= 0:
        raise DomainError("Amount is mandatory for an extra service.")
    return ServiceTask.objects.create(
        organization=amc_year.organization,
        enrollment=amc_year.enrollment,
        amc_year=amc_year,
        kind=Kind.EXTRA,
        due_date=due_date,
        description=description,
        amount_billed_paise=amount_billed_paise,
        assigned_to=assigned_to or amc_year.enrollment.assigned_to,
    )


@transaction.atomic
def book_one_time_service(
    actor: User,
    enrollment: Enrollment,
    slot_start: datetime,
    slot_end: datetime,
    description: str,
    amount_billed_paise: int | None = None,
    assigned_to: User | None = None,
) -> ServiceTask:
    _require_manager(actor)
    _require_same_org(actor, enrollment)
    if enrollment.segment != Segment.ONE_TIME:
        raise DomainError("Book one-time visits on a One-Time Service enrollment.")
    if slot_end <= slot_start:
        raise DomainError("Time block must end after it starts.")
    if not description.strip():
        raise DomainError("Describe the service required.")
    return ServiceTask.objects.create(
        organization=enrollment.organization,
        enrollment=enrollment,
        kind=Kind.ONE_TIME,
        due_date=timezone.localtime(slot_start).date(),
        slot_start=slot_start,
        slot_end=slot_end,
        description=description,
        amount_billed_paise=amount_billed_paise,
        assigned_to=assigned_to or enrollment.assigned_to,
    )


@transaction.atomic
def reschedule(actor: User, task: ServiceTask, new_due_date: date) -> ServiceTask:
    _require_manager(actor)
    _require_same_org(actor, task)
    if task.state not in ServiceTask.OPEN_STATES:
        raise DomainError("Only open services can be rescheduled.")
    task.due_date = new_due_date
    task.save(update_fields=["due_date", "updated_at"])
    return task


def _create_next_included_if_needed(task: ServiceTask) -> ServiceTask | None:
    org = task.organization
    if task.kind != Kind.INCLUDED or task.sequence >= org.services_per_year:
        return None
    if task.amc_year.tasks.filter(kind=Kind.INCLUDED, sequence=task.sequence + 1).exists():
        return None
    return _create_included_service(task.amc_year, task.sequence + 1)


@transaction.atomic
def cancel_task(actor: User, task: ServiceTask, reason: str) -> tuple[ServiceTask, ServiceTask | None]:
    """Cancel an open task.

    Cancelling an included service still creates the next one, so one
    cancelled visit never silently ends the AMC's schedule.
    """
    _require_manager(actor)
    _require_same_org(actor, task)
    if task.state not in ServiceTask.OPEN_STATES:
        raise DomainError("Only open services can be cancelled.")
    if not reason.strip():
        raise DomainError("A reason is required to cancel.")
    task.state = State.CANCELLED
    task.cancelled_reason = reason
    task.save(update_fields=["state", "cancelled_reason", "updated_at"])
    return task, _create_next_included_if_needed(task)
