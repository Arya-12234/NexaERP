# Account onboarding tables. Do not apply this to erp_db until a later,
# explicit migrate is approved. The test database applies it on its own.
#
# Reverse drops the invitation and onboarding tables. It does not change
# auth.User, permissions, or groups.

import apps.Users.models
import django.db.models.deletion
import django.db.models.functions.text
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('Users', '0002_add_supplier_bank_write_permission'),
    ]

    operations = [
        migrations.CreateModel(
            name='UserOnboarding',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('state', models.CharField(choices=[('pending_email_verification', 'Pending email verification'), ('pending_approval', 'Pending administrator approval'), ('active', 'Active'), ('suspended', 'Deactivated')], max_length=32)),
                ('email_verified', models.BooleanField(default=False)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='onboarding', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.CreateModel(
            name='AccountInvitation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('email', models.EmailField(max_length=254)),
                ('status', models.CharField(choices=[('pending', 'Pending approval'), ('approved', 'Approved'), ('consumed', 'Consumed'), ('revoked', 'Revoked')], default='pending', max_length=16)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('approved_at', models.DateTimeField(blank=True, null=True)),
                ('expires_at', models.DateTimeField(default=apps.Users.models.default_invitation_expiry)),
                ('consumed_at', models.DateTimeField(blank=True, null=True)),
                ('approved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='approved_account_invitations', to=settings.AUTH_USER_MODEL)),
                ('consumed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='consumed_account_invitations', to=settings.AUTH_USER_MODEL)),
                ('issued_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='issued_account_invitations', to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddConstraint(
            model_name='useronboarding',
            constraint=models.CheckConstraint(check=models.Q(('state__in', ['pending_email_verification', 'pending_approval', 'active', 'suspended'])), name='users_onboarding_state_known'),
        ),
        migrations.AddIndex(
            model_name='accountinvitation',
            index=models.Index(fields=['email', 'status'], name='users_invitation_email_status'),
        ),
        migrations.AddConstraint(
            model_name='accountinvitation',
            constraint=models.UniqueConstraint(condition=models.Q(('status__in', ['pending', 'approved'])), fields=('email',), name='users_one_open_invitation_per_email'),
        ),
        migrations.AddConstraint(
            model_name='accountinvitation',
            constraint=models.CheckConstraint(check=models.Q(('email', django.db.models.functions.text.Lower('email'))), name='users_invitation_email_normalized'),
        ),
        migrations.AddConstraint(
            model_name='accountinvitation',
            constraint=models.CheckConstraint(check=models.Q(models.Q(('approved_at__isnull', True), ('approved_by__isnull', True), ('consumed_at__isnull', True), ('consumed_by__isnull', True), ('status', 'pending')), models.Q(('approved_at__isnull', False), ('approved_by__isnull', False), ('consumed_at__isnull', True), ('consumed_by__isnull', True), ('status', 'approved')), models.Q(('approved_at__isnull', False), ('approved_by__isnull', False), ('consumed_at__isnull', False), ('consumed_by__isnull', False), ('status', 'consumed')), models.Q(('consumed_at__isnull', True), ('consumed_by__isnull', True), ('status', 'revoked')), _connector='OR'), name='users_invitation_status_integrity'),
        ),
    ]
