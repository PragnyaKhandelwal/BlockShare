"""Rate limits on sign-in, registration and MetaMask endpoints (issue #48)."""
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

ADDRESS = "0x" + "11" * 20
RATES = {"auth": "3/min", "register": "2/hour", "metamask_nonce": "2/min", "metamask_verify": "2/min"}


@override_settings(
    RATE_LIMIT_ENABLED=True,
    TRUST_X_FORWARDED_FOR=False,
    RATE_LIMIT_LOGIN="3/min",
    RATE_LIMIT_LOGIN_IP="5/min",
    RATE_LIMIT_WEB_REGISTER="2/hour",
    RATE_LIMIT_METAMASK="2/min",
    REST_FRAMEWORK={**settings.REST_FRAMEWORK, "DEFAULT_THROTTLE_RATES": RATES},
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class RateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        # Freeze the web limiter's clock 20 s into a window, so no test straddles two windows.
        clock = patch("core.ratelimit.time.time", return_value=1_800_000_020.0)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        get_user_model().objects.create_user(username="alice", password="blockshare123")

    def login(self, username="alice", password="wrong", **extra):
        return self.client.post("/login/", {"username": username, "password": password}, **extra)

    def token(self, **extra):
        return self.client.post("/api/auth/token/", {"username": "alice", "password": "wrong"}, **extra)

    def assertLimited(self, response):
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response["Retry-After"]), 0)

    # ------------------------------------------------------------ web login

    def test_repeated_failed_logins_are_blocked(self):
        for _ in range(3):
            self.assertEqual(self.login().status_code, 200)
        r = self.login()
        self.assertLimited(r)
        self.assertEqual(r["Retry-After"], "40")
        self.assertContains(r, "Too many attempts. Try again in 40 seconds.", status_code=429)
        # the right password is not tested either, or guessing could go on
        self.assertLimited(self.login(password="blockshare123"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_login_works_again_in_the_next_window(self):
        for _ in range(3):
            self.login()
        self.assertLimited(self.login())
        self.clock.return_value += 40
        self.assertEqual(self.login(password="blockshare123").status_code, 302)

    def test_successful_logins_do_not_count(self):
        for _ in range(8):  # above both limits
            self.assertEqual(self.login(password="blockshare123").status_code, 302)
        for _ in range(3):
            self.assertEqual(self.login().status_code, 200)
        self.assertLimited(self.login())

    def test_rotating_usernames_is_blocked_by_ip(self):
        for i in range(5):
            self.assertEqual(self.login(username=f"user{i}").status_code, 200)
        self.assertLimited(self.login(username="someone-else"))
        self.assertEqual(self.login(username="someone-else", REMOTE_ADDR="10.0.0.2").status_code, 200)

    def test_successful_login_does_not_reset_the_ip_counter(self):
        for i in range(4):
            self.login(username=f"user{i}")
        self.assertEqual(self.login(password="blockshare123").status_code, 302)
        self.assertEqual(self.login(username="user5").status_code, 200)
        self.assertLimited(self.login(username="user6"))

    # ------------------------------------------------------------ other web endpoints

    def test_register_form(self):
        data = {"username": "newbie", "email": "", "password1": "x", "password2": "y"}
        self.client.get("/register/")  # viewing the form is free
        for _ in range(2):
            self.assertEqual(self.client.post("/register/", data).status_code, 200)
        r = self.client.post("/register/", data)
        self.assertLimited(r)
        self.assertContains(r, "Too many attempts. Try again in", status_code=429)
        self.assertContains(r, 'value="newbie"', status_code=429)

    def test_metamask_web_endpoints_have_their_own_counters(self):
        def nonce():
            return self.client.get("/auth/metamask/nonce/", {"address": ADDRESS})

        def verify():
            return self.client.post("/auth/metamask/verify/", {}, content_type="application/json")

        for call, status in ((nonce, 200), (verify, 400)):
            for _ in range(2):
                self.assertEqual(call().status_code, status)
            r = call()
            self.assertLimited(r)
            self.assertIn("Too many attempts", r.json()["error"])

    # ------------------------------------------------------------ REST API

    def test_api_token(self):
        for _ in range(3):
            self.assertEqual(self.token().status_code, 400)
        self.assertLimited(self.token())

    def test_api_register_is_counted_per_ip_even_with_a_token(self):
        headers = {}
        for i in range(2):
            r = self.client.post("/api/auth/register/", {"username": f"bot{i}", "password": "s3cret-pass-1"}, **headers)
            self.assertEqual(r.status_code, 201, r.content)
            headers = {"HTTP_AUTHORIZATION": f"Token {r.json()['token']}"}
        r = self.client.post("/api/auth/register/", {"username": "bot9", "password": "s3cret-pass-1"}, **headers)
        self.assertLimited(r)

    def test_api_metamask(self):
        for _ in range(2):
            self.assertEqual(self.client.get("/api/auth/metamask/nonce/", {"address": ADDRESS}).status_code, 200)
            self.assertEqual(self.client.post("/api/auth/metamask/verify/", {}).status_code, 400)
        self.assertLimited(self.client.get("/api/auth/metamask/nonce/", {"address": ADDRESS}))
        self.assertLimited(self.client.post("/api/auth/metamask/verify/", {}))

    # ------------------------------------------------------------ client IP

    def test_forwarded_for_is_ignored_by_default(self):
        for i in range(3):
            self.login(HTTP_X_FORWARDED_FOR=f"1.1.1.{i}")
            self.token(HTTP_X_FORWARDED_FOR=f"1.1.1.{i}")
        self.assertLimited(self.login(HTTP_X_FORWARDED_FOR="1.1.1.9"))
        self.assertLimited(self.token(HTTP_X_FORWARDED_FOR="1.1.1.9"))

    @override_settings(TRUST_X_FORWARDED_FOR=True)
    def test_trusted_forwarded_for_uses_the_rightmost_entry(self):
        for i in range(3):  # a client faking a new leftmost address each time
            self.login(HTTP_X_FORWARDED_FOR=f"1.1.1.{i}, 9.9.9.9")
            self.token(HTTP_X_FORWARDED_FOR=f"1.1.1.{i}, 9.9.9.9")
        for call in (self.login, self.token):
            self.assertLimited(call(HTTP_X_FORWARDED_FOR="1.1.1.9, 9.9.9.9"))
            self.assertNotEqual(call(HTTP_X_FORWARDED_FOR="1.1.1.0, 8.8.8.8").status_code, 429)

    @override_settings(RATE_LIMIT_ENABLED=False)
    def test_everything_can_be_switched_off(self):
        for _ in range(6):
            self.assertEqual(self.login().status_code, 200)
            self.assertEqual(self.token().status_code, 400)
