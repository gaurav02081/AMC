from datetime import date

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Organization, User
from apps.customers.models import Customer, Product
from apps.notifications.providers import ConsoleProvider
from apps.servicing.models import Enrollment, Segment


@pytest.fixture(autouse=True)
def _clear_console_outbox():
    ConsoleProvider.sent.clear()
    yield
    ConsoleProvider.sent.clear()


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Aqua RO Services", slug="aqua", whatsapp_enabled=True)


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Cool Air", slug="coolair", whatsapp_enabled=True)


def make_user(org, username, role, mobile=""):
    return User.objects.create_user(
        username=username, password="pass12345", organization=org, role=role, mobile=mobile, first_name=username
    )


@pytest.fixture
def manager(org):
    return make_user(org, "manager", User.Role.MANAGER)


@pytest.fixture
def tech(org):
    return make_user(org, "ravi", User.Role.SERVICE, mobile="9876500001")


@pytest.fixture
def tech2(org):
    return make_user(org, "amit", User.Role.SERVICE, mobile="9876500002")


@pytest.fixture
def customer(org):
    return Customer.objects.create(organization=org, code="C001", name="Sharma", mobile="9811122233")


@pytest.fixture
def product(org, customer):
    return Product.objects.create(organization=org, customer=customer, name="RO Purifier", model="X5")


@pytest.fixture
def amc_enrollment(org, customer, product, tech):
    return Enrollment.objects.create(
        organization=org,
        customer=customer,
        segment=Segment.AMC_WITH_SYSTEM,
        product=product,
        product_amount_paise=15_000_00,
        product_sale_date=date(2027, 1, 1),
        assigned_to=tech,
    )


@pytest.fixture
def api():
    return APIClient()
