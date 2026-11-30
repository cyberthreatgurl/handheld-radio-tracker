from django.db import migrations, models
import django.db.models.deletion


def seed_aliases(apps, schema_editor):
    Radio = apps.get_model('radios', 'Radio')
    RadioAlias = apps.get_model('radios', 'RadioAlias')
    from radios.radio_identity import (
        normalize_radio_identity,
        radio_identity_variants,
    )
    from radios.fcc_id_utils import split_fcc_id

    for radio in Radio.objects.all().iterator():
        grantee_code, product_code = split_fcc_id(radio.fcc_id)
        aliases = [
            (radio.model, 'model'),
            (radio.part_number, 'part_number'),
            (product_code, 'fcc_product'),
        ]
        seen = set()
        for alias, source in aliases:
            for variant in radio_identity_variants(alias):
                normalized = normalize_radio_identity(variant)
                if not normalized or (normalized, grantee_code) in seen:
                    continue
                seen.add((normalized, grantee_code))
                RadioAlias.objects.get_or_create(
                    radio_id=radio.pk,
                    normalized_alias=normalized,
                    grantee_code=grantee_code,
                    defaults={'alias': alias, 'source': source},
                )


class Migration(migrations.Migration):
    dependencies = [
        ('radios', '0053_pending_fcc_import'),
    ]

    operations = [
        migrations.CreateModel(
            name='RadioAlias',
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
                ('alias', models.CharField(max_length=200)),
                (
                    'normalized_alias',
                    models.CharField(db_index=True, max_length=200),
                ),
                (
                    'grantee_code',
                    models.CharField(blank=True, db_index=True, max_length=20),
                ),
                (
                    'source',
                    models.CharField(
                        choices=[
                            ('model', 'Model'),
                            ('fcc_product', 'FCC product code'),
                            ('part_number', 'Part number'),
                            ('manual', 'Manual'),
                        ],
                        default='model',
                        max_length=20,
                    ),
                ),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'radio',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='aliases',
                        to='radios.radio',
                    ),
                ),
            ],
            options={'ordering': ['alias']},
        ),
        migrations.AddConstraint(
            model_name='radioalias',
            constraint=models.UniqueConstraint(
                fields=['radio', 'normalized_alias', 'grantee_code'],
                name='radio_alias_unique_per_radio_scope',
            ),
        ),
        migrations.AddIndex(
            model_name='radioalias',
            index=models.Index(
                fields=['normalized_alias', 'grantee_code'],
                name='radio_alias_lookup_idx',
            ),
        ),
        migrations.RunPython(seed_aliases, migrations.RunPython.noop),
    ]
