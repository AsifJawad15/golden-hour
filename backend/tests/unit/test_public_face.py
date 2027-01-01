"""What a stranger can learn from the running service without signing in: as good as nothing."""

from app.config import Settings
from app.main import create_app


def test_the_list_of_addresses_is_not_published() -> None:
    """It would name every admin address. The tests read it from the code instead."""
    app = create_app(Settings(_env_file=None))
    served = {getattr(route, "path", None) for route in app.routes}
    assert not served & {"/openapi.json", "/docs", "/redoc"}
