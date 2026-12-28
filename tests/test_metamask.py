import json
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from eth_account import Account
from eth_account.messages import encode_defunct

from accounts.models import MetaMaskChallenge
from accounts.wallet import (
    NONCE_TTL_SECONDS,
    build_metamask_challenge,
    ensure_wallet,
    metamask_challenge_fields,
)
from core.models import SystemConfig

User = get_user_model()


class MetaMaskAuthTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.wallet = Account.create()
        self.address = self.wallet.address

    def _sign(self, text: str) -> str:
        return self.wallet.sign_message(encode_defunct(text=text)).signature.hex()

    def test_first_time_metamask_signin_and_replay_protection(self):
        nonce_url = reverse("metamask_nonce")
        verify_url = reverse("metamask_verify")

        res = self.client.get(f"{nonce_url}?address={self.address}&mode=login")
        self.assertEqual(res.status_code, 200)
        message = res.json()["message"]

        sig = self._sign(message)
        verify_res = self.client.post(
            verify_url,
            data=json.dumps({"address": self.address, "signature": sig}),
            content_type="application/json",
        )
        self.assertEqual(verify_res.status_code, 200)
        body = verify_res.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["metamask_address"], self.address)
        self.assertNotEqual(body["custodial_address"], self.address)
        self.assertNotIn("token", body)

        # Reusing the same signature must fail because the session nonce was consumed
        replay_res = self.client.post(
            verify_url,
            data=json.dumps({"address": self.address, "signature": sig}),
            content_type="application/json",
        )
        self.assertEqual(replay_res.status_code, 401)

    def test_unlink_refused_without_usable_password_and_allowed_with_password(self):
        nonce_url = reverse("metamask_nonce")
        verify_url = reverse("metamask_verify")
        link_url = reverse("metamask_link")

        # 1. Sign in as a new MetaMask-only user (unusable password)
        msg = self.client.get(f"{nonce_url}?address={self.address}&mode=login").json()["message"]
        self.client.post(
            verify_url,
            data=json.dumps({"address": self.address, "signature": self._sign(msg)}),
            content_type="application/json",
        )

        # Attempting to unlink must be refused with 400 so the user isn't locked out
        unlink_res = self.client.post(
            link_url,
            data=json.dumps({"unlink": True}),
            content_type="application/json",
        )
        self.assertEqual(unlink_res.status_code, 400)
        self.assertIn("no password", unlink_res.json()["error"].lower())

        # 2. A user with a password CAN unlink
        alice = User.objects.create_user(username="alice", password="blockshare123")
        ensure_wallet(alice)
        other_wallet = Account.create()
        alice_client = Client()
        alice_client.login(username="alice", password="blockshare123")

        link_msg = alice_client.get(f"{nonce_url}?address={other_wallet.address}&mode=link").json()["message"]
        link_sig = other_wallet.sign_message(encode_defunct(text=link_msg)).signature.hex()
        alice_client.post(
            link_url,
            data=json.dumps({"address": other_wallet.address, "signature": link_sig}),
            content_type="application/json",
        )

        ok_unlink = alice_client.post(
            link_url,
            data=json.dumps({"unlink": True}),
            content_type="application/json",
        )
        self.assertEqual(ok_unlink.status_code, 200)
        alice.profile.refresh_from_db()
        self.assertIsNone(alice.profile.metamask_address)

    def test_third_party_nonce_request_cannot_interrupt_signin_or_linking(self):
        alice = User.objects.create_user(username="alice", password="blockshare123")
        profile = ensure_wallet(alice)
        profile.metamask_address = self.address
        profile.save(update_fields=["metamask_address"])

        nonce_url = reverse("metamask_nonce")
        verify_url = reverse("metamask_verify")

        # Real user requests a login nonce
        msg = self.client.get(f"{nonce_url}?address={self.address}&mode=login").json()["message"]

        # Attacker in a separate session repeatedly requests nonces for alice's address
        attacker = Client()
        attacker.get(f"{nonce_url}?address={self.address}&mode=login")
        attacker.get(f"{nonce_url}?address={self.address}&mode=login")

        # Real user's signature still succeeds
        res = self.client.post(
            verify_url,
            data=json.dumps({"address": self.address, "signature": self._sign(msg)}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["username"], "alice")

    def test_concurrent_first_signin_integrity_error_returns_clean_409(self):
        nonce_url = reverse("metamask_nonce")
        verify_url = reverse("metamask_verify")

        msg = self.client.get(f"{nonce_url}?address={self.address}&mode=login").json()["message"]
        sig = self._sign(msg)

        with patch("django.contrib.auth.models.UserManager.create_user", side_effect=IntegrityError("duplicate")):
            res = self.client.post(
                verify_url,
                data=json.dumps({"address": self.address, "signature": sig}),
                content_type="application/json",
            )
        self.assertEqual(res.status_code, 409)
        self.assertIn("error", res.json())


NOW = datetime(2026, 12, 28, 10, 30, 0, 123456, tzinfo=timezone.utc)
SPA = "https://blockshare.vercel.app"


def expected_message(address, nonce, *, domain, uri, statement="Sign in to BlockShare.", chain_id=1):
    return (
        f"{domain} wants you to sign in with your Ethereum account:\n"
        f"{address}\n"
        "\n"
        f"{statement}\n"
        "\n"
        f"URI: {uri}\n"
        "Version: 1\n"
        f"Chain ID: {chain_id}\n"
        f"Nonce: {nonce}\n"
        "Issued At: 2026-12-28T10:30:00Z\n"
        "Expiration Time: 2026-12-28T10:35:00Z"
    )


class SiweBuilderTests(TestCase):
    def fields(self, **overrides):
        return metamask_challenge_fields(**{
            "address": "0x" + "ab" * 20, "purpose": "login", "domain": "blockshare.example",
            "uri": "https://blockshare.example", "chain_id": 1, "nonce": "abcd1234", "issued_at": NOW, **overrides})

    def test_address_is_checksummed(self):
        lower = "0x5aaeb6053f3e94c9b9a09f33669435e7ef1beaed"
        message = build_metamask_challenge(self.fields(address=lower))
        self.assertEqual(message.split("\n")[1], "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed")

    def test_nonce_must_be_at_least_eight_alphanumerics(self):
        for bad in ("", "abc1234", "abcd-1234", "abcd 1234", "abcd1234\n", "абвгдежз"):
            with self.subTest(nonce=bad), self.assertRaises(ValueError):
                build_metamask_challenge(self.fields(nonce=bad))


class SiweFlowMixin:
    """The same security checks for both entry points; subclasses say how to reach them."""

    def setUp(self):
        self.wallet = Account.create()
        self.address = self.wallet.address
        self.alice = User.objects.create_user(username="alice", password="blockshare123")
        ensure_wallet(self.alice)

    def sign(self, text, wallet=None):
        return (wallet or self.wallet).sign_message(encode_defunct(text=text)).signature.hex()

    def nonce(self, mode="login", **extra):
        return self.client.get(self.nonce_url, {"address": self.address, "mode": mode}, **self.auth(mode), **extra)

    def submit(self, message, mode="login", host=None, extra_payload=None, **extra):
        if host:
            extra["HTTP_HOST"] = host
        payload = {"address": self.address, "signature": self.sign(message), **(extra_payload or {})}
        url = self.link_url if mode == "link" else self.verify_url
        return self.client.post(url, json.dumps(payload), content_type="application/json", **self.auth(mode), **extra)

    def assertNothingLinked(self):
        self.assertFalse(User.objects.filter(profile__metamask_address__iexact=self.address).exists())

    def test_message_matches_the_spec_exactly(self):
        for mode, statement in (("login", "Sign in to BlockShare."), ("link", "Link wallet to BlockShare.")):
            with self.subTest(mode=mode), patch("django.utils.timezone.now", return_value=NOW):
                body = self.nonce(mode).json()
            self.assertRegex(body["nonce"], re.compile(r"\A[A-Za-z0-9]{8,}\Z"))
            self.assertEqual(body["message"], expected_message(
                self.address, body["nonce"], domain="testserver", uri="http://testserver", statement=statement))

    def test_scheme_and_port_come_from_the_request(self):
        with override_settings(ALLOWED_HOSTS=["blockshare.example"]):
            message = self.nonce(HTTP_HOST="blockshare.example:8443", secure=True).json()["message"]
        self.assertTrue(message.startswith("blockshare.example:8443 wants you to sign in"))
        self.assertIn("\nURI: https://blockshare.example:8443\n", message)

    def test_chain_id_from_system_config_then_from_setting(self):
        with override_settings(SIWE_DEFAULT_CHAIN_ID=11155111):
            self.assertIn("\nChain ID: 11155111\n", self.nonce().json()["message"])
            config = SystemConfig.get()
            config.chain_id = 31337
            config.save()
            message = self.nonce().json()["message"]
        self.assertIn("\nChain ID: 31337\n", message)
        # The stored chain ID is used, even if the configuration changes before the signature arrives.
        SystemConfig.objects.update(chain_id=5)
        self.assertEqual(self.submit(message).status_code, 200)

    def test_disallowed_host_is_rejected(self):
        with override_settings(ALLOWED_HOSTS=["blockshare.example"]):
            self.assertEqual(self.nonce(HTTP_HOST="evil.example").status_code, 400)

    def test_overlong_host_is_rejected(self):
        with override_settings(ALLOWED_HOSTS=["*"]):
            self.assertEqual(self.nonce(HTTP_HOST="a" * 256).status_code, 400)

    def test_signature_over_another_domain_is_rejected(self):
        for mode in ("login", "link"):
            with self.subTest(mode=mode):
                message = self.nonce(mode).json()["message"]
                forged = message.replace("testserver", "evil.example")
                self.assertNotEqual(forged, message)
                self.assertEqual(self.submit(forged, mode).status_code, 401)
        self.assertNothingLinked()

    def test_challenge_from_another_host_is_rejected(self):
        with override_settings(ALLOWED_HOSTS=["one.example", "two.example"]):
            for mode in ("login", "link"):
                with self.subTest(mode=mode):
                    message = self.nonce(mode, HTTP_HOST="one.example").json()["message"]
                    self.assertEqual(self.submit(message, mode, host="two.example").status_code, 401)
            self.assertNothingLinked()
            message = self.nonce(HTTP_HOST="one.example").json()["message"]
            self.assertEqual(self.submit(message, host="one.example").status_code, 200)

    def test_expired_message_is_rejected(self):
        for mode in ("login", "link"):
            for age, status in ((NONCE_TTL_SECONDS, 401), (NONCE_TTL_SECONDS - 1, 200)):
                with self.subTest(mode=mode, age=age):
                    # Real clock at the start, so sessions stay valid; only the challenge ages.
                    issued = datetime.now(timezone.utc).replace(microsecond=0)
                    with patch("django.utils.timezone.now", return_value=issued):
                        message = self.nonce(mode).json()["message"]
                    with patch("django.utils.timezone.now", return_value=issued + timedelta(seconds=age)):
                        self.assertEqual(self.submit(message, mode).status_code, status)
            User.objects.filter(profile__metamask_address=self.address).exclude(pk=self.alice.pk).delete()

    def test_client_supplied_message_is_ignored(self):
        for mode in ("login", "link"):
            with self.subTest(mode=mode):
                body = self.nonce(mode).json()
                tampered = body["message"].replace("testserver", "evil.example")
                fields = {"message": tampered, "domain": "evil.example", "nonce": body["nonce"]}
                self.assertEqual(self.submit(tampered, mode, extra_payload=fields).status_code, 401)
        self.assertNothingLinked()

        # The genuine signature is accepted whatever message is sent along with it.
        message = self.nonce().json()["message"]
        self.assertEqual(self.submit(message, extra_payload={"message": "tampered"}).status_code, 200)

    def test_nonce_reuse_is_rejected(self):
        message = self.nonce().json()["message"]
        self.assertEqual(self.submit(message).status_code, 200)
        self.assertEqual(self.submit(message).status_code, 401)

    def test_failed_attempt_consumes_the_nonce(self):
        message = self.nonce().json()["message"]
        self.assertEqual(self.submit("something else").status_code, 401)
        self.assertEqual(self.submit(message).status_code, 401)

    def test_link_uses_the_new_format_and_is_single_use(self):
        message = self.nonce("link").json()["message"]
        self.assertIn("\n\nLink wallet to BlockShare.\n\n", message)
        self.assertEqual(self.submit(message, "link").status_code, 200)
        self.alice.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.metamask_address, self.address)
        self.assertEqual(self.submit(message, "link").status_code, 401)

    def test_login_signature_cannot_link(self):
        login_message = self.nonce("login").json()["message"]
        self.nonce("link")
        self.assertEqual(self.submit(login_message, "link").status_code, 401)
        self.assertNothingLinked()


class WebSiweTests(SiweFlowMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.nonce_url, self.verify_url, self.link_url = map(
            reverse, ("metamask_nonce", "metamask_verify", "metamask_link"))

    def auth(self, mode):
        if mode == "link":
            self.client.force_login(self.alice)
        return {}

    def test_every_field_is_stored_in_the_session(self):
        with patch("django.utils.timezone.now", return_value=NOW):
            body = self.nonce().json()
        self.assertEqual(self.client.session[f"mm_login_nonce:{self.address.lower()}"], {
            "domain": "testserver", "address": self.address, "statement": "Sign in to BlockShare.",
            "uri": "http://testserver", "chain_id": 1, "nonce": body["nonce"],
            "issued_at": "2026-12-28T10:30:00Z", "expires_at": "2026-12-28T10:35:00Z"})

    def test_challenge_stored_before_the_upgrade_is_a_clean_401(self):
        self.nonce()
        session = self.client.session
        session[f"mm_login_nonce:{self.address.lower()}"] = {"nonce": "ab" * 16, "ts": 1}
        session.save()
        self.assertEqual(self.submit("anything").status_code, 401)

    def test_origin_header_is_not_used(self):
        with override_settings(CORS_ALLOWED_ORIGINS=[SPA]):
            message = self.nonce(HTTP_ORIGIN=SPA).json()["message"]
        self.assertTrue(message.startswith("testserver wants you"))


class ApiSiweTests(SiweFlowMixin, TestCase):
    nonce_url = "/api/auth/metamask/nonce/"
    verify_url = "/api/auth/metamask/verify/"
    link_url = "/api/auth/metamask/link/"

    def auth(self, mode):
        from rest_framework.authtoken.models import Token

        if mode != "link":
            return {}
        return {"HTTP_AUTHORIZATION": f"Token {Token.objects.get_or_create(user=self.alice)[0].key}"}

    def test_allowlisted_origin_is_the_domain(self):
        with override_settings(CORS_ALLOWED_ORIGINS=[SPA]):
            for mode in ("login", "link"):
                with self.subTest(mode=mode):
                    message = self.nonce(mode, HTTP_ORIGIN=SPA).json()["message"]
                    self.assertTrue(message.startswith("blockshare.vercel.app wants you to sign in"))
                    self.assertIn(f"\nURI: {SPA}\n", message)
                    # The same signature arriving from elsewhere is refused.
                    self.assertEqual(self.submit(message, mode).status_code, 401)

            message = self.nonce(HTTP_ORIGIN=SPA).json()["message"]
            self.assertEqual(self.submit(message, HTTP_ORIGIN=SPA).status_code, 200)

    def test_origin_not_in_the_allowlist_falls_back_to_the_host(self):
        origins = ("https://evil.example", "http://blockshare.vercel.app", SPA + ".evil.example", SPA + ":8443",
                   "https://pr-1.vercel.app.evil.example", "https://user@blockshare.vercel.app", "null", "garbage")
        with override_settings(CORS_ALLOWED_ORIGINS=[SPA],
                               CORS_ALLOWED_ORIGIN_REGEXES=[r"^https://pr-[0-9]+\.vercel\.app"]):
            for origin in origins:
                with self.subTest(origin=origin), patch("django.utils.timezone.now", return_value=NOW):
                    body = self.nonce(HTTP_ORIGIN=origin).json()
                    # Exact comparison: nothing of the origin can be anywhere in the message.
                    self.assertEqual(body["message"], expected_message(
                        self.address, body["nonce"], domain="testserver", uri="http://testserver"))

    def test_allow_all_origins_does_not_make_an_origin_trusted(self):
        with override_settings(CORS_ALLOW_ALL_ORIGINS=True, CORS_ALLOWED_ORIGINS=[]):
            message = self.nonce(HTTP_ORIGIN="https://evil.example").json()["message"]
        self.assertTrue(message.startswith("testserver wants you"))

    def test_origin_matching_a_regex_is_the_domain(self):
        with override_settings(CORS_ALLOWED_ORIGINS=[],
                               CORS_ALLOWED_ORIGIN_REGEXES=[r"^https://pr-[0-9]+\.vercel\.app$"]):
            message = self.nonce(HTTP_ORIGIN="https://pr-7.vercel.app").json()["message"]
        self.assertTrue(message.startswith("pr-7.vercel.app wants you"))

    def test_same_origin_proxy_sends_origin_only_with_the_post(self):
        with override_settings(CORS_ALLOWED_ORIGINS=["http://localhost:5173"]):
            message = self.nonce().json()["message"]
            self.assertEqual(self.submit(message, HTTP_ORIGIN="http://localhost:5173").status_code, 200)

    def test_challenge_consumed_by_a_simultaneous_request_is_refused(self):
        message = self.nonce().json()["message"]
        row = MetaMaskChallenge.objects.get()
        MetaMaskChallenge.objects.all().delete()  # the other request deleted it after this one read it
        with patch("api.views.MetaMaskChallenge.objects.filter") as f:
            stale = type("Stale", (), {"first": lambda _self: row})()
            f.side_effect = lambda **kw: stale if "purpose" in kw else MetaMaskChallenge.objects.none()
            self.assertEqual(self.submit(message).status_code, 401)
        self.assertNothingLinked()
