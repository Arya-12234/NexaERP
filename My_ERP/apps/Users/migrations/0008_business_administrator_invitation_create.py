# Invitation creation for the business administrator group.
# Do not apply this to erp_db until a later, explicit migrate is approved.
#
# Forward updates only that group's permissions through the existing installer.
# Reverse removes only Users.add_accountinvitation from the group. It does not
# delete the group, its members, invitations, users, or other permissions.

from django.db import migrations


def grant_invitation_creation(apps, schema_editor):
    from apps.Users.business_admin import install_business_administrator_group

    install_business_administrator_group()


def remove_invitation_creation(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    using = schema_editor.connection.alias if schema_editor is not None else "default"
    group = Group.objects.using(using).filter(name="business_administrator").first()
    if group is None:
        return
    permission = (
        Permission.objects.using(using)
        .filter(
            content_type__app_label="Users",
            content_type__model="accountinvitation",
            codename="add_accountinvitation",
        )
        .first()
    )
    if permission is not None:
        group.permissions.remove(permission)


class Migration(migrations.Migration):

    dependencies = [
        ("Users", "0007_business_administrator"),
    ]

    operations = [
        migrations.RunPython(grant_invitation_creation, remove_invitation_creation),
    ]
