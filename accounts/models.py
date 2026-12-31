import secrets

from django.conf import settings
from django.db import models


def generate_nonce() -> str:
    return secrets.token_hex(16)


class Profile(models.Model):
    """Every BlockShare user gets a custodial Ethereum wallet.

    In Blockchain mode the user's own key signs the transactions, so the smart
    contracts see the *user* (msg.sender) as the owner / sharer of a file - the
    Django server is not a privileged party on-chain.
    """

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    eth_address = models.CharField(max_length=42, unique=True)
    encrypted_private_key = models.TextField()
    metamask_address = models.CharField(max_length=42, unique=True, null=True, blank=True, db_index=True)
    login_nonce = models.CharField(max_length=64, default=generate_nonce)
    created_at = models.DateTimeField(auto_now_add=True)

    def rotate_nonce(self) -> str:
        self.login_nonce = generate_nonce()
        self.save(update_fields=["login_nonce"])
        return self.login_nonce

    def __str__(self):
        return f"{self.user.username} ({self.eth_address})"


class MetaMaskChallenge(models.Model):
    """Single-use nonce backing the token-based MetaMask REST endpoints.

    The server-rendered pages keep their challenge in the session, but the
    standalone SPA calls the API cross-origin and relies on Authorization
    headers instead of cookies, so the challenge is stored here: one row per
    wallet and purpose, replaced on every request, and consumed on use.
    """

    LOGIN = "login"
    LINK = "link"

    address = models.CharField(max_length=42, db_index=True)
    purpose = models.CharField(max_length=8, choices=[(LOGIN, "Sign in"), (LINK, "Link wallet")])
    nonce = models.CharField(max_length=64, default=generate_nonce)
    # With the fields above and created_at (Issued At), all that is needed to rebuild the message.
    domain = models.CharField(max_length=255, default="")
    uri = models.CharField(max_length=300, default="")
    chain_id = models.PositiveBigIntegerField(null=True)
    created_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["address", "purpose"], name="unique_metamask_challenge"),
        ]

    def __str__(self):
        return f"{self.purpose} challenge for {self.address}"
