from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('radios', '0052_granteesyncstate'),
    ]

    operations = [
        migrations.CreateModel(
            name='PendingFCCImport',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                (
                    'fcc_id',
                    models.CharField(
                        db_index=True,
                        max_length=50,
                        unique=True,
                    ),
                ),
                (
                    'grantee_code',
                    models.CharField(db_index=True, max_length=20),
                ),
                ('grantee_name', models.CharField(blank=True, max_length=255)),
                ('grant_date', models.DateField(blank=True, null=True)),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('pending_metadata', 'Pending metadata'),
                            ('imported', 'Imported'),
                            ('updated', 'Updated'),
                            ('filtered', 'Filtered'),
                        ],
                        db_index=True,
                        default='pending_metadata',
                        max_length=24,
                    ),
                ),
                ('failure_reason', models.TextField(blank=True)),
                ('filter_reasons', models.TextField(blank=True)),
                ('discovered_at', models.DateTimeField(auto_now_add=True)),
                ('last_attempt_at', models.DateTimeField(blank=True, null=True)),
                ('retry_count', models.PositiveIntegerField(default=0)),
                ('resolved_at', models.DateTimeField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'verbose_name': 'Pending FCC Import',
                'verbose_name_plural': 'Pending FCC Imports',
                'ordering': ['status', '-grant_date', 'fcc_id'],
                'indexes': [
                    models.Index(
                        fields=['grantee_code', 'status'],
                        name='radio_pending_grant_status_idx',
                    ),
                ],
            },
        ),
    ]
