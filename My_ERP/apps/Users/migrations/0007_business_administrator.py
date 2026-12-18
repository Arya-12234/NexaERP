# Business administrator group. Do not apply this to erp_db until a later,
# explicit migrate is approved.
#
# The group is not one of the six operational roles. Reverse deletes only
# this group. It does not change those roles, permission rows, or users.

from django.db import migrations


def install_business_administrator(apps, schema_editor):
    from apps.Users.business_admin import install_business_administrator_group

    install_business_administrator_group()


def remove_business_administrator(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    using = schema_editor.connection.alias if schema_editor is not None else "default"
    Group.objects.using(using).filter(name="business_administrator").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("Users", "0006_session_policy"),
    ]

    operations = [
        migrations.RunPython(install_business_administrator, remove_business_administrator),
    ]
