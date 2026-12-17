from datetime import date

import time_machine

from apps.customers.models import Customer
from apps.servicing import services
from tests.conftest import make_user


def test_requires_login(api, db):
    assert api.get("/api/v1/tasks/").status_code == 403


def test_full_amc_flow_over_api(api, manager, tech, customer, product):
    api.force_authenticate(manager)
    enr = api.post(
        "/api/v1/enrollments/",
        {
            "customer": customer.pk,
            "segment": "amc_with_system",
            "product": product.pk,
            "assigned_to": tech.pk,
            "product_amount_paise": 1500000,
            "product_sale_date": "2027-01-10",
        },
        format="json",
    )
    assert enr.status_code == 201, enr.data

    res = api.post(
        f"/api/v1/enrollments/{enr.data['id']}/start-amc/",
        {"start_date": "2027-01-10", "fee_paise": 400000},
        format="json",
    )
    assert res.status_code == 201
    assert res.data["renewal_count"] == 0

    api.force_authenticate(tech)
    with time_machine.travel(date(2027, 3, 30)):
        my = api.get("/api/v1/tasks/my-list/").data
        assert len(my["due"]) == 1
        task_id = my["due"][0]["id"]
        assert api.post(f"/api/v1/tasks/{task_id}/start/").data["status"] == "in_progress"
        done = api.post(f"/api/v1/tasks/{task_id}/complete/", {"amount_collected_paise": 0}, format="json")
    assert done.status_code == 200
    assert done.data["state"] == "completed"
    assert done.data["next_task"]["sequence"] == 2


def test_business_rule_error_returns_400(api, manager, amc_enrollment):
    api.force_authenticate(manager)
    url = f"/api/v1/enrollments/{amc_enrollment.pk}/start-amc/"
    api.post(url, {"start_date": "2027-01-10", "fee_paise": 400000}, format="json")
    res = api.post(url, {"start_date": "2027-01-10", "fee_paise": 400000}, format="json")
    assert res.status_code == 400
    assert "already started" in res.data["detail"]


def test_service_user_cannot_create_customer(api, tech):
    api.force_authenticate(tech)
    res = api.post("/api/v1/customers/", {"code": "X", "name": "X", "mobile": "9000000000"}, format="json")
    assert res.status_code == 403


def test_service_user_cannot_see_other_users_task(api, manager, tech2, amc_enrollment):
    amc_year = services.start_amc(manager, amc_enrollment, date(2027, 1, 10), 400000)
    task = amc_year.tasks.first()
    api.force_authenticate(tech2)
    assert api.get("/api/v1/tasks/").data["count"] == 0
    assert api.get(f"/api/v1/tasks/{task.pk}/").status_code == 404
    assert api.post(f"/api/v1/tasks/{task.pk}/complete/").status_code == 404


def test_tenant_isolation(api, other_org, customer, amc_enrollment, manager):
    services.start_amc(manager, amc_enrollment, date(2027, 1, 10), 400000)
    outsider = make_user(other_org, "boss2", "admin")
    api.force_authenticate(outsider)
    assert api.get("/api/v1/customers/").data["count"] == 0
    assert api.get("/api/v1/tasks/").data["count"] == 0
    assert api.get(f"/api/v1/customers/{customer.pk}/").status_code == 404
    # cannot attach another tenant's customer to own enrollment
    res = api.post(
        "/api/v1/enrollments/",
        {"customer": customer.pk, "segment": "one_time", "assigned_to": outsider.pk},
        format="json",
    )
    assert res.status_code == 400 and "customer" in res.data


def test_duplicate_mobile_warns_but_allows(api, manager, customer):
    api.force_authenticate(manager)
    res = api.post(
        "/api/v1/customers/", {"code": "C002", "name": "Sharma Jr", "mobile": customer.mobile}, format="json"
    )
    assert res.status_code == 201
    assert "Sharma (C001)" in res.data["warnings"][0]
    assert Customer.objects.count() == 2


def test_status_filter(api, manager, amc_enrollment):
    services.start_amc(manager, amc_enrollment, date(2027, 1, 10), 400000)
    api.force_authenticate(manager)
    with time_machine.travel(date(2027, 4, 20)):
        assert api.get("/api/v1/tasks/?status=overdue").data["count"] == 1
        assert api.get("/api/v1/tasks/?status=due").data["count"] == 0
