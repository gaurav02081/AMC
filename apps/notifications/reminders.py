"""The reminder job. Run it daily (or hourly; it is idempotent):

    python manage.py send_reminders

Templates expected in WhatsApp Manager (names are configurable below):

  service_reminder   Hi {{1}}, your {{2}} with {{3}} is due on {{4}}. Our technician will contact you.
  amc_renewal_due    Hi {{1}}, your AMC with {{2}} ends on {{3}}. Reply to renew and keep your free services.
  staff_daily_tasks  Good morning {{1}}. You have {{2}} services due and {{3}} overdue. Open the app for details.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from apps.accounts.models import Organization, User
from apps.servicing.models import AMCYear, ServiceTask

from .models import ReminderLog
from .providers import WhatsAppError, WhatsAppProvider, get_provider, normalize_msisdn

logger = logging.getLogger(__name__)

TEMPLATE_SERVICE = "service_reminder"
TEMPLATE_RENEWAL = "amc_renewal_due"
TEMPLATE_STAFF = "staff_daily_tasks"


@dataclass
class RunSummary:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    already_done: int = 0
    errors: list[str] = field(default_factory=list)

    def merge(self, other: "RunSummary") -> None:
        self.sent += other.sent
        self.failed += other.failed
        self.skipped += other.skipped
        self.already_done += other.already_done
        self.errors += other.errors


def _fmt_date(d: date) -> str:
    return d.strftime("%d %b %Y")


def _send_once(
    provider: WhatsAppProvider,
    org: Organization,
    summary: RunSummary,
    *,
    dedupe_key: str,
    kind: str,
    raw_number: str,
    template: str,
    params: list[str],
    task: ServiceTask | None = None,
) -> None:
    with transaction.atomic():
        log, _ = ReminderLog.objects.get_or_create(
            dedupe_key=dedupe_key,
            defaults=dict(organization=org, kind=kind, template=template, params=params, task=task),
        )
        log = ReminderLog.objects.select_for_update().get(pk=log.pk)  # one sender per key
        if log.status in {ReminderLog.Status.SENT, ReminderLog.Status.SKIPPED}:
            summary.already_done += 1
            return

        log.attempts += 1
        try:
            log.to_number = normalize_msisdn(raw_number)
        except WhatsAppError as exc:
            log.status, log.error = ReminderLog.Status.SKIPPED, str(exc)
            log.save()
            summary.skipped += 1
            return

        try:
            log.provider_message_id = provider.send_template(
                log.to_number, template, params, settings.WHATSAPP_TEMPLATE_LANGUAGE
            )
            log.status, log.error, log.sent_at = ReminderLog.Status.SENT, "", timezone.now()
            summary.sent += 1
        except WhatsAppError as exc:
            log.status, log.error = ReminderLog.Status.FAILED, str(exc)
            summary.failed += 1
            summary.errors.append(f"{dedupe_key}: {exc}")
            logger.warning("WhatsApp send failed for %s: %s", dedupe_key, exc)
        log.save()


def _service_label(task: ServiceTask, services_per_year: int) -> str:
    if task.kind == ServiceTask.Kind.INCLUDED:
        return f"AMC service {task.sequence} of {services_per_year}"
    if task.kind == ServiceTask.Kind.EXTRA:
        return "extra service visit"
    return "service visit"


def send_customer_service_reminders(org, provider, today) -> RunSummary:
    summary = RunSummary()
    window_end = today + timedelta(days=org.customer_reminder_days_before)
    tasks = (
        ServiceTask.objects.filter(
            organization=org,
            state=ServiceTask.State.OPEN,
            due_date__gte=today,
            due_date__lte=window_end,
            enrollment__customer__whatsapp_opt_in=True,
        )
        .exclude(enrollment__customer__mobile="")
        .select_related("enrollment__customer")
    )
    for task in tasks:
        customer = task.enrollment.customer
        _send_once(
            provider,
            org,
            summary,
            # due date in the key: a rescheduled visit gets a fresh reminder
            dedupe_key=f"svc:{task.pk}:{task.due_date.isoformat()}",
            kind=ReminderLog.Kind.SERVICE_DUE,
            raw_number=customer.mobile,
            template=TEMPLATE_SERVICE,
            params=[customer.name, _service_label(task, org.services_per_year), org.name, _fmt_date(task.due_date)],
            task=task,
        )
    return summary


def send_customer_renewal_reminders(org, provider, today) -> RunSummary:
    summary = RunSummary()
    later_year = AMCYear.objects.filter(enrollment=OuterRef("enrollment"), year_number__gt=OuterRef("year_number"))
    years = (
        AMCYear.objects.filter(
            organization=org,
            end_date__gte=today,
            end_date__lte=today + timedelta(days=org.renewal_window_days),
            enrollment__is_active=True,
            enrollment__customer__whatsapp_opt_in=True,
        )
        .exclude(Exists(later_year))
        .select_related("enrollment__customer")
    )
    for amc_year in years:
        customer = amc_year.enrollment.customer
        _send_once(
            provider,
            org,
            summary,
            dedupe_key=f"renew:{amc_year.pk}",
            kind=ReminderLog.Kind.RENEWAL_DUE,
            raw_number=customer.mobile,
            template=TEMPLATE_RENEWAL,
            params=[customer.name, org.name, _fmt_date(amc_year.end_date)],
        )
    return summary


def send_staff_digests(org, provider, today) -> RunSummary:
    summary = RunSummary()
    window_end = today + timedelta(days=org.visible_days_before_due)
    open_state = Q(tasks__state=ServiceTask.State.OPEN)
    users = (
        User.objects.filter(organization=org, is_active=True, role=User.Role.SERVICE)
        .exclude(mobile="")
        .annotate(
            due=Count("tasks", filter=open_state & Q(tasks__due_date__gte=today, tasks__due_date__lte=window_end)),
            overdue=Count("tasks", filter=open_state & Q(tasks__due_date__lt=today)),
        )
        .filter(Q(due__gt=0) | Q(overdue__gt=0))
    )
    for user in users:
        _send_once(
            provider,
            org,
            summary,
            dedupe_key=f"digest:{user.pk}:{today.isoformat()}",
            kind=ReminderLog.Kind.STAFF_DIGEST,
            raw_number=user.mobile,
            template=TEMPLATE_STAFF,
            params=[user.first_name or user.username, str(user.due), str(user.overdue)],
        )
    return summary


def run_reminders(today: date | None = None, provider: WhatsAppProvider | None = None) -> RunSummary:
    today = today or timezone.localdate()
    provider = provider or get_provider()
    total = RunSummary()
    for org in Organization.objects.filter(is_active=True, whatsapp_enabled=True):
        total.merge(send_customer_service_reminders(org, provider, today))
        total.merge(send_customer_renewal_reminders(org, provider, today))
        if org.staff_daily_digest:
            total.merge(send_staff_digests(org, provider, today))
    return total
