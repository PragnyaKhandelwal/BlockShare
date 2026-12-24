"""Rate limiting for the sign-in, registration and MetaMask endpoints.

The REST API uses DRF throttling and the server-rendered views use a small
fixed-window counter. Both keep their state in Django's cache, identify the
client with client_ip() and are switched by settings.RATE_LIMIT_ENABLED.
"""
import hashlib
import math
import time
import unicodedata
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from rest_framework.settings import api_settings
from rest_framework.throttling import ScopedRateThrottle

PERIOD_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}  # same units as DRF


def client_ip(request):
    """The address to limit by.

    X-Forwarded-For is only read when TRUST_X_FORWARDED_FOR is on, and then only
    its rightmost entry: that is the one our own proxy appended. Everything to
    its left arrived with the request, so a client can put anything there.
    """
    if settings.TRUST_X_FORWARDED_FOR:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "").rsplit(",", 1)[-1].strip()
        if forwarded:
            return forwarded
    return request.META.get("REMOTE_ADDR", "")


# ---------------------------------------------------------------- REST API

class ClientIPScopedRateThrottle(ScopedRateThrottle):
    """ScopedRateThrottle that always counts per client IP.

    The stock class counts authenticated callers per user, so every account
    created through the API would come with a token that has a fresh allowance.
    """

    def allow_request(self, request, view):
        return not settings.RATE_LIMIT_ENABLED or super().allow_request(request, view)

    def get_rate(self):
        # The stock class copies the rates at import time, out of reach of override_settings.
        return api_settings.DEFAULT_THROTTLE_RATES[self.scope]

    def get_ident(self, request):
        return client_ip(request)

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


def throttle_scope(scope):
    """Throttle a function-based API view. Goes above @api_view."""
    def decorator(view):
        view.cls.throttle_classes = [ClientIPScopedRateThrottle]
        view.cls.throttle_scope = scope
        return view
    return decorator


# ---------------------------------------------------------------- web views

class WebLimit:
    """At most N events per period for one identity, e.g. "5/min".

    `setting` names the Django setting that holds the rate. Periods are aligned
    to the clock, so the counter is a single key that the cache can increment
    atomically. Methods return the seconds left to wait, or 0 when allowed.
    """

    def __init__(self, setting):
        self.setting = setting

    def _window(self, ident):
        limit, period = getattr(settings, self.setting).split("/")
        duration = PERIOD_SECONDS[period.strip()[0].lower()]
        now = time.time()
        window = int(now // duration)
        # Hashed: identities contain user input, and some caches restrict key characters and length.
        digest = hashlib.sha256("\0".join(ident).encode("utf-8", "replace")).hexdigest()
        key = f"ratelimit:{self.setting}:{window}:{digest}"
        return key, int(limit), duration, max(1, math.ceil((window + 1) * duration - now))

    def retry_after(self, *ident):
        """Check without counting."""
        if not settings.RATE_LIMIT_ENABLED:
            return 0
        key, limit, _duration, wait = self._window(ident)
        return wait if cache.get(key, 0) >= limit else 0

    def hit(self, *ident):
        """Count one event, then report whether it went over the limit."""
        if not settings.RATE_LIMIT_ENABLED:
            return 0
        key, limit, duration, wait = self._window(ident)
        cache.add(key, 0, duration)
        try:
            count = cache.incr(key)
        except ValueError:  # evicted between the two calls
            cache.set(key, 1, duration)
            count = 1
        return wait if count > limit else 0

    def clear(self, *ident):
        if settings.RATE_LIMIT_ENABLED:
            cache.delete(self._window(ident)[0])


login_by_user = WebLimit("RATE_LIMIT_LOGIN")
login_by_ip = WebLimit("RATE_LIMIT_LOGIN_IP")
web_register = WebLimit("RATE_LIMIT_WEB_REGISTER")
web_metamask = WebLimit("RATE_LIMIT_METAMASK")


def normalize_username(username):
    """Fold spellings of one username together so they share a counter."""
    return unicodedata.normalize("NFKC", username).strip().casefold()


def too_many_attempts(wait):
    return f"Too many attempts. Try again in {wait} seconds."


def limit_metamask(name):
    """Limit a JSON MetaMask view per client IP; `name` gives each view its own counter."""
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            wait = web_metamask.hit(name, client_ip(request))
            if wait:
                return JsonResponse({"error": too_many_attempts(wait)}, status=429, headers={"Retry-After": str(wait)})
            return view(request, *args, **kwargs)
        return wrapper
    return decorator
