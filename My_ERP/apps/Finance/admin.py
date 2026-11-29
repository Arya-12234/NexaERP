from django.contrib import admin

# Register your models here.
from django.contrib import admin
from .models import Account, JournalEntry, JournalLine


class JournalLineInline(admin.TabularInline):
    model  = JournalLine
    extra  = 2
    fields = ['account', 'description', 'debit', 'credit']

    def _posted_or_void(self, entry):
        return entry is not None and entry.status in (
            JournalEntry.Status.POSTED,
            JournalEntry.Status.VOID,
        )

    def has_add_permission(self, request, obj=None):
        if self._posted_or_void(obj):
            return False
        return super().has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if self._posted_or_void(obj):
            return False
        return super().has_delete_permission(request, obj)

    def get_readonly_fields(self, request, obj=None):
        if obj is not None and self._posted_or_void(obj.entry):
            return ['account', 'description', 'debit', 'credit']
        return []


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display  = ['code', 'name', 'account_type', 'is_active']
    list_filter   = ['account_type', 'is_active']
    search_fields = ['code', 'name']
    ordering      = ['code']


@admin.register(JournalEntry)
class JournalEntryAdmin(admin.ModelAdmin):
    list_display  = ['reference', 'date', 'description', 'source', 'status', 'created_at']
    list_filter   = ['status', 'source']
    search_fields = ['reference', 'description']
    ordering      = ['-date']
    inlines       = [JournalLineInline]
    readonly_fields = ['reference', 'created_at', 'posted_at', 'reverses']

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None and obj.status in (
            JournalEntry.Status.POSTED,
            JournalEntry.Status.VOID,
        ):
            fields.append('status')
        return fields