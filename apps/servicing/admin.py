from django.contrib import admin

from .models import AMCYear, Enrollment, ServiceTask


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ["customer", "segment", "assigned_to", "is_active", "organization"]
    list_filter = ["organization", "segment", "is_active"]


@admin.register(AMCYear)
class AMCYearAdmin(admin.ModelAdmin):
    list_display = ["enrollment", "year_number", "start_date", "end_date", "fee_paise"]
    readonly_fields = [f.name for f in AMCYear._meta.fields]  # change via services only


@admin.register(ServiceTask)
class ServiceTaskAdmin(admin.ModelAdmin):
    list_display = ["enrollment", "kind", "sequence", "due_date", "state", "assigned_to"]
    list_filter = ["organization", "state", "kind"]
    date_hierarchy = "due_date"
    readonly_fields = [f.name for f in ServiceTask._meta.fields]  # change via services only
