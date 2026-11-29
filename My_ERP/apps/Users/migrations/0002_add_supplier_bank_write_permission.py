from django.db import migrations

PERMISSION_NAME_PREFIX = "NexaERP users.0001:"
SUPPLIER_BANK_WRITE_CODENAME = "change_supplier_bank"


def add_supplier_bank_write_permission(apps, schema_editor):
    """Create Purchase.change_supplier_bank only. Leave an existing row unchanged."""
    ContentType = apps.get_model("contenttypes", "ContentType")
    using = schema_editor.connection.alias if schema_editor is not None else "default"
    try:
        content_type = ContentType.objects.using(using).get(app_label="Purchase", model="supplier")
    except ContentType.DoesNotExist as exc:
        raise LookupError(
            "Cannot seed Purchase.change_supplier_bank: no ContentType for "
            "app_label='Purchase', model='supplier'."
        ) from exc
    Permission = apps.get_model("auth", "Permission")
    Permission.objects.using(using).get_or_create(
        content_type=content_type,
        codename=SUPPLIER_BANK_WRITE_CODENAME,
        defaults={"name": f"{PERMISSION_NAME_PREFIX}{SUPPLIER_BANK_WRITE_CODENAME}"},
    )


class Migration(migrations.Migration):

    dependencies = [
        ("Users", "0001_seed_custom_permissions"),
    ]

    operations = [
        migrations.RunPython(add_supplier_bank_write_permission, migrations.RunPython.noop),
    ]
