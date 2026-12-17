from django.contrib import admin

from .models import Customer, Product


class ProductInline(admin.TabularInline):
    model = Product
    extra = 0
    exclude = ["organization"]


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "mobile", "city", "organization"]
    list_filter = ["organization", "city"]
    search_fields = ["code", "name", "mobile"]
    inlines = [ProductInline]

    def save_formset(self, request, form, formset, change):
        for obj in formset.save(commit=False):
            obj.organization = form.instance.organization
            obj.save()
        formset.save_m2m()
