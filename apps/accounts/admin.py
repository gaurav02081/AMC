from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Organization, User


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "is_active", "whatsapp_enabled"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(User)
class AppUserAdmin(UserAdmin):
    list_display = ["username", "first_name", "organization", "role", "mobile", "is_active"]
    list_filter = ["organization", "role", "is_active"]
    fieldsets = UserAdmin.fieldsets + (("AMCFlow", {"fields": ("organization", "role", "mobile")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("AMCFlow", {"fields": ("organization", "role", "mobile")}),)
