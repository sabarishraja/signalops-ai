"""Per-workspace integrations: each client workspace has its own webhook, HubSpot token and Hunter key.

Tokens are stored encrypted (Fernet) under SIGNALOPS_SECRET_KEY, so a copied or backed-up database reveals none.
The default workspace falls back to the environment variables, as before workspaces existed. Other workspaces never
do, so one client's approvals cannot reach the operator's own Slack or CRM, or spend its Hunter credits, by accident. Public mode has none.
"""

import hashlib
import json
import logging
import os
import re
import threading
from typing import Any, Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from . import crm, notify
from .contacts import Hunter
from .providers import ProviderError, resolve_public_url
from .store import DEFAULT_WORKSPACE, Store

LOG = logging.getLogger("signalops.integrations")

FIELDS = ("webhook_url", "webhook_secret", "hubspot_token", "hunter_key")
Source = Literal["workspace", "environment"]


class VaultMissing(Exception):
    """No SIGNALOPS_SECRET_KEY, so tokens cannot be stored."""


class Unreadable(Exception):
    """Saved values were sealed with another key (rotated or wrong SIGNALOPS_SECRET_KEY)."""


def token_fingerprint(token: str) -> str:
    """Identifies which CRM account a sync used, without storing the token."""
    return hashlib.sha256(("signalops-crm\n" + token).encode()).hexdigest()[:16]


class Vault:
    def __init__(self, key: str) -> None:
        try:
            self.fernet = Fernet(key.encode())
        except ValueError as exc:
            raise RuntimeError(
                "SIGNALOPS_SECRET_KEY is not a valid key. Create one with: "
                'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
            ) from exc

    @classmethod
    def from_env(cls) -> "Vault | None":
        key = os.getenv("SIGNALOPS_SECRET_KEY", "").strip()
        return cls(key) if key else None

    def seal(self, values: dict[str, str]) -> str:
        return self.fernet.encrypt(json.dumps(values, sort_keys=True).encode()).decode()

    def open(self, sealed: str) -> dict[str, str]:
        try:
            return json.loads(self.fernet.decrypt(sealed.encode()))
        except InvalidToken as exc:
            raise Unreadable() from exc


def check_webhook_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("The webhook URL must be an https address.")


def private_webhooks_allowed() -> bool:
    return os.getenv("SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS", "").strip().casefold() in ("1", "true", "yes", "on")


def check_public_webhook(url: str) -> None:
    """A URL saved through the app must reach a public address: without accounts, anyone who can open the app could
    otherwise aim deliveries (and Send test) at internal services. The operator's own env URL is not checked, and
    SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS=1 lifts this for self-hosters with an internal n8n."""
    check_webhook_url(url)
    if private_webhooks_allowed():
        return
    try:
        resolve_public_url(url)
    except ProviderError as exc:
        raise ValueError("The webhook URL must be a public https address on port 443. Set "
                         "SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS=1 to allow internal hosts.") from exc


class Integrations:
    """Resolves the webhook, HubSpot and Hunter client for a workspace. Clients are cached per saved value, so delivery
    status survives between requests and a change takes effect at once."""

    def __init__(self, store: Store, public: bool, hunter: bool = True) -> None:
        self.store = store
        self.hunter_allowed = hunter
        self.public = public
        self.vault = None if public else Vault.from_env()
        self.env = {} if public else {
            "webhook_url": os.getenv("SIGNALOPS_WEBHOOK_URL", "").strip(),
            "webhook_secret": os.getenv("SIGNALOPS_WEBHOOK_SECRET", "").strip(),
            "hubspot_token": os.getenv("HUBSPOT_TOKEN", "").strip(),
            "hunter_key": os.getenv("HUNTER_API_KEY", "").strip(),
        }
        if self.env.get("webhook_url"):
            check_webhook_url(self.env["webhook_url"])
        self.env_webhook = notify.Webhook.from_env() if self.env.get("webhook_url") else None
        self.env_hubspot = crm.HubSpot.from_env() if self.env.get("hubspot_token") else None
        # One client per workspace, replaced when its saved value changes, so the cache never outgrows the workspaces.
        self._webhooks: dict[str, tuple[str, notify.Webhook]] = {}
        self._hubspots: dict[str, tuple[str, crm.HubSpot]] = {}
        self._hunters: dict[str, Hunter] = {}
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()

    # ---- Saved values ----------------------------------------------------------------------

    def _read(self, workspace_id: str) -> tuple[dict[str, str], bool]:
        """(saved values, readable). Values sealed under another key read as none, so the workspace keeps working
        unconfigured and a new save replaces them, instead of every request failing."""
        sealed = self.store.integration(workspace_id)
        if not sealed or self.vault is None:
            return {}, True
        try:
            return self.vault.open(sealed), True
        except Unreadable:
            LOG.warning("Integrations for a workspace were sealed with another SIGNALOPS_SECRET_KEY; re-enter them.")
            return {}, False

    def saved(self, workspace_id: str) -> dict[str, str]:
        return self._read(workspace_id)[0]

    def save(self, workspace_id: str, changes: dict[str, str | None]) -> None:
        """Apply changes: None keeps a field, an empty string clears it. Saves are serialized, so two at once
        cannot drop each other's change."""
        if self.public:
            raise PermissionError("Integrations are off in the public demo.")
        if self.vault is None:
            raise VaultMissing()
        url = (changes.get("webhook_url") or "").strip()
        if url:
            check_public_webhook(url)  # Before the lock: it may resolve DNS.
        if not re.fullmatch(r"[\x21-\x7e]*", (changes.get("hunter_key") or "").strip()):
            raise ValueError("The Hunter key has characters a key cannot have. Copy it again from Hunter.")
        if (changes.get("hunter_key") or "").strip() and not self.hunter_allowed:
            raise ValueError("Hunter is not available on this server.")
        with self._save_lock:
            values = self.saved(workspace_id)
            for key in FIELDS:
                value = changes.get(key)
                if value is None:
                    continue
                value = value.strip()
                if value:
                    values[key] = value
                else:
                    values.pop(key, None)
            self.store.save_integration(workspace_id, self.vault.seal(values) if values else None)

    def resolved(self, workspace_id: str) -> dict[str, tuple[str, Source]]:
        """Each configured field with its value and where it came from."""
        if self.public:
            return {}
        own = self.saved(workspace_id)
        result: dict[str, tuple[str, Source]] = {key: (value, "workspace") for key, value in own.items() if value}
        if workspace_id == DEFAULT_WORKSPACE:
            for key in FIELDS:
                if key not in result and self.env.get(key):
                    result[key] = (self.env[key], "environment")
        if not self.hunter_allowed:
            result.pop("hunter_key", None)  # Saved, and not used.
        return result

    # ---- Clients ---------------------------------------------------------------------------

    def webhook(self, workspace_id: str) -> notify.Webhook | None:
        values = self.resolved(workspace_id)
        if "webhook_url" not in values:
            return None
        url, source = values["webhook_url"]
        secret = values.get("webhook_secret", ("", source))[0]
        if source == "environment" and self.env_webhook and self.env_webhook.secret == secret:
            return self.env_webhook
        key = url + "\n" + secret
        with self._lock:
            cached = self._webhooks.get(workspace_id)
            if cached and cached[0] == key:
                return cached[1]
            hook = notify.Webhook(url=url, secret=secret, public_only=source == "workspace" and not private_webhooks_allowed())
            self._webhooks[workspace_id] = (key, hook)
            return hook

    def hubspot(self, workspace_id: str) -> crm.HubSpot | None:
        values = self.resolved(workspace_id)
        if "hubspot_token" not in values:
            return None
        token, source = values["hubspot_token"]
        if source == "environment" and self.env_hubspot:
            return self.env_hubspot
        with self._lock:
            cached = self._hubspots.get(workspace_id)
            if cached and cached[0] == token:
                return cached[1]
            client = crm.HubSpot(token=token)
            self._hubspots[workspace_id] = (token, client)
            return client

    def hunter(self, workspace_id: str) -> Hunter | None:
        key = self.resolved(workspace_id).get("hunter_key", ("", ""))[0]
        if not key:
            return None
        with self._lock:
            client = self._hunters.get(workspace_id)
            if client is None or client.key != key:
                client = self._hunters[workspace_id] = Hunter(key=key)
            return client

    def status(self, workspace_id: str) -> dict[str, Any]:
        """What Settings shows. Never a secret: hosts, flags, sources and the last delivery."""
        values = self.resolved(workspace_id)
        hook, hubspot = self.webhook(workspace_id), self.hubspot(workspace_id)
        return {
            "can_store": self.vault is not None and not self.public,
            "public": self.public,
            "needs_reentry": not self._read(workspace_id)[1],
            "webhook": {
                "configured": hook is not None,
                "host": urlsplit(hook.url).hostname if hook else None,
                "signed": bool(hook and hook.secret),
                "source": values["webhook_url"][1] if hook else None,
                "secret_source": values["webhook_secret"][1] if "webhook_secret" in values else None,
                "last_status": hook.last_status if hook else None,
                "last_at": hook.last_at if hook else None,
            },
            "hubspot": {
                "configured": hubspot is not None,
                "source": values["hubspot_token"][1] if hubspot else None,
                **({k: v for k, v in hubspot.status().items() if k != "configured"} if hubspot else
                   {"last_status": None, "last_at": None, "last_error": None}),
            },
            "hunter": {"allowed": self.hunter_allowed and not self.public, "configured": "hunter_key" in values, "source": values["hunter_key"][1] if "hunter_key" in values else None},
        }
