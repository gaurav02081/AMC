from django.db.models import Q
from django.utils import timezone
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.customers.models import Customer, Product
from apps.servicing import services
from apps.servicing.models import Enrollment

from . import serializers as s
from .permissions import BelongsToOrganization, ManagerWriteOrReadOnly


class TenantScopedMixin:
    """The single place where tenant isolation is applied to API querysets."""

    permission_classes = [BelongsToOrganization, ManagerWriteOrReadOnly]

    def get_queryset(self):
        return super().get_queryset().filter(organization_id=self.request.user.organization_id)

    def perform_create(self, serializer):
        serializer.save(organization_id=self.request.user.organization_id)


class CustomerViewSet(TenantScopedMixin, viewsets.ModelViewSet):
    queryset = Customer.objects.prefetch_related("products")
    serializer_class = s.CustomerSerializer
    search_fields = ["name", "mobile", "code"]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not user.is_manager_or_admin:
            qs = qs.filter(Q(enrollments__assigned_to=user) | Q(enrollments__tasks__assigned_to=user)).distinct()
        q = self.request.query_params.get("q")
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(mobile__icontains=q) | Q(code__icontains=q))
        return qs


class ProductViewSet(TenantScopedMixin, viewsets.ModelViewSet):
    queryset = Product.objects.select_related("customer")
    serializer_class = s.ProductSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if not user.is_manager_or_admin:
            qs = qs.filter(customer__enrollments__assigned_to=user).distinct()
        return qs


class EnrollmentViewSet(TenantScopedMixin, viewsets.ModelViewSet):
    queryset = Enrollment.objects.select_related("customer", "product", "assigned_to").prefetch_related("amc_years")
    serializer_class = s.EnrollmentSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        if not self.request.user.is_manager_or_admin:
            qs = qs.filter(assigned_to=self.request.user)
        return qs

    def _payload(self, serializer_class):
        ser = serializer_class(data=self.request.data)
        ser.is_valid(raise_exception=True)
        return ser.validated_data

    @action(detail=True, methods=["post"], url_path="start-amc")
    def start_amc(self, request, pk=None):
        data = self._payload(s.StartAMCSerializer)
        amc_year = services.start_amc(request.user, self.get_object(), data["start_date"], data["fee_paise"])
        return Response(s.AMCYearSerializer(amc_year).data, status=201)

    @action(detail=True, methods=["post"])
    def renew(self, request, pk=None):
        data = self._payload(s.StartAMCSerializer)
        amc_year = services.renew_amc(request.user, self.get_object(), data["start_date"], data["fee_paise"])
        return Response(s.AMCYearSerializer(amc_year).data, status=201)

    @action(detail=True, methods=["post"], url_path="extra-service")
    def extra_service(self, request, pk=None):
        data = self._payload(s.ExtraServiceSerializer)
        enrollment = self.get_object()
        amc_year = enrollment.current_amc_year
        if amc_year is None:
            raise services.DomainError("No active AMC on this enrollment.")
        task = services.add_extra_service(request.user, amc_year, **data)
        return Response(s.ServiceTaskSerializer(task, context={"request": request}).data, status=201)

    @action(detail=True, methods=["post"], url_path="book-one-time")
    def book_one_time(self, request, pk=None):
        data = self._payload(s.BookOneTimeSerializer)
        task = services.book_one_time_service(request.user, self.get_object(), **data)
        return Response(s.ServiceTaskSerializer(task, context={"request": request}).data, status=201)


class ServiceTaskViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Tasks are created by business actions (start AMC, close a service...), never directly."""

    serializer_class = s.ServiceTaskSerializer
    permission_classes = [BelongsToOrganization]

    def get_queryset(self):
        user = self.request.user
        qs = services.visible_tasks(user)
        params = self.request.query_params
        if status := params.get("status"):
            qs = services.filter_by_status(qs, status, timezone.localdate(), user.organization.visible_days_before_due)
        if segment := params.get("segment"):
            qs = qs.filter(enrollment__segment=segment)
        if assigned_to := params.get("assigned_to"):
            qs = qs.filter(assigned_to_id=assigned_to)
        if customer := params.get("customer"):
            qs = qs.filter(enrollment__customer_id=customer)
        return qs

    @action(detail=False, methods=["get"], url_path="my-list")
    def my_list(self, request):
        """Field team view, grouped into overdue / due / in progress (PRD: user-wise task view)."""
        org = request.user.organization
        today = timezone.localdate()
        groups = {"overdue": [], "in_progress": [], "due": []}
        for task in services.task_list_for_user(request.user, today):
            groups[task.display_status(today, org.visible_days_before_due)].append(task)
        ctx = {"request": request}
        return Response({k: s.ServiceTaskSerializer(v, many=True, context=ctx).data for k, v in groups.items()})

    def _payload(self, serializer_class):
        ser = serializer_class(data=self.request.data)
        ser.is_valid(raise_exception=True)
        return ser.validated_data

    def _task_response(self, task, next_task=None):
        ctx = {"request": self.request}
        body = s.ServiceTaskSerializer(task, context=ctx).data
        if next_task is not None:
            body["next_task"] = s.ServiceTaskSerializer(next_task, context=ctx).data
        return Response(body)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        return self._task_response(services.start_visit(request.user, self.get_object()))

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        data = self._payload(s.CompleteTaskSerializer)
        task, next_task = services.complete_service(request.user, self.get_object(), **data)
        return self._task_response(task, next_task)

    @action(detail=True, methods=["post"])
    def reschedule(self, request, pk=None):
        data = self._payload(s.RescheduleSerializer)
        return self._task_response(services.reschedule(request.user, self.get_object(), data["due_date"]))

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        data = self._payload(s.CancelSerializer)
        task, next_task = services.cancel_task(request.user, self.get_object(), data["reason"])
        return self._task_response(task, next_task)
