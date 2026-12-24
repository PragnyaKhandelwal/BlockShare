from django.test.runner import DiscoverRunner
from django.test.utils import override_settings


class BlockShareTestRunner(DiscoverRunner):
    """Turns rate limiting off, so tests that sign in repeatedly never trip it.

    test_rate_limiting.py turns it back on for its own tests.
    """

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._no_rate_limits = override_settings(RATE_LIMIT_ENABLED=False)
        self._no_rate_limits.enable()

    def teardown_test_environment(self, **kwargs):
        self._no_rate_limits.disable()
        super().teardown_test_environment(**kwargs)
