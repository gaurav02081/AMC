from datetime import date, timedelta

import pytest

from apps.notifications.models import ReminderLog
from apps.notifications.providers import ConsoleProvider, WhatsAppError, normalize_msisdn
from apps.notifications.reminders import run_reminders
from apps.servicing import services

START = date(2027, 1, 10)
FIRST_DUE = date(2027, 4, 10)


class FailingProvider:
    def send_template(self, to, template, params, language):
        raise WhatsAppError("HTTP 500")


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("9876543210", "919876543210"),
        ("+91 98765-43210", "919876543210"),
        ("09876543210", "919876543210"),
        ("0091 9876543210", "919876543210"),
        ("+14155552671", "14155552671"),
    ],
)
def test_normalize_msisdn(raw, expected):
    assert normalize_msisdn(raw) == expected


def test_normalize_msisdn_rejects_garbage():
    with pytest.raises(WhatsAppError):
        normalize_msisdn("12345")


@pytest.fixture
def started_amc(manager, amc_enrollment):
    return services.start_amc(manager, amc_enrollment, START, 4_000_00)


def customer_msgs():
    return [m for m in ConsoleProvider.sent if m["template"] == "service_reminder"]


def test_customer_reminder_sent_n_days_before(started_amc, org):
    org.customer_reminder_days_before = 2
    org.save()

    run_reminders(today=FIRST_DUE - timedelta(days=3))
    assert customer_msgs() == []

    summary = run_reminders(today=FIRST_DUE - timedelta(days=2))
    assert summary.sent >= 1
    (msg,) = customer_msgs()
    assert msg["to"] == "919811122233"
    assert msg["params"] == ["Sharma", "AMC service 1 of 4", "Aqua RO Services", "10 Apr 2027"]


def test_reminder_job_is_idempotent(started_amc):
    day = FIRST_DUE - timedelta(days=1)
    run_reminders(today=day)
    run_reminders(today=day)
    run_reminders(today=FIRST_DUE)  # still inside the window
    assert len(customer_msgs()) == 1


def test_rescheduled_visit_gets_new_reminder(started_amc, manager):
    run_reminders(today=FIRST_DUE - timedelta(days=1))
    task = started_amc.tasks.first()
    new_due = FIRST_DUE + timedelta(days=10)
    services.reschedule(manager, task, new_due)
    run_reminders(today=new_due - timedelta(days=1))
    assert len(customer_msgs()) == 2


def test_no_reminder_when_opted_out_or_disabled(started_amc, customer, org):
    customer.whatsapp_opt_in = False
    customer.save()
    run_reminders(today=FIRST_DUE)
    assert customer_msgs() == []

    customer.whatsapp_opt_in = True
    customer.save()
    org.whatsapp_enabled = False
    org.save()
    ConsoleProvider.sent.clear()
    run_reminders(today=FIRST_DUE + timedelta(days=1))
    assert ConsoleProvider.sent == []  # nothing at all for a disabled org


def test_no_reminder_for_completed_task(started_amc, tech):
    services.complete_service(tech, started_amc.tasks.first())
    run_reminders(today=FIRST_DUE)
    assert customer_msgs() == []


def test_failed_send_is_retried_next_run(started_amc):
    day = FIRST_DUE - timedelta(days=1)
    summary = run_reminders(today=day, provider=FailingProvider())
    assert summary.failed >= 1
    assert ReminderLog.objects.filter(status=ReminderLog.Status.FAILED).exists()

    run_reminders(today=day)  # console provider works
    log = ReminderLog.objects.get(kind=ReminderLog.Kind.SERVICE_DUE)
    assert log.status == ReminderLog.Status.SENT and log.attempts == 2
    assert len(customer_msgs()) == 1


def test_invalid_number_is_skipped_not_failed(started_amc, customer):
    customer.mobile = "123"
    customer.save()
    summary = run_reminders(today=FIRST_DUE)
    assert summary.skipped >= 1 and summary.failed == 0


def test_staff_digest_counts_due_and_overdue(started_amc, manager, tech, org):
    services.add_extra_service(manager, started_amc, date(2027, 2, 1), 500_00, today=date(2027, 1, 20))
    run_reminders(today=date(2027, 4, 1))  # extra is overdue, service 1 is due

    (digest,) = [m for m in ConsoleProvider.sent if m["template"] == "staff_daily_tasks"]
    assert digest["to"] == "919876500001"
    assert digest["params"] == ["ravi", "1", "1"]

    run_reminders(today=date(2027, 4, 1))
    assert len([m for m in ConsoleProvider.sent if m["template"] == "staff_daily_tasks"]) == 1


def test_renewal_reminder_once_per_amc_year(started_amc):
    window_day = started_amc.end_date - timedelta(days=20)
    run_reminders(today=window_day)
    run_reminders(today=window_day + timedelta(days=1))
    renewals = [m for m in ConsoleProvider.sent if m["template"] == "amc_renewal_due"]
    assert len(renewals) == 1
    assert renewals[0]["params"] == ["Sharma", "Aqua RO Services", "09 Jan 2028"]


def test_no_renewal_reminder_after_renewal(started_amc, manager, tech, amc_enrollment):
    for _ in range(4):
        services.complete_service(tech, started_amc.tasks.filter(state="open").first())
    services.renew_amc(manager, amc_enrollment, date(2028, 1, 10), 4_500_00, today=date(2027, 12, 1))
    run_reminders(today=date(2027, 12, 25))
    assert [m for m in ConsoleProvider.sent if m["template"] == "amc_renewal_due"] == []
