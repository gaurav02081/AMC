# AMCFlow

AMC and service management for service businesses (RO, AC, solar, lifts…):
customers, yearly AMCs with scheduled services, extra and one-time visits,
renewals, and **WhatsApp reminders** so no service or renewal is missed.

Multi-tenant from day one: each business is an `Organization` and never sees another's data.

## Quick start (local)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python manage.py migrate
python manage.py seed_demo          # demo business + users (password: demo12345)
python manage.py runserver
```

- Admin panel: http://localhost:8000/admin/ (user `admin`)
- API: http://localhost:8000/api/v1/ (browsable; log in via /api-auth/login/)
- Reminders: `python manage.py send_reminders` (add `--date 2027-04-08` to simulate a day)

Run checks: `pytest && ruff check . && ruff format --check .`

## Docker

```bash
cp .env.example .env
docker compose up --build
```

Starts PostgreSQL, the web app, and a `scheduler` that runs the reminder job hourly.

## How it works

```
Organization (tenant, scheduling rules)
 └─ User (admin | manager | service)
 └─ Customer ─ Product
     └─ Enrollment (one segment: AMC with System | AMC | One-Time)
         └─ AMCYear (year 1, 2, … ; renewal_count = year − 1)
             └─ ServiceTask (included 1..4 | extra | one-time)
 └─ ReminderLog (one row per WhatsApp message, dedupe_key unique)
```

| Rule (PRD) | Where |
|---|---|
| Starting an AMC creates service 1 of 4 | `services.start_amc` |
| Closing (or cancelling) service n creates n+1 | `services.complete_service`, `cancel_task` |
| Due dates = AMC start + 3, 6, 9, 12 months (late visits don't shift them) | `services.included_due_date` |
| Visible in field list 15 days before due | `services.task_list_for_user` |
| Upcoming / Due / Overdue are **computed**, never stored | `ServiceTask.display_status` |
| Extra services need an amount and don't count | `services.add_extra_service` |
| Renew 30 days before end or after the last service | `services.can_renew`, `renew_amc` |
| Service users see only their own tasks | `services.visible_tasks` |

All business rules live in `apps/servicing/services.py`. Views, admin and jobs call them, so the
rules and permission checks run the same way everywhere.

Conventions: money in **integer paise** (`fee_paise = 350000` is ₹3,500); dates in `Asia/Kolkata`.

## WhatsApp setup (Meta WhatsApp Business Cloud API)

1. Create a Meta Business account and a WhatsApp Business app; add and verify a phone number.
2. In WhatsApp Manager, create these **Utility** templates and wait for approval:

   | Name | Body |
   |---|---|
   | `service_reminder` | Hi {{1}}, your {{2}} with {{3}} is due on {{4}}. Our technician will contact you. |
   | `amc_renewal_due` | Hi {{1}}, your AMC with {{2}} ends on {{3}}. Reply to renew and keep your free services. |
   | `staff_daily_tasks` | Good morning {{1}}. You have {{2}} services due and {{3}} overdue. Open the app for details. |

3. Set `WHATSAPP_PROVIDER=meta`, `WHATSAPP_META_TOKEN` (a permanent system-user token) and
   `WHATSAPP_META_PHONE_NUMBER_ID` in `.env`.
4. Turn on `whatsapp_enabled` for the organization in the admin.

Reminders go out only to customers with `whatsapp_opt_in`. Failed sends are retried on the next run,
and invalid numbers are marked `skipped`. Every message is visible in Admin → Reminder logs.

## API overview

| Method | Path | Who |
|---|---|---|
| CRUD | `/api/v1/customers/` (`?q=` search; `warnings` on duplicate mobile) | read: all · write: manager |
| CRUD | `/api/v1/products/`, `/api/v1/enrollments/` | read: all · write: manager |
| POST | `/api/v1/enrollments/{id}/start-amc/` `{start_date, fee_paise}` | manager |
| POST | `/api/v1/enrollments/{id}/renew/` `{start_date, fee_paise}` | manager |
| POST | `/api/v1/enrollments/{id}/extra-service/` `{due_date, amount_billed_paise}` | manager |
| POST | `/api/v1/enrollments/{id}/book-one-time/` `{slot_start, slot_end, description}` | manager |
| GET | `/api/v1/tasks/` `?status=due\|overdue\|upcoming&segment=&assigned_to=` | scoped |
| GET | `/api/v1/tasks/my-list/` grouped overdue / in progress / due | scoped |
| POST | `/api/v1/tasks/{id}/start/`, `complete/` `{amount_collected_paise}` | assignee or manager |
| POST | `/api/v1/tasks/{id}/reschedule/`, `cancel/` `{reason}` | manager |

## Roadmap

- [x] Scheduling engine, renewals, extra and one-time services
- [x] WhatsApp reminders (customer + staff), idempotent job
- [x] Multi-tenant API, role permissions, tests for PRD acceptance criteria
- [ ] Payments ledger: charges, part payments, instalments, pending dues
- [ ] Process Master: versioned form builder; field forms with photo and signature
- [ ] Mobile-friendly web screens for managers and the field team
- [ ] Dashboards (revenue by month and segment, product sales, pending dues)
- [ ] Customer history PDF, quotations, Excel import, webhooks for ERP integration
- [ ] Token auth (JWT) for mobile and ERP clients, audit log
