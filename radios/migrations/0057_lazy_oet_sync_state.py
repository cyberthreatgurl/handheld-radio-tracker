from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('radios', '0056_fccreconciliation_conflict_radio'),
    ]

    operations = [
        migrations.AddField(
            model_name='radio',
            name='oet_documents_discovered_count',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='radio',
            name='oet_documents_downloaded_count',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='radio',
            name='oet_documents_failure_reason',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='radio',
            name='oet_documents_last_attempt_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='radio',
            name='oet_documents_last_success_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='radio',
            name='oet_sync_status',
            field=models.CharField(
                choices=[
                    ('not_checked', 'Not checked'),
                    ('queued', 'Queued'),
                    ('syncing', 'Syncing'),
                    ('complete', 'Complete'),
                    ('partial', 'Partial'),
                    ('rate_limited', 'Rate limited'),
                    ('failed', 'Failed'),
                ],
                db_index=True,
                default='not_checked',
                max_length=24,
            ),
        ),
    ]
