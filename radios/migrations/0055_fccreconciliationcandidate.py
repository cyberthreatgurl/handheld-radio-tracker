from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('radios', '0054_radio_alias'),
    ]

    operations = [
        migrations.CreateModel(
            name='FCCReconciliationCandidate',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('fcc_id', models.CharField(max_length=50)),
                ('grantee_code', models.CharField(db_index=True, max_length=20)),
                ('product_code', models.CharField(max_length=200)),
                ('match_type', models.CharField(max_length=40)),
                ('confidence', models.CharField(max_length=20)),
                ('reason', models.TextField()),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('review', 'Review required'),
                            ('approved', 'Approved'),
                            ('applied', 'Applied'),
                            ('rejected', 'Rejected'),
                            ('conflict', 'Conflict'),
                            ('pending_metadata', 'Pending metadata'),
                        ],
                        db_index=True,
                        default='review',
                        max_length=24,
                    ),
                ),
                ('reviewed_at', models.DateTimeField(blank=True, null=True)),
                ('applied_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'radio',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='fcc_reconciliation_candidates',
                        to='radios.radio',
                    ),
                ),
                (
                    'reviewer',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={'ordering': ['-created_at']},
        ),
        migrations.AddConstraint(
            model_name='fccreconciliationcandidate',
            constraint=models.UniqueConstraint(
                fields=('radio', 'fcc_id'),
                name='fcc_reconciliation_unique_radio_id',
            ),
        ),
    ]
