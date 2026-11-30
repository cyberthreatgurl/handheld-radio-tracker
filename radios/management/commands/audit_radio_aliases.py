"""Dry-run audit of normalized radio model alias candidates."""

from collections import defaultdict

from django.core.management.base import BaseCommand

from radios.models import Radio
from radios.radio_identity import normalize_radio_identity


class Command(BaseCommand):
    help = 'Report radio alias candidates and ambiguous normalized identities.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=50,
            help='Maximum ambiguity groups to display.',
        )

    def handle(self, *args, **options):
        groups = defaultdict(list)
        for radio in Radio.objects.only('id', 'brand', 'model', 'fcc_id'):
            key = normalize_radio_identity(radio.model)
            if key:
                groups[key].append(radio)

        collisions = [
            (key, radios)
            for key, radios in groups.items()
            if len({radio.id for radio in radios}) > 1
        ]
        collisions.sort(key=lambda item: (-len(item[1]), item[0]))
        limit = options['limit']

        self.stdout.write(
            f"Normalized identities: {len(groups)}; "
            f"multi-radio groups: {len(collisions)}",
        )
        for key, radios in collisions[:limit]:
            self.stdout.write(f"\n[{key}] {len(radios)} radios")
            for radio in radios:
                self.stdout.write(
                    f"  radio_id={radio.id} brand={radio.brand!r} "
                    f"model={radio.model!r} fcc_id={radio.fcc_id!r}",
                )
        if len(collisions) > limit:
            self.stdout.write(
                f"\n{len(collisions) - limit} additional groups omitted.",
            )
        self.stdout.write(
            self.style.SUCCESS(
                "Audit only: no aliases or radio records were changed.",
            ),
        )
