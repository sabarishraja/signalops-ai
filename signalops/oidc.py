"""OpenID Connect, the parts SignalOps needs: discovery, the code exchange and checking an ID token.

Everything a provider sends is untrusted. Anyone can register a company and name a server of their own, so requests go
only to public addresses, and a valid token still proves nothing outside the email domains approved for that company
(see sso.py and docs/superpowers/specs/2026-12-25-sso-design.md).
"""

import base64
import http.client
import json
import re
import socket
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from .providers import ProviderError, _connect, _read, parse_public_url, resolve_public_url

TIME_LIMIT = 6.0  # Seconds for one whole request.
SKEW = 60  # Seconds two clocks may differ.
MAX_TOKEN = 20_000
ALGORITHMS = {"RS256": "RSA", "ES256": "EC"}
SLOTS = threading.BoundedSemaphore(8)  # Slow providers must not use up the server's threads.
GOOGLE = "https://accounts.google.com"
ENTRA_HOSTS = ("login.microsoftonline.com", "login.microsoftonline.us", "login.partner.microsoftonline.cn")
ENTRA_PERSONAL = "9188040d-6c67-4c5b-b112-36a304b66dad"  # The tenant of everyone's personal Microsoft accounts.


class Problem(Exception):
    """Why a sign-in or a setup failed: a code for the sign-in page, and the detail for the company's owner."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Provider:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    secret_in_body: bool


# ---- Requests ------------------------------------------------------------------------------------

def _cut(sock: socket.socket) -> None:
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def fetch_json(url: str, form: dict[str, str] | None = None, authorization: str = "") -> tuple[int, dict[str, Any]]:
    """GET, or POST a form, to a public https address. Redirects are not followed. Returns the status and the JSON object."""
    if urlsplit(url).scheme != "https":
        raise Problem("provider", "The provider's addresses must start with https.")
    if not SLOTS.acquire(timeout=TIME_LIMIT):
        raise Problem("provider", "Too many sign-ins are waiting for slow providers.")
    connection, timer = None, None
    try:
        target = resolve_public_url(url)
        deadline = time.monotonic() + TIME_LIMIT
        connection = _connect(target, TIME_LIMIT)
        # A socket's timeout restarts with every byte, so a slow drip could last for ever. This ends the request itself.
        timer = threading.Timer(max(0.0, deadline - time.monotonic()), _cut, [connection.sock])
        timer.daemon = True
        timer.start()
        headers = {"Host": target.host, "Accept": "application/json", "Accept-Encoding": "identity", "Connection": "close", "User-Agent": "SignalOps"}
        if authorization:
            headers["Authorization"] = authorization
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        connection.request("GET" if form is None else "POST", target.path, None if form is None else urlencode(form), headers)
        response = connection.getresponse()
        with response:
            status, body = response.status, _read(connection, response, deadline)
    except (ProviderError, OSError, http.client.HTTPException, ValueError) as exc:
        raise Problem("provider", f"{urlsplit(url).hostname} could not be reached at a public address in time.") from exc
    finally:
        if timer:
            timer.cancel()
        if connection:
            connection.close()
        SLOTS.release()
    if 300 <= status < 400:
        raise Problem("provider", f"{target.host} answered with a redirect, which is not followed.")
    return status, _object(body, target.host)


def _object(body: bytes | str, source: str) -> dict[str, Any]:
    try:
        found = json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise Problem("provider", f"{source} did not send valid JSON.") from exc
    if not isinstance(found, dict):
        raise Problem("provider", f"{source} did not send a JSON object.")
    return found


# ---- Discovery -----------------------------------------------------------------------------------

def entra_tenant(issuer: str) -> str | None:
    """The tenant an Entra ID issuer belongs to, or None for any other issuer and for the shared ones."""
    parts = urlsplit(issuer)
    match = re.fullmatch(r"/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/v2\.0", parts.path)
    return match.group(1) if match and parts.netloc in ENTRA_HOSTS and match.group(1) != ENTRA_PERSONAL else None


def check_issuer(issuer: str) -> None:
    parts = urlsplit(issuer)
    if parts.scheme != "https" or parts.query or parts.fragment:
        raise Problem("provider", "The issuer must be an https address, copied exactly from your provider.")
    try:
        parse_public_url(issuer)
    except ProviderError as exc:
        raise Problem("provider", "The issuer must be a public https address.") from exc
    if parts.netloc.casefold() in ENTRA_HOSTS and not entra_tenant(issuer):
        raise Problem("provider", "Use the issuer of your own Entra ID tenant: https://login.microsoftonline.com/<tenant id>/v2.0.")


def discover(issuer: str) -> Provider:
    """Read a provider's published configuration. Its issuer must be the one that was asked for."""
    check_issuer(issuer)
    status, found = fetch_json(issuer.rstrip("/") + "/.well-known/openid-configuration")
    if status != 200:
        raise Problem("provider", f"The issuer has no OpenID Connect configuration (it answered {status}).")
    named = found.get("issuer")
    if not isinstance(named, str) or named.rstrip("/") != issuer.rstrip("/"):
        raise Problem("provider", "The provider names a different issuer than the one entered. Copy it exactly from your provider.")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        url = found.get(key)
        try:
            if not isinstance(url, str) or parse_public_url(url)[0] != "https":
                raise ProviderError()
        except ProviderError as exc:
            raise Problem("provider", f"The provider's {key} is not a public https address.") from exc
    algorithms = found.get("id_token_signing_alg_values_supported")
    if isinstance(algorithms, list) and not any(name in ALGORITHMS for name in algorithms if isinstance(name, str)):
        raise Problem("provider", "The provider does not sign with RS256 or ES256.")
    methods = found.get("token_endpoint_auth_methods_supported")
    methods = methods if isinstance(methods, list) else ["client_secret_basic"]  # The standard's default.
    if not {"client_secret_post", "client_secret_basic"} & {name for name in methods if isinstance(name, str)}:
        raise Problem("provider", "The provider does not accept a client secret.")
    return Provider(named, found["authorization_endpoint"], found["token_endpoint"], found["jwks_uri"], "client_secret_post" in methods)


def exchange(provider: Provider, client_id: str, secret: str, code: str, verifier: str, redirect_uri: str) -> str:
    """Trade the code for an ID token."""
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri, "client_id": client_id, "code_verifier": verifier}
    authorization = ""
    if provider.secret_in_body:
        form["client_secret"] = secret
    else:
        pair = f"{quote(client_id, safe='')}:{quote(secret, safe='')}"
        authorization = "Basic " + base64.b64encode(pair.encode()).decode()
    status, found = fetch_json(provider.token_endpoint, form, authorization)
    if status != 200:
        error = found.get("error")
        reason = f" ({error})" if isinstance(error, str) and re.fullmatch(r"[a-z_]{1,40}", error) else ""
        raise Problem("provider", f"The provider refused the sign-in code{reason}. Check the client ID and secret.")
    token = found.get("id_token")
    if not isinstance(token, str):
        raise Problem("provider", "The provider sent no ID token.")
    return token


# ---- The ID token --------------------------------------------------------------------------------

def _bytes(value: Any) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise Problem("token", "The ID token or its key is malformed.")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except ValueError as exc:
        raise Problem("token", "The ID token or its key is malformed.") from exc


def _part(value: str) -> dict[str, Any]:
    try:
        return _object(_bytes(value), "The ID token")
    except Problem as exc:
        raise Problem("token", "The ID token is malformed.") from exc


def _key(keys: dict[str, Any], algorithm: str, kid: Any) -> dict[str, Any]:
    """The one published key that may have signed this token."""
    listed = keys.get("keys")
    fits = [key for key in (listed if isinstance(listed, list) else []) if isinstance(key, dict)
            and key.get("kty") == ALGORITHMS[algorithm] and key.get("use", "sig") == "sig" and key.get("alg", algorithm) == algorithm
            and (kid is None or key.get("kid") == kid)]
    if len(fits) != 1:
        raise Problem("token", "The ID token is not signed by one of the provider's published keys.")
    return fits[0]


def _check_signature(algorithm: str, key: dict[str, Any], signed: bytes, signature: bytes) -> None:
    try:
        if algorithm == "RS256":
            modulus, exponent = int.from_bytes(_bytes(key.get("n"))), int.from_bytes(_bytes(key.get("e")))
            if not 2048 <= modulus.bit_length() <= 8192 or exponent.bit_length() > 32:
                raise Problem("token", "The provider's signing key has an unsafe size.")
            rsa.RSAPublicNumbers(exponent, modulus).public_key().verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
        else:
            if key.get("crv") != "P-256" or len(signature) != 64:
                raise Problem("token", "The ID token's signature is not valid.")
            point = ec.EllipticCurvePublicNumbers(int.from_bytes(_bytes(key.get("x"))), int.from_bytes(_bytes(key.get("y"))), ec.SECP256R1())
            pair = encode_dss_signature(int.from_bytes(signature[:32]), int.from_bytes(signature[32:]))
            point.public_key().verify(pair, signed, ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError) as exc:
        raise Problem("token", "The ID token's signature is not valid.") from exc


def _time(claims: dict[str, Any], name: str) -> float:
    value = claims.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Problem("token", f"The ID token has no valid {name}.")
    return value


def check_id_token(token: str, keys: dict[str, Any], issuer: str, client_id: str, nonce: str, at: float) -> dict[str, Any]:
    """The claims of an ID token made for this sign-in, or a Problem. The token picks a key, never how strictly it is checked."""
    parts = token.split(".")
    if len(token) > MAX_TOKEN or len(parts) != 3:
        raise Problem("token", "The ID token is malformed.")
    header = _part(parts[0])
    algorithm = header.get("alg")
    if not isinstance(algorithm, str) or algorithm not in ALGORITHMS or "crit" in header:
        raise Problem("token", "The ID token must be signed with RS256 or ES256.")
    _check_signature(algorithm, _key(keys, algorithm, header.get("kid")), f"{parts[0]}.{parts[1]}".encode(), _bytes(parts[2]))
    claims = _part(parts[1])
    if claims.get("iss") != issuer:
        raise Problem("token", "The ID token comes from another issuer.")
    audience = claims.get("aud")
    audience = audience if isinstance(audience, list) else [audience]
    if client_id not in audience or claims.get("azp", client_id) != client_id or (len(audience) > 1 and "azp" not in claims):
        raise Problem("token", "The ID token was made for another application.")
    if not _time(claims, "exp") > at - SKEW:
        raise Problem("token", "The ID token has expired.")
    if not _time(claims, "iat") <= at + SKEW or ("nbf" in claims and not _time(claims, "nbf") <= at + SKEW):
        raise Problem("token", "The ID token is dated in the future. Check the provider's clock.")
    if claims.get("nonce") != nonce:
        raise Problem("token", "The ID token belongs to another sign-in.")
    return claims


def check_email_is_verified(claims: dict[str, Any], issuer: str, domains: set[str]) -> None:
    """The provider must vouch for the address. The caller checks separately that its domain is approved.

    Entra ID never sends `email_verified`, and its administrators can type any address. That is safe here only because
    the issuer is a single tenant that this company configured, and only this company's approved domains count.
    Google has one issuer for everyone, and a personal account can carry a work address. Only Workspace accounts have `hd`.
    """
    if "email_verified" in claims:
        if claims["email_verified"] is not True:
            raise Problem("email", "The provider says this person's email address is not verified.")
    elif entra_tenant(issuer) is None:
        raise Problem("email", "The provider did not say whether the email address is verified (email_verified).")
    if entra_tenant(issuer) and "xms_edov" in claims and claims["xms_edov"] not in (True, "1", "true"):
        raise Problem("email", "Entra ID says the domain of this email address is not verified.")
    if issuer == GOOGLE and str(claims.get("hd")) not in domains:
        raise Problem("email", "This Google account is not managed by the company's Google Workspace.")
