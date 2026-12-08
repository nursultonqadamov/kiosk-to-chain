from django.core.management.base import BaseCommand

from game.seed import new_game


class Command(BaseCommand):
    help = "Start a new game: one kiosk with the starting capital. Existing progress is deleted."

    def add_arguments(self, parser):
        parser.add_argument("--seed", type=int, default=None, help="Customer-flow seed")

    def handle(self, *args, **options):
        game = new_game(options["seed"])
        self.stdout.write(self.style.SUCCESS(f"New game created (seed {game.seed})."))
