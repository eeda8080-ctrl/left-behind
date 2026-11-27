# -*- coding: utf-8 -*-
"""OPTIONAL Microsoft Entra ID (Azure AD) sign-in.

QMS PRO never needs Microsoft: the normal username/password login always works.

* REAL mode (experimental, needs university approval): set MS_TENANT_ID and
  MS_CLIENT_ID (a "public client" app registration with redirect URI
  http://localhost). The desktop client opens the Microsoft sign-in page with
  MSAL; the resulting ID token is verified (signature, audience, issuer, expiry)
  with PyJWT against Microsoft's published keys, and the email is mapped to an
  EXISTING QMS PRO account. No secrets are stored in code - public clients need none.
* DEMO mode: only inside the demo environment. It is clearly labelled
  "DEMO ONLY - simulated". No Microsoft server is contacted and it is NOT
  authentication; it simply signs in one of the demo accounts.
"""
import os

from .core import QMSError


class MicrosoftConfig:
    def __init__(self, tenant_id="", client_id="", allowed_domain=""):
        self.tenant_id = tenant_id.strip()
        self.client_id = client_id.strip()
        self.allowed_domain = allowed_domain.strip().lower()

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("MS_TENANT_ID", ""), os.environ.get("MS_CLIENT_ID", ""),
                   os.environ.get("MS_ALLOWED_DOMAIN", ""))

    @property
    def configured(self):
        return bool(self.tenant_id and self.client_id)

    @property
    def authority(self):
        return "https://login.microsoftonline.com/%s" % self.tenant_id

    def status(self):
        if not self.configured:
            return {"configured": False, "message": "Microsoft sign-in is not configured (MS_TENANT_ID / "
                                                    "MS_CLIENT_ID are empty). Normal login is unaffected."}
        missing = [m for m in ("msal", "jwt") if not _importable(m)]
        if missing:
            return {"configured": False, "message": "Microsoft sign-in is configured but needs: pip install %s"
                                                    % " ".join("PyJWT" if m == "jwt" else m for m in missing)}
        return {"configured": True, "message": "Microsoft Entra ID sign-in is configured for tenant %s "
                                               "(experimental)." % self.tenant_id}


def _importable(name):
    try:
        __import__(name)
        return True
    except ImportError:
        return False


def interactive_token(config):
    """Open the Microsoft sign-in page (system browser) and return the raw ID token."""
    if not config.configured:
        raise QMSError("Microsoft sign-in is not configured.")
    try:
        import msal
    except ImportError:
        raise QMSError("Microsoft sign-in needs the 'msal' package (pip install msal).")
    app = msal.PublicClientApplication(config.client_id, authority=config.authority)
    result = app.acquire_token_interactive(scopes=["User.Read"], prompt="select_account")
    if "id_token" not in result:
        raise QMSError("Microsoft sign-in was cancelled or failed: %s" % result.get("error_description",
                                                                                   result.get("error", "unknown")))
    return result["id_token"]


def verify_id_token(config, token):
    """Verify a Microsoft ID token and return its claims (raises QMSError when invalid)."""
    if not config.configured:
        raise QMSError("Microsoft sign-in is not configured on this server.")
    try:
        import jwt
        from jwt import PyJWKClient
    except ImportError:
        raise QMSError("Verifying Microsoft tokens needs PyJWT (pip install PyJWT[crypto]).")
    try:
        keys = PyJWKClient("%s/discovery/v2.0/keys" % config.authority)
        key = keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=["RS256"], audience=config.client_id,
                            issuer="%s/v2.0" % config.authority)
    except Exception as exc:
        raise QMSError("The Microsoft token could not be verified (%s)." % exc.__class__.__name__)
    email = (claims.get("preferred_username") or claims.get("email") or "").lower()
    if config.allowed_domain and not email.endswith("@" + config.allowed_domain):
        raise QMSError("Only %s accounts may sign in with Microsoft." % config.allowed_domain)
    return claims
