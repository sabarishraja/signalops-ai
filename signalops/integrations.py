"""Per-workspace integrations: each client workspace has its own webhook and HubSpot token.

Tokens are stored encrypted (Fernet) under SIGNALOPS_SECRET_KEY, so a copied or backed-up database reveals none.
The default workspace falls back to the environment variables, as before workspaces existed. Other workspaces never
do, so one client's approvals cannot reach the operator's own Slack or CRM by accident. Public mode has none.
"""

import json
import os
import threading
from typing import Any, Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from . import crm, notify
from .store import DEFAULT_WORKSPACE, Store

FIELDS = ("webhook_url", "webhook_secret", "hubspot_token")
Source = Literal["workspace", "environment"]


class VaultMissing(Exception):
    """No SIGNALOPS_SECRET_KEY, so tokens cannot be stored."""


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
            raise RuntimeError("Stored integrations were sealed with a different SIGNALOPS_SECRET_KEY.") from exc


def check_webhook_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("The webhook URL must be an https address.")


class Integrations:
    """Resolves the webhook and HubSpot client for a workspace. Clients are cached per saved value, so delivery
    status survives between requests and a change takes effect at once."""

    def __init__(self, store: Store, public: bool) -> None:
        self.store = store
        self.public = public
        self.vault = None if public else Vault.from_env()
        self.env = {} if public else {
            "webhook_url": os.getenv("SIGNALOPS_WEBHOOK_URL", "").strip(),
            "webhook_secret": os.getenv("SIGNALOPS_WEBHOOK_SECRET", "").strip(),
            "hubspot_token": os.getenv("HUBSPOT_TOKEN", "").strip(),
        }
        if self.env.get("webhook_url"):
            check_webhook_url(self.env["webhook_url"])
        self.env_webhook = notify.Webhook.from_env() if self.env.get("webhook_url") else None
        self.env_hubspot = crm.HubSpot.from_env() if self.env.get("hubspot_token") else None
        self._webhooks: dict[tuple[str, str], notify.Webhook] = {}
        self._hubspots: dict[tuple[str, str], crm.HubSpot] = {}
        self._lock = threading.Lock()

    # ---- Saved values ----------------------------------------------------------------------

    def saved(self, workspace_id: str) -> dict[str, str]:
        sealed = self.store.integration(workspace_id)
        if not sealed or self.vault is None:
            return {}
        return self.vault.open(sealed)

    def save(self, workspace_id: str, changes: dict[str, str | None]) -> None:
        """Apply changes: None keeps a field, an empty string clears it."""
        if self.public:
            raise PermissionError("Integrations are off in the public demo.")
        if self.vault is None:
            raise VaultMissing()
        values = self.saved(workspace_id)
        for key in FIELDS:
            value = changes.get(key)
            if value is None:
                continue
            value = value.strip()
            if key == "webhook_url" and value:
                check_webhook_url(value)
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
        with self._lock:
            return self._webhooks.setdefault((workspace_id, url + "\n" + secret), notify.Webhook(url=url, secret=secret))

    def hubspot(self, workspace_id: str) -> crm.HubSpot | None:
        values = self.resolved(workspace_id)
        if "hubspot_token" not in values:
            return None
        token, source = values["hubspot_token"]
        if source == "environment" and self.env_hubspot:
            return self.env_hubspot
        with self._lock:
            return self._hubspots.setdefault((workspace_id, token), crm.HubSpot(token=token))

    def status(self, workspace_id: str) -> dict[str, Any]:
        """What Settings shows. Never a secret: hosts, flags, sources and the last delivery."""
        values = self.resolved(workspace_id)
        hook, hubspot = self.webhook(workspace_id), self.hubspot(workspace_id)
        return {
            "can_store": self.vault is not None and not self.public,
            "public": self.public,
            "webhook": {
                "configured": hook is not None,
                "host": urlsplit(hook.url).hostname if hook else None,
                "signed": bool(hook and hook.secret),
                "source": values["webhook_url"][1] if hook else None,
                "last_status": hook.last_status if hook else None,
                "last_at": hook.last_at if hook else None,
            },
            "hubspot": {
                "configured": hubspot is not None,
                "source": values["hubspot_token"][1] if hubspot else None,
                **({k: v for k, v in hubspot.status().items() if k != "configured"} if hubspot else
                   {"last_status": None, "last_at": None, "last_error": None}),
            },
        }
