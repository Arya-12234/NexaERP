from django.contrib import admin
from django import forms

from .models import (
    Supplier, PurchaseRequisition, RequisitionLine,
    PurchaseBudget, GoodsReceivedNote, GRNLine, SupplierRating,
)
from .serializers import SUPPLIER_RESTRICTED_FIELDS, supplier_can_change_bank, supplier_can_view_bank


class SupplierAdminForm(forms.ModelForm):
    """Write-only users can submit new bank/tax values without seeing the stored ones."""

    mask_sensitive = False

    class Meta:
        model = Supplier
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.mask_sensitive and getattr(self.instance, "pk", None):
            self._original_sensitive = {
                name: getattr(self.instance, name) for name in SUPPLIER_RESTRICTED_FIELDS
            }
            for name in SUPPLIER_RESTRICTED_FIELDS:
                if name in self.fields:
                    self.initial[name] = ""
                    self.fields[name].required = False

    def save(self, commit=True):
        obj = super().save(commit=False)
        original = getattr(self, "_original_sensitive", None)
        if original:
            for name, stored in original.items():
                if self.cleaned_data.get(name) in (None, ""):
                    setattr(obj, name, stored)
        if commit:
            obj.save()
            self.save_m2m()
        return obj


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    form = SupplierAdminForm
    list_display  = ['supplier_number', 'name', 'supplier_type', 'status',
                     'city', 'total_spend', 'average_rating', 'on_time_delivery_pct']
    list_filter   = ['status', 'supplier_type']
    search_fields = ['supplier_number', 'name', 'email']
    readonly_fields = ['supplier_number', 'total_orders', 'total_spend',
                       'average_rating', 'on_time_delivery_pct', 'created_at', 'updated_at']

    def get_list_display(self, request):
        return [name for name in super().get_list_display(request) if name not in SUPPLIER_RESTRICTED_FIELDS]

    def get_search_fields(self, request):
        fields = ['supplier_number', 'name', 'email']
        if supplier_can_view_bank(request.user):
            fields.append('kra_pin')
        return fields

    def get_exclude(self, request, obj=None):
        exclude = list(super().get_exclude(request, obj) or [])
        if not supplier_can_view_bank(request.user) and not supplier_can_change_bank(request.user):
            exclude.extend(name for name in SUPPLIER_RESTRICTED_FIELDS if name not in exclude)
        return exclude

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if supplier_can_view_bank(request.user) and not supplier_can_change_bank(request.user):
            readonly.extend(name for name in SUPPLIER_RESTRICTED_FIELDS if name not in readonly)
        return readonly

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        mask = supplier_can_change_bank(request.user) and not supplier_can_view_bank(request.user)
        return type(form.__name__, (form,), {"mask_sensitive": mask})

    def save_model(self, request, obj, form, change):
        if not supplier_can_change_bank(request.user):
            if change and obj.pk:
                stored = Supplier.objects.get(pk=obj.pk)
                for name in SUPPLIER_RESTRICTED_FIELDS:
                    setattr(obj, name, getattr(stored, name))
            else:
                for name in SUPPLIER_RESTRICTED_FIELDS:
                    setattr(obj, name, "")
        super().save_model(request, obj, form, change)


class RequisitionLineInline(admin.TabularInline):
    model  = RequisitionLine
    extra  = 1
    fields = ['product', 'description', 'quantity', 'unit_of_measure', 'estimated_price']


@admin.register(PurchaseRequisition)
class PurchaseRequisitionAdmin(admin.ModelAdmin):
    list_display  = ['pr_number', 'title', 'department', 'requested_by',
                     'priority', 'status', 'total_amount', 'date_required']
    list_filter   = ['status', 'priority', 'department']
    search_fields = ['pr_number', 'title', 'requested_by']
    readonly_fields = ['pr_number', 'subtotal', 'total_amount',
                       'created_at', 'submitted_at', 'approved_at']
    inlines       = [RequisitionLineInline]


@admin.register(PurchaseBudget)
class PurchaseBudgetAdmin(admin.ModelAdmin):
    list_display  = ['department', 'category', 'period', 'year', 'month',
                     'budget_amount', 'spent_amount']
    list_filter   = ['period', 'year', 'department']


class GRNLineInline(admin.TabularInline):
    model  = GRNLine
    extra  = 1
    fields = ['product', 'description', 'quantity_ordered',
              'quantity_received', 'unit_cost', 'condition']


@admin.register(GoodsReceivedNote)
class GRNAdmin(admin.ModelAdmin):
    list_display  = ['grn_number', 'supplier', 'warehouse', 'received_date',
                     'po_reference', 'status', 'total_items', 'total_value']
    list_filter   = ['status', 'warehouse']
    search_fields = ['grn_number', 'supplier__name', 'po_reference']
    readonly_fields = ['grn_number', 'total_items', 'total_value', 'created_at']
    inlines       = [GRNLineInline]


@admin.register(SupplierRating)
class SupplierRatingAdmin(admin.ModelAdmin):
    list_display  = ['supplier', 'date', 'overall_rating', 'on_time_delivery',
                     'quality_rating', 'delivery_rating']
    list_filter   = ['on_time_delivery']
    search_fields = ['supplier__name', 'po_reference']
    readonly_fields = ['overall_rating', 'created_at']