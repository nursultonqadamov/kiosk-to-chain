from django.core.management.base import BaseCommand

from game.demo import play_demo
from game.reports import reconcile


class Command(BaseCommand):
    help = "Wipe the game and play a scripted demo, so every screen has data. Existing progress is lost."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=70, help="Days to play (default 70)")
        parser.add_argument("--seed", type=int, default=None, help="Customer-flow seed")

    def handle(self, *args, **options):
        log = play_demo(days=options["days"], seed=options["seed"])
        rec = reconcile()
        self.stdout.write(self.style.SUCCESS(
            f"Demo played up to day {log['day']} (stage {log['stage']}). "
            f"Upgrades: {log['upgrades']}. Stores opened: {log['stores_opened']}."
        ))
        self.stdout.write(f"Journal entries: {rec['ops_count']}. Journal reconciled: {'yes' if rec['ok'] else 'NO'}.")
