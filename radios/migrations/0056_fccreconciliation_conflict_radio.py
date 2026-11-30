from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('radios', '0055_fccreconciliationcandidate'),
    ]

    operations = [
        migrations.AddField(
            model_name='fccreconciliationcandidate',
            name='conflict_radio',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='fcc_reconciliation_conflicts',
                to='radios.radio',
            ),
        ),
    ]
