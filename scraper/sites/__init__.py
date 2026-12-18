"""Registry of the site adapters."""
from .base import Site
from .google_flights import GoogleFlights
from .kayak import Kayak
from .skyscanner import Skyscanner

SITES: dict[str, type[Site]] = {s.name: s for s in (Skyscanner, Kayak, GoogleFlights)}
# Google Flights is opt-in (--sites google_flights): so far it has answered with errors or a CAPTCHA.
DEFAULT_SITES = ("skyscanner", "kayak")
