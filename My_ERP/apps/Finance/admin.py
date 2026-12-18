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

    def _entry_for(self, obj):
        if obj is None:
            return None
        if isinstance(obj, JournalEntry):
            return obj
        return getattr(obj, 'entry', None)

    def get_readonly_fields(self, request, obj=None):
        # Django passes the parent journal. Tests may pass an individual line.
        if self._posted_or_void(self._entry_for(obj)):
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
            for name in ('status', 'date', 'description', 'source', 'notes', 'created_by'):
                if name not in fields:
                    fields.append(name)
        return fields

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.status in (
            JournalEntry.Status.POSTED,
            JournalEntry.Status.VOID,
        ):
            return False
        return super().has_delete_permission(request, obj)