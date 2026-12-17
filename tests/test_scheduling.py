"""PRD acceptance criteria for scheduling, extra services and renewal."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from apps.customers.models import Product
from apps.servicing import services
from apps.servicing.models import Enrollment, Segment, ServiceTask
from apps.servicing.services import DomainError, PermissionDenied, add_months

START = date(2027, 1, 10)
IST = ZoneInfo("Asia/Kolkata")
Kind, State = ServiceTask.Kind, ServiceTask.State


def included(amc_year):
    return amc_year.tasks.filter(kind=Kind.INCLUDED).order_by("sequence")


def close_all_included(actor, amc_year, n=4):
    for _ in range(n):
        task = included(amc_year).filter(state=State.OPEN).first()
        services.complete_service(actor, task)


# --- date helper -------------------------------------------------------------


@pytest.mark.parametrize(
    "start,months,expected",
    [
        (date(2027, 1, 31), 1, date(2027, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),  # leap year
        (date(2027, 11, 15), 3, date(2028, 2, 15)),
        (date(2027, 1, 10), 12, date(2028, 1, 10)),
    ],
)
def test_add_months_clamps_to_month_end(start, months, expected):
    assert add_months(start, months) == expected


# --- AC: Starting an AMC creates service 1 of 4 with a due date -----------------


def test_start_amc_creates_first_service(manager, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)

    assert amc_year.end_date == date(2028, 1, 9)
    tasks = list(included(amc_year))
    assert len(tasks) == 1
    assert tasks[0].sequence == 1
    assert tasks[0].due_date == date(2027, 4, 10)  # start + 3 months
    assert tasks[0].assigned_to == amc_enrollment.assigned_to


def test_amc_with_system_requires_product_amount(manager, org, customer, product, tech):
    enrollment = Enrollment.objects.create(
        organization=org, customer=customer, segment=Segment.AMC_WITH_SYSTEM, product=product, assigned_to=tech
    )
    with pytest.raises(DomainError):
        services.start_amc(manager, enrollment, START, 4_000_00)


def test_cannot_start_amc_twice(manager, amc_enrollment):
    services.start_amc(manager, amc_enrollment, START, 4_000_00)
    with pytest.raises(DomainError):
        services.start_amc(manager, amc_enrollment, START, 4_000_00)


def test_service_user_cannot_start_amc(tech, amc_enrollment):
    with pytest.raises(PermissionDenied):
        services.start_amc(tech, amc_enrollment, START, 4_000_00)


# --- AC: A service shows in the assigned user's list 15 days before it is due -----


def test_task_visible_15_days_before_due(manager, tech, amc_enrollment):
    services.start_amc(manager, amc_enrollment, START, 4_000_00)  # due 2027-04-10
    due = date(2027, 4, 10)

    assert not services.task_list_for_user(tech, today=due - timedelta(days=16)).exists()
    assert services.task_list_for_user(tech, today=due - timedelta(days=15)).count() == 1


def test_display_status_transitions(manager, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    task = included(amc_year).first()
    due = task.due_date

    assert task.display_status(due - timedelta(days=16), 15) == "upcoming"
    assert task.display_status(due - timedelta(days=15), 15) == "due"
    assert task.display_status(due, 15) == "due"
    assert task.display_status(due + timedelta(days=1), 15) == "overdue"


# --- AC: Closing service 1, 2 or 3 creates the next one --------------------------


def test_closing_services_creates_next_until_four(manager, tech, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)

    expected_due = [date(2027, 4, 10), date(2027, 7, 10), date(2027, 10, 10), date(2028, 1, 10)]
    for seq in range(1, 5):
        task = included(amc_year).get(sequence=seq)
        assert task.due_date == expected_due[seq - 1]
        _, next_task = services.complete_service(tech, task, amount_collected_paise=0)
        if seq < 4:
            assert next_task.sequence == seq + 1
        else:
            assert next_task is None

    assert included(amc_year).count() == 4
    assert included(amc_year).filter(state=State.COMPLETED).count() == 4


def test_late_visit_does_not_shift_next_due_date(manager, tech, amc_enrollment):
    """Due dates are anchored to the AMC start, so late visits don't drift the schedule."""
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    task1 = included(amc_year).get(sequence=1)
    services.reschedule(manager, task1, date(2027, 5, 30))  # done 7 weeks late
    _, task2 = services.complete_service(tech, task1)
    assert task2.due_date == date(2027, 7, 10)


def test_cancelling_included_service_still_creates_next(manager, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    _, next_task = services.cancel_task(manager, included(amc_year).first(), "Customer away")
    assert next_task.sequence == 2


def test_double_complete_is_rejected(manager, tech, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    task = included(amc_year).first()
    services.complete_service(tech, task)
    with pytest.raises(DomainError):
        services.complete_service(tech, task)
    assert included(amc_year).count() == 2


# --- AC: An extra service leaves the included service count unchanged -------------


def test_extra_service_does_not_count(manager, tech, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    extra = services.add_extra_service(manager, amc_year, date(2027, 2, 1), 500_00, "Leak fix", today=date(2027, 1, 20))
    assert extra.kind == Kind.EXTRA and extra.sequence is None
    services.complete_service(tech, extra, amount_collected_paise=500_00)
    assert included(amc_year).count() == 1  # still only service 1


def test_extra_service_amount_is_mandatory(manager, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    with pytest.raises(DomainError):
        services.add_extra_service(manager, amc_year, date(2027, 2, 1), 0, today=date(2027, 1, 20))


def test_extra_service_needs_active_amc(manager, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    with pytest.raises(DomainError):
        services.add_extra_service(manager, amc_year, date(2028, 3, 1), 500_00, today=date(2028, 2, 1))


# --- AC: Pressing Renewed unlocks 4 new services and keeps the old history -------


def test_renew_not_allowed_too_early(manager, amc_enrollment):
    services.start_amc(manager, amc_enrollment, START, 4_000_00)
    with pytest.raises(DomainError):
        services.renew_amc(manager, amc_enrollment, date(2028, 1, 10), 4_500_00, today=date(2027, 6, 1))


def test_renew_allowed_30_days_before_end(manager, amc_enrollment):
    year1 = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    assert not services.can_renew(year1, today=year1.end_date - timedelta(days=31))
    assert services.can_renew(year1, today=year1.end_date - timedelta(days=30))


def test_renew_allowed_after_fourth_service(manager, tech, amc_enrollment):
    year1 = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    close_all_included(tech, year1)
    year2 = services.renew_amc(manager, amc_enrollment, date(2028, 1, 10), 4_500_00, today=date(2027, 11, 1))

    assert year2.year_number == 2 and year2.renewal_count == 1
    assert included(year2).count() == 1 and included(year2).first().sequence == 1
    # history kept
    assert amc_enrollment.amc_years.count() == 2
    assert included(year1).count() == 4
    # old year can no longer be renewed
    assert not services.can_renew(year1, today=date(2027, 12, 20))


# --- AC: A service user cannot see another user's tasks --------------------------


def test_service_user_sees_only_own_tasks(manager, tech, tech2, amc_enrollment):
    services.start_amc(manager, amc_enrollment, START, 4_000_00)
    assert services.visible_tasks(tech).count() == 1
    assert services.visible_tasks(tech2).count() == 0
    assert services.visible_tasks(manager).count() == 1


def test_service_user_cannot_complete_others_task(manager, tech2, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    with pytest.raises(PermissionDenied):
        services.complete_service(tech2, included(amc_year).first())


# --- AC: One customer can hold two segments, each with its own dates and amounts --


def test_customer_with_two_segments(org, manager, tech, tech2, customer, amc_enrollment):
    other_product = Product.objects.create(organization=org, customer=customer, name="Water softener")
    one_time = Enrollment.objects.create(
        organization=org, customer=customer, segment=Segment.ONE_TIME, product=other_product, assigned_to=tech2
    )
    amc_year = services.start_amc(manager, amc_enrollment, START, 4_000_00)
    visit = services.book_one_time_service(
        manager,
        one_time,
        datetime(2027, 2, 5, 10, tzinfo=IST),
        datetime(2027, 2, 5, 12, tzinfo=IST),
        "Softener not regenerating",
        amount_billed_paise=800_00,
    )

    assert customer.enrollments.count() == 2
    assert visit.due_date == date(2027, 2, 5) and visit.assigned_to == tech2
    assert included(amc_year).first().assigned_to == tech


def test_one_time_booking_validates_slot(manager, org, customer, tech):
    one_time = Enrollment.objects.create(
        organization=org, customer=customer, segment=Segment.ONE_TIME, assigned_to=tech
    )
    with pytest.raises(DomainError):
        services.book_one_time_service(
            manager, one_time, datetime(2027, 2, 5, 12, tzinfo=IST), datetime(2027, 2, 5, 10, tzinfo=IST), "x"
        )


# --- tenancy -------------------------------------------------------------------


def test_manager_cannot_touch_other_org(other_org, amc_enrollment):
    from tests.conftest import make_user

    outsider = make_user(other_org, "outsider", "manager")
    with pytest.raises(PermissionDenied):
        services.start_amc(outsider, amc_enrollment, START, 4_000_00)
