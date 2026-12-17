"""Create a demo organization with users, customers and live AMCs.

    python manage.py seed_demo

Users created (password: demo12345): admin, manager, ravi, amit
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Organization, User
from apps.customers.models import Customer, Product
from apps.servicing import services
from apps.servicing.models import Enrollment, Segment

PASSWORD = "demo12345"


class Command(BaseCommand):
    help = "Seed a demo RO-service business (safe to run once on an empty database)."

    @transaction.atomic
    def handle(self, *args, **options):
        if Organization.objects.filter(slug="demo-ro").exists():
            self.stdout.write("Demo data already exists.")
            return

        org = Organization.objects.create(name="Demo RO Services", slug="demo-ro", whatsapp_enabled=True)

        def user(username, role, mobile="", **extra):
            u = User(username=username, organization=org, role=role, mobile=mobile, first_name=username.title())
            u.set_password(PASSWORD)
            for k, v in extra.items():
                setattr(u, k, v)
            u.save()
            return u

        user("admin", User.Role.ADMIN, is_staff=True, is_superuser=True)
        manager = user("manager", User.Role.MANAGER, is_staff=True)
        techs = [user("ravi", User.Role.SERVICE, "9876500001"), user("amit", User.Role.SERVICE, "9876500002")]

        today = timezone.localdate()
        # AMC start dates chosen so services land in every status bucket.
        starts = [today - timedelta(days=d) for d in (100, 85, 60, 20, 340)]
        names = ["Sharma", "Verma", "Iyer", "Khan", "Das"]

        for i, (name, start) in enumerate(zip(names, starts, strict=True), start=1):
            customer = Customer.objects.create(
                organization=org, code=f"C{i:03}", name=name, mobile=f"98111000{i:02}", city="Kolkata"
            )
            product = Product.objects.create(
                organization=org, customer=customer, name="RO Purifier", model="AquaPro X5", serial_number=f"SN{i:05}"
            )
            with_system = i % 2 == 1
            enrollment = Enrollment.objects.create(
                organization=org,
                customer=customer,
                segment=Segment.AMC_WITH_SYSTEM if with_system else Segment.AMC,
                product=product,
                product_amount_paise=15_000_00 if with_system else None,
                product_sale_date=start if with_system else None,
                assigned_to=techs[i % 2],
            )
            services.start_amc(manager, enrollment, start, 3_500_00)

        self.stdout.write(self.style.SUCCESS(f"Demo data created. Log in at /admin/ (password: {PASSWORD})."))
