from django.contrib import admin

from .models import ReminderLog


@admin.register(ReminderLog)
class ReminderLogAdmin(admin.ModelAdmin):
    list_display = ["created_at", "kind", "to_number", "status", "attempts", "organization"]
    list_filter = ["organization", "kind", "status"]
    search_fields = ["to_number", "dedupe_key"]
    readonly_fields = [f.name for f in ReminderLog._meta.fields]
