# Append-only lifecycle audit. Do not apply this to erp_db until a later,
# explicit migrate is approved. The test database applies it on its own.
#
# Reverse drops this table only. It does not change auth.User, onboarding,
# invitations, groups, or permissions.

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('Users', '0003_account_onboarding'),
    ]

    operations = [
        migrations.CreateModel(
            name='AccountLifecycleEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(choices=[('suspend', 'suspend'), ('reactivate', 'reactivate'), ('return_to_approval', 'return_to_approval')], max_length=32)),
                ('succeeded', models.BooleanField()),
                ('reason', models.CharField(max_length=32)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='account_lifecycle_events', to=settings.AUTH_USER_MODEL)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='performed_account_lifecycle_events', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'indexes': [models.Index(fields=['account', 'created_at'], name='users_lifecycle_account_time')],
            },
        ),
    ]
