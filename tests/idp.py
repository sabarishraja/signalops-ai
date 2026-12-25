"""A fake OpenID Connect provider with its own generated keys. Nothing here uses the network: `fetch` stands in for
`oidc.fetch_json`. The authorization code carries what the ID token will say, so a test decides every claim."""

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

ISSUER = "https://login.acme-idp.example"
CLIENT_ID, SECRET = "signalops-client", "s3cret-value"


def b64(value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def number(value, size=None):
    return b64(value.to_bytes(size or (value.bit_length() + 7) // 8))


class FakeIdp:
    def __init__(self, issuer=ISSUER):
        self.issuer = issuer
        self.rsa = rsa.generate_private_key(65537, 2048)
        self.ec = ec.generate_private_key(ec.SECP256R1())
        self.algorithm, self.kid = "RS256", "k1"
        self.signing_key = None  # Set to sign with a key the provider never published.
        self.metadata = {}  # Changes to the discovery document.
        self.requests = []

    # ---- What the server fetches -----------------------------------------------------------

    def fetch(self, url, form=None, authorization=""):
        self.requests.append((url, form, authorization))
        path = url.removeprefix(self.issuer.rstrip("/"))
        if path == "/.well-known/openid-configuration":
            return 200, {"issuer": self.issuer, "authorization_endpoint": self.issuer + "/authorize", "token_endpoint": self.issuer + "/token",
                         "jwks_uri": self.issuer + "/keys", "token_endpoint_auth_methods_supported": ["client_secret_post"]} | self.metadata
        if path == "/keys":
            return 200, self.keys()
        assert path == "/token", url
        asked = json.loads(base64.urlsafe_b64decode(form["code"] + "=="))
        challenge = b64(hashlib.sha256(form["code_verifier"].encode()).digest())
        if form.get("client_secret") != SECRET or form["client_id"] != CLIENT_ID or challenge != asked["challenge"]:
            return 400, {"error": "invalid_client"}
        return 200, {"id_token": self.token(asked["claims"]), "access_token": "unused"}

    def keys(self):
        first, point = self.rsa.public_key().public_numbers(), self.ec.public_key().public_numbers()
        return {"keys": [{"kty": "RSA", "use": "sig", "kid": "k1", "n": number(first.n), "e": number(first.e)},
                         {"kty": "EC", "use": "sig", "kid": "k2", "crv": "P-256", "x": number(point.x, 32), "y": number(point.y, 32)}]}

    def token(self, claims):
        signed = b64({"alg": self.algorithm, "kid": self.kid, "typ": "JWT"}) + "." + b64(claims)
        if self.algorithm == "none":
            return signed + "."
        if self.algorithm == "HS256":  # The old trick: the published key used as a shared secret.
            public = json.dumps(self.keys()["keys"][0]).encode()
            return signed + "." + b64(hmac.new(public, signed.encode(), hashlib.sha256).digest())
        if self.algorithm == "ES256":
            r, s = decode_dss_signature((self.signing_key or self.ec).sign(signed.encode(), ec.ECDSA(hashes.SHA256())))
            return signed + "." + b64(r.to_bytes(32) + s.to_bytes(32))
        return signed + "." + b64((self.signing_key or self.rsa).sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256()))

    # ---- What the person's browser does ----------------------------------------------------

    def answer(self, url, email, **change):
        """The callback path the provider sends the browser to, after `email` signs in there. None drops a claim."""
        asked = {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}
        assert asked["code_challenge_method"] == "S256" and asked["response_type"] == "code"
        at = int(time.time())
        claims = {"iss": self.issuer, "aud": asked["client_id"], "sub": "u1", "iat": at, "exp": at + 300, "nonce": asked["nonce"],
                  "email": email, "email_verified": True, "name": "Bo Berg"} | change
        code = b64({"claims": {key: value for key, value in claims.items() if value is not None}, "challenge": asked["code_challenge"]})
        return f"{urlsplit(asked['redirect_uri']).path}?code={code}&state={asked['state']}"
