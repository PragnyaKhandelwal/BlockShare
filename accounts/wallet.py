"""Custodial wallet management (key generation, encryption at rest) and MetaMask auth."""
import base64
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.db import IntegrityError, transaction
from django.utils import timezone as django_timezone
from eth_account import Account
from eth_account.messages import encode_defunct
from web3 import Web3

from core.models import SystemConfig

from .models import Profile


def _fernet() -> Fernet:
    secret = settings.WALLET_ENCRYPTION_KEY or settings.SECRET_KEY
    key = base64.urlsafe_b64encode(hashlib.sha256(("blockshare-wallet:" + secret).encode()).digest())
    return Fernet(key)


def ensure_wallet(user) -> Profile:
    try:
        return user.profile
    except Profile.DoesNotExist:
        pass
    acct = Account.create()
    token = _fernet().encrypt(acct.key.hex().encode()).decode()
    try:
        return Profile.objects.create(user=user, eth_address=acct.address, encrypted_private_key=token)
    except IntegrityError:  # created concurrently
        return Profile.objects.get(user=user)


def account_for(user):
    profile = ensure_wallet(user)
    key = _fernet().decrypt(profile.encrypted_private_key.encode()).decode()
    return Account.from_key(key)


def user_for_address(address: str):
    from django.contrib.auth import get_user_model

    if not address:
        return None
    return get_user_model().objects.filter(profile__eth_address__iexact=address).first()


def user_for_metamask_address(address: str):
    from django.contrib.auth import get_user_model

    if not address:
        return None
    return get_user_model().objects.filter(profile__metamask_address__iexact=address).first()


# ------------------------------------------------- Sign-In with Ethereum (EIP-4361)

NONCE_TTL_SECONDS = 300
MAX_DOMAIN_LENGTH = 255
METAMASK_STATEMENTS = {
    "login": "Sign in to BlockShare.",
    "link": "Link wallet to BlockShare.",
}
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_NONCE_RE = re.compile(r"[A-Za-z0-9]{8,}")
_ORIGIN_RE = re.compile(r"(https?)://([a-z0-9.:\[\]-]+)")


def request_site(request) -> tuple[str, str]:
    """(domain, URI) of the host this request was sent to.

    get_host() raises DisallowedHost, which Django answers with a 400, unless
    the host matches ALLOWED_HOSTS.
    """
    domain = request.get_host().lower()
    if len(domain) > MAX_DOMAIN_LENGTH:
        raise DisallowedHost("Host is too long.")
    return domain, f"{request.scheme}://{domain}"


def spa_site(request) -> tuple[str, str] | None:
    """(domain, URI) of the cross-origin frontend calling the API, or None.

    The wallet compares the domain in the message with the page asking for the
    signature, which for the standalone SPA is not the API host. Only origins on
    the CORS allowlist count. Regexes must match the whole origin, so a pattern
    without a trailing $ cannot let a longer hostname through.
    """
    origin = request.headers.get("Origin", "")
    match = _ORIGIN_RE.fullmatch(origin)
    if not match or len(match[2]) > MAX_DOMAIN_LENGTH:
        return None
    if origin in settings.CORS_ALLOWED_ORIGINS or any(
        re.fullmatch(pattern, origin) for pattern in settings.CORS_ALLOWED_ORIGIN_REGEXES
    ):
        return match[2], origin
    return None


def siwe_chain_id() -> int:
    """The deployed chain, or the configured default while no contracts are deployed."""
    return SystemConfig.get().chain_id or settings.SIWE_DEFAULT_CHAIN_ID


def metamask_challenge_fields(*, address, purpose, domain, uri, chain_id, nonce, issued_at) -> dict:
    """Every value of the message, in a form that can be stored in the session."""
    issued_at = issued_at.astimezone(timezone.utc)
    return {
        "domain": domain,
        "address": Web3.to_checksum_address(address),
        "statement": METAMASK_STATEMENTS[purpose],
        "uri": uri,
        "chain_id": chain_id,
        "nonce": nonce,
        "issued_at": issued_at.strftime(_TIMESTAMP_FORMAT),
        "expires_at": (issued_at + timedelta(seconds=NONCE_TTL_SECONDS)).strftime(_TIMESTAMP_FORMAT),
    }


def build_metamask_challenge(challenge: dict) -> str:
    """The EIP-4361 message for the fields made by metamask_challenge_fields()."""
    if not _NONCE_RE.fullmatch(challenge["nonce"]):
        raise ValueError("EIP-4361 nonces need at least 8 alphanumeric characters.")
    return (
        f"{challenge['domain']} wants you to sign in with your Ethereum account:\n"
        f"{Web3.to_checksum_address(challenge['address'])}\n\n"
        f"{challenge['statement']}\n\n"
        f"URI: {challenge['uri']}\n"
        "Version: 1\n"
        f"Chain ID: {challenge['chain_id']}\n"
        f"Nonce: {challenge['nonce']}\n"
        f"Issued At: {challenge['issued_at']}\n"
        f"Expiration Time: {challenge['expires_at']}"
    )


def metamask_challenge_expired(challenge: dict | None) -> bool:
    """True once the expiration time is reached, and for missing or pre-EIP-4361 challenges."""
    try:
        expires_at = datetime.strptime(challenge["expires_at"], _TIMESTAMP_FORMAT)
    except (KeyError, TypeError, ValueError):
        return True
    return django_timezone.now() >= expires_at.replace(tzinfo=timezone.utc)


def verify_metamask_signature(challenge: dict, signature: str, domains) -> bool:
    """Check a signature against the stored challenge; nothing else from the client is used.

    `domains` are the names the current request may legitimately carry: its host
    and, for the API, the allowlisted frontend origin.
    """
    try:
        if challenge["domain"] not in domains or metamask_challenge_expired(challenge):
            return False
        message = encode_defunct(text=build_metamask_challenge(challenge))
        recovered = Account.recover_message(message, signature=signature)
        return Web3.to_checksum_address(recovered) == Web3.to_checksum_address(challenge["address"])
    except Exception:
        return False


def find_or_create_metamask_user(address: str):
    """Return (user, profile, created) for the account linked to a MetaMask wallet.

    First sign-in creates a passwordless account whose name derives from the
    address. Shared by the session-based web flow and the token-based REST
    flow so both entry points behave identically.
    """
    from django.contrib.auth import get_user_model

    linked_user = user_for_metamask_address(address)
    if linked_user:
        return linked_user, ensure_wallet(linked_user), False

    User = get_user_model()
    short = f"{address[:6].lower()}_{address[-4:].lower()}"
    username = f"mm_{short}"
    if User.objects.filter(username=username).exists():
        username = f"mm_{short}_{secrets.token_hex(2)}"

    try:
        with transaction.atomic():
            user = User.objects.create_user(username=username, password=None)
            user.set_unusable_password()
            user.save()
            profile = ensure_wallet(user)
            profile.metamask_address = address
            profile.save(update_fields=["metamask_address"])
    except IntegrityError:  # linked concurrently by another sign-in
        user = user_for_metamask_address(address)
        if not user:
            raise
        return user, ensure_wallet(user), False
    return user, profile, True
