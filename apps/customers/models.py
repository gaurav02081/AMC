from django.db import models

from apps.accounts.models import TenantModel


class Customer(TenantModel):
    """Created once; can hold several segments via Enrollment."""

    code = models.CharField(max_length=30, help_text="Customer ID shown to users")
    name = models.CharField(max_length=200)
    mobile = models.CharField(max_length=20, db_index=True)
    alternate_mobile = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    pincode = models.CharField(max_length=10, blank=True)
    whatsapp_opt_in = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["organization", "code"], name="uniq_customer_code_per_org")]
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"

    @classmethod
    def duplicates_for_mobile(cls, organization, mobile: str, exclude_pk=None):
        """PRD: an existing mobile number raises a warning, not a hard block."""
        qs = cls.objects.filter(organization=organization, mobile=mobile)
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        return qs


class Product(TenantModel):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="products")
    name = models.CharField(max_length=200)
    model = models.CharField(max_length=100, blank=True)
    serial_number = models.CharField(max_length=100, blank=True)
    installation_date = models.DateField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.name} {self.model}".strip()
