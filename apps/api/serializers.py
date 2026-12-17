from django.utils import timezone
from rest_framework import serializers

from apps.accounts.models import User
from apps.customers.models import Customer, Product
from apps.servicing.models import AMCYear, Enrollment, Segment, ServiceTask


class OrgScopedPrimaryKeyField(serializers.PrimaryKeyRelatedField):
    """A FK field that only accepts objects from the caller's organization."""

    def get_queryset(self):
        request = self.context["request"]
        return super().get_queryset().filter(organization_id=request.user.organization_id)


class UserSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "first_name", "last_name", "role", "mobile"]


class ProductSerializer(serializers.ModelSerializer):
    customer = OrgScopedPrimaryKeyField(queryset=Customer.objects.all())

    class Meta:
        model = Product
        fields = ["id", "customer", "name", "model", "serial_number", "installation_date"]


class CustomerSerializer(serializers.ModelSerializer):
    products = ProductSerializer(many=True, read_only=True)
    warnings = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = [
            "id",
            "code",
            "name",
            "mobile",
            "alternate_mobile",
            "email",
            "address",
            "city",
            "pincode",
            "whatsapp_opt_in",
            "products",
            "warnings",
        ]

    def validate_code(self, value):
        org_id = self.context["request"].user.organization_id
        qs = Customer.objects.filter(organization_id=org_id, code=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A customer with this ID already exists.")
        return value

    def get_warnings(self, obj):
        dupes = Customer.duplicates_for_mobile(obj.organization, obj.mobile, exclude_pk=obj.pk)
        if not dupes.exists():
            return []
        names = ", ".join(f"{c.name} ({c.code})" for c in dupes[:5])
        return [f"Mobile number also used by: {names}"]


class AMCYearSerializer(serializers.ModelSerializer):
    renewal_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = AMCYear
        fields = ["id", "year_number", "renewal_count", "start_date", "end_date", "fee_paise"]


class EnrollmentSerializer(serializers.ModelSerializer):
    customer = OrgScopedPrimaryKeyField(queryset=Customer.objects.all())
    product = OrgScopedPrimaryKeyField(queryset=Product.objects.all(), required=False, allow_null=True)
    assigned_to = OrgScopedPrimaryKeyField(queryset=User.objects.filter(is_active=True))
    amc_years = AMCYearSerializer(many=True, read_only=True)

    class Meta:
        model = Enrollment
        fields = [
            "id",
            "customer",
            "segment",
            "product",
            "assigned_to",
            "product_amount_paise",
            "product_sale_date",
            "is_active",
            "amc_years",
        ]

    def validate(self, attrs):
        segment = attrs.get("segment", getattr(self.instance, "segment", None))
        product = attrs.get("product", getattr(self.instance, "product", None))
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        if segment in {Segment.AMC_WITH_SYSTEM, Segment.AMC} and product is None:
            raise serializers.ValidationError({"product": "Product information is required for AMC segments."})
        if (
            segment == Segment.AMC_WITH_SYSTEM
            and attrs.get("product_amount_paise") is None
            and not (self.instance and self.instance.product_amount_paise is not None)
        ):
            raise serializers.ValidationError({"product_amount_paise": "Required for AMC with System."})
        if product is not None and customer is not None and product.customer_id != customer.pk:
            raise serializers.ValidationError({"product": "Product belongs to another customer."})
        return attrs


class ServiceTaskSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="enrollment.customer.name", read_only=True)
    segment = serializers.CharField(source="enrollment.segment", read_only=True)
    status = serializers.SerializerMethodField()
    assigned_to = UserSummarySerializer(read_only=True)

    class Meta:
        model = ServiceTask
        fields = [
            "id",
            "enrollment",
            "amc_year",
            "customer_name",
            "segment",
            "kind",
            "sequence",
            "description",
            "due_date",
            "slot_start",
            "slot_end",
            "assigned_to",
            "state",
            "status",
            "started_at",
            "completed_at",
            "cancelled_reason",
            "amount_billed_paise",
            "amount_collected_paise",
        ]
        read_only_fields = fields

    def get_status(self, obj):
        org = self.context["request"].user.organization
        return obj.display_status(timezone.localdate(), org.visible_days_before_due)


# --- action payloads ----------------------------------------------------------


class StartAMCSerializer(serializers.Serializer):
    start_date = serializers.DateField()
    fee_paise = serializers.IntegerField(min_value=1)


class ExtraServiceSerializer(serializers.Serializer):
    due_date = serializers.DateField()
    amount_billed_paise = serializers.IntegerField(min_value=1)
    description = serializers.CharField(required=False, allow_blank=True, default="")


class BookOneTimeSerializer(serializers.Serializer):
    slot_start = serializers.DateTimeField()
    slot_end = serializers.DateTimeField()
    description = serializers.CharField()
    amount_billed_paise = serializers.IntegerField(min_value=0, required=False, allow_null=True)


class CompleteTaskSerializer(serializers.Serializer):
    amount_collected_paise = serializers.IntegerField(min_value=0, default=0)


class RescheduleSerializer(serializers.Serializer):
    due_date = serializers.DateField()


class CancelSerializer(serializers.Serializer):
    reason = serializers.CharField()
