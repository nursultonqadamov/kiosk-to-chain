from .models import Store
from .seed import get_game


class GameMiddleware:
    """Attaches the game and the active store to every request.

    The first request after `migrate` creates a fresh game automatically.
    The active store is kept in the session and changed from the header selector.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.game = get_game()
        stores = list(Store.objects.all())
        wanted = request.session.get("store_id")
        request.stores = stores
        request.store = next((s for s in stores if s.id == wanted), None) or next(
            (s for s in stores if s.is_main), stores[0]
        )
        return self.get_response(request)
