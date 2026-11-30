from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('radios', '0057_lazy_oet_sync_state'),
    ]

    operations = [
        migrations.AlterField(
            model_name='radiomanual',
            name='status',
            field=models.CharField(
                choices=[
                    ('uploaded', 'Uploaded'),
                    ('review', 'Needs Review'),
                    ('linked', 'Linked'),
                    ('processing', 'Processing'),
                    ('error', 'Error'),
                ],
                default='uploaded',
                max_length=20,
            ),
        ),
    ]
