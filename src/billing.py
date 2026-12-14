"""How a run pays for OpenAI text requests: a ChatGPT plan sign-in or an API key.

The ChatGPT plan uses Sign in with ChatGPT: an OAuth authorization code with PKCE, answered on a
loopback address. The tokens live in CREDENTIALS, never in .env; .env holds only the choice made in
--setup (SCRIBE_BILLING). The access token lasts one hour, and the refresh token is single-use and
rotates on every refresh, so a refresh runs under a file lock and re-reads the file first.
"""
from __future__ import annotations

import base64
import contextlib
import errno
import fcntl
import hashlib
import hmac
import http.client
import http.server
import io
import json
import os
import re
import secrets
import select
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from typing import Literal, NamedTuple, NotRequired, TypedDict, cast

import core
import openai_api

ENV_NAME = "SCRIBE_BILLING"
CREDENTIALS = Path.home() / ".config" / "scribe" / "chatgpt.json"
USAGE_URL = "https://chatgpt.com/settings/usage"
API_BILLING_URL = "https://platform.openai.com/settings/organization/billing/overview"
PLACEHOLDER_KEYS = ("PASTE_API_KEY_HERE", "your-api-key", "sk-...")
Choice = Literal["chatgpt-plan", "api-key", "none"]
CHOICES: tuple[Choice, ...] = ("chatgpt-plan", "api-key", "none")

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = ISSUER + "/api/accounts/authorize"
TOKEN_URL = ISSUER + "/api/accounts/oauth/token"
OPENID_CONFIGURATION_URL = ISSUER + "/.well-known/openid-configuration"
API_RESOURCE = "https://api.openai.com/v1"
MODELS_URL = API_RESOURCE + "/models"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"  # without it a sign-in cannot spend plan usage
DYNAMIC_CLIENT = "dynamic_agent_client"  # the client id of a first registration; OpenAI issues the real one
AGENT_NAME = "Scribe"
HOST = "127.0.0.1"  # not localhost: the registered redirect names the address
PORT = 1455
CALLBACK_PATH = "/auth/callback"
SIGN_IN_SECONDS = 600
REFRESH_MARGIN = 300  # refresh an access token that has less than five minutes left
CLOCK_SKEW = 60
USER_AGENT = "Scribe"
UNUSABLE_REFRESH = frozenset({"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
                              "refresh_token_invalidated", "refresh_token_reused"})
# The default models of the text stages, which a ChatGPT account may not offer. Kept here rather than
# imported: billing depends only on core and openai_api. tests/test_billing.py compares them.
PLAN_CHECK_MODEL = "gpt-6-luna"
MODELS_LABEL = "Models for this account: "
MODELS_LINE_TIMEOUT = 10  # seconds a run waits for the list at its start before going on without the line
# Each with the stages that use it and what to do when the account lacks it.
DEFAULT_MODELS = {"gpt-6.2-sol": ("summaries and reconciliation", "choose another with --summarize-model"),
                  "gpt-6.3-astra": ("the debate judge", "choose another with --judge-model"),
                  "gpt-6-luna": ("YouTube comment filtering", "those requests will fail")}
# SHA-256 DigestInfo prefix of an RSASSA-PKCS1-v1_5 signature (RFC 8017, section 9.2).
SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
EXPIRED = "ChatGPT sign-in expired. Run ./scribe.sh --setup to sign in again."
NO_SIGN_IN = "No ChatGPT sign-in is saved. Run ./scribe.sh --setup to sign in."
UNCHANGED = "No choice was saved. Run ./scribe.sh --setup again to choose how to pay."
CALLBACK_PAGE = (b"<!doctype html><meta charset='utf-8'><title>Scribe</title>"
                 b"<p>Scribe received the sign-in. You can close this tab and return to the terminal.</p>")


class Status(NamedTuple):
    """What pays for this installation, from local facts only: no network request."""
    choice: Choice | None  # SCRIBE_BILLING; None when it is unset
    source: openai_api.BillingSource | None  # what pays for text requests; None when nothing can
    account: str  # masked e-mail of the ChatGPT sign-in; "" without one
    api_key: bool  # OPENAI_API_KEY holds a usable key


class Credentials(TypedDict):
    """`~/.config/scribe/chatgpt.json`. Signing out keeps only the two registration fields."""
    ext_agent_host_id: NotRequired[str]  # this installation, created once before the first sign-in
    client_id: NotRequired[str]  # issued by OpenAI at the first sign-in
    access_token: NotRequired[str]
    refresh_token: NotRequired[str]
    id_token: NotRequired[str]
    token_type: NotRequired[str]
    expires_in: NotRequired[int]  # seconds the access token lasts from saved_at
    saved_at: NotRequired[int]  # Unix time the tokens were received
    scopes: NotRequired[list[str]]
    subject: NotRequired[str]
    email: NotRequired[str]
    issuer: NotRequired[str]


CREDENTIAL_TYPES: dict[str, type] = {
    "ext_agent_host_id": str, "client_id": str, "access_token": str, "refresh_token": str, "id_token": str,
    "token_type": str, "expires_in": int, "saved_at": int, "scopes": list, "subject": str, "email": str,
    "issuer": str}


class SignInExpired(core.AppError):
    """The saved sign-in can no longer be refreshed; only a new sign-in in --setup helps."""


def api_key() -> str:
    """The OpenAI API key from the environment; "" for a missing key or a placeholder."""
    key = os.getenv("OPENAI_API_KEY", "").strip()
    return "" if key in PLACEHOLDER_KEYS else key


def choice() -> Choice | None:
    """The billing source chosen in --setup, or None when SCRIBE_BILLING is unset."""
    value = os.getenv(ENV_NAME, "").strip().lower()
    return value if value in CHOICES else None


def mask_email(email: str) -> str:
    """The first character, asterisks and the domain: a***@example.com. "" without an address."""
    local, at, domain = email.strip().rpartition("@")
    if not at or not local:
        return "***" if email.strip() else ""
    return f"{local[0]}***@{domain}"


# --- The credentials file ---

def load_credentials() -> Credentials:
    """The saved record; fields of an unexpected type are left out, and a missing file is an empty record."""
    saved = core.read_json(CREDENTIALS)
    if not isinstance(saved, dict):
        return {}
    record = {name: value for name, value in saved.items()
              if name in CREDENTIAL_TYPES and type(value) is CREDENTIAL_TYPES[name]}
    if not all(isinstance(scope, str) for scope in record.get("scopes", [])):
        del record["scopes"]
    credentials = cast(Credentials, record)  # each field's type is checked above
    remember_secrets(credentials)
    return credentials


def remember_secrets(record: Credentials) -> None:
    """Name the tokens to core.redacted, so none reaches a message or a diagnostics file."""
    for token in (record.get("access_token"), record.get("refresh_token"), record.get("id_token")):
        core.add_secret(token or "")


def save_credentials(record: Credentials) -> None:
    """Write the record readable by its owner only, through a temporary file, so no reader sees half of it."""
    remember_secrets(record)
    CREDENTIALS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix="." + CREDENTIALS.name + ".", dir=CREDENTIALS.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(record, file, indent=1)
        os.replace(temporary, CREDENTIALS)
    finally:
        Path(temporary).unlink(missing_ok=True)


@contextlib.contextmanager
def credentials_lock() -> Generator[None]:
    """Exclusive among processes: the recording monitor and a manual run may refresh at the same time."""
    CREDENTIALS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(CREDENTIALS.with_name(CREDENTIALS.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # closing releases the lock


def signed_in(record: Credentials) -> bool:
    return bool(record.get("access_token") and record.get("refresh_token") and record.get("client_id"))


def forget_tokens(record: Credentials) -> None:
    """Delete the tokens and keep the registration, which the next sign-in reuses. Call under the lock."""
    kept: Credentials = {}
    if "ext_agent_host_id" in record:
        kept["ext_agent_host_id"] = record["ext_agent_host_id"]
    if "client_id" in record:
        kept["client_id"] = record["client_id"]
    save_credentials(kept)


def fresh(record: Credentials) -> bool:
    """The access token has more than REFRESH_MARGIN seconds left."""
    expires = record.get("saved_at", 0) + record.get("expires_in", 0)
    return expires - REFRESH_MARGIN > time.time()


# --- HTTP ---

def http_json(url: str, *, form: Mapping[str, str] | None = None, bearer: str = "",
              timeout: float = 60) -> tuple[int, object]:
    """One request: a form POST when `form` is given, else a GET. The HTTP status and the JSON body.

    A body that is empty or not JSON is {}. Network failures raise OSError or HTTPException.
    """
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    request = urllib.request.Request(url, data=data, headers=headers, method="GET" if form is None else "POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=core.ssl_context()) as response:
            return int(response.status), json_body(response.read())
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json_body(exc.read())
        except (OSError, http.client.HTTPException):
            return exc.code, {}
        finally:
            exc.close()


def json_body(raw: bytes) -> object:
    try:
        return json.loads(raw) if raw.strip() else {}
    except ValueError:
        return {}


def error_code(body: object) -> str:
    """The error code of an OAuth (`error`: str) or API (`error.code`) body, reduced to safe characters."""
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        error = error.get("code")
    return re.sub(r"[^A-Za-z0-9_.-]", "", error)[:80] if isinstance(error, str) else ""


NETWORK_ERRORS = (OSError, http.client.HTTPException)


def openid_endpoint(name: str) -> str:
    """An https URL that OpenAI's OpenID configuration names, for example `jwks_uri`."""
    try:
        status, body = http_json(OPENID_CONFIGURATION_URL)
    except NETWORK_ERRORS:
        raise core.AppError("Could not reach OpenAI's sign-in service. Check the connection and try again.") from None
    url = body.get(name) if isinstance(body, dict) else None
    if status != 200 or not isinstance(url, str) or not url.startswith("https://"):
        raise core.AppError(f"OpenAI's sign-in configuration has no usable {name}.")
    return url


# --- ID token ---

def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def verify_id_token(token: str, keys: object, *, client_id: str, nonce: str,
                    now: float | None = None) -> dict[str, object]:
    """The claims of an RS256 ID token whose signature, issuer, audience, expiry and nonce are valid.

    `keys` is a JWKS document. Raises ValueError naming what failed; never includes the token.
    """
    try:
        header_part, claims_part, signature_part = token.split(".")
        header: object = json.loads(b64url_decode(header_part))
        claims: object = json.loads(b64url_decode(claims_part))
        signature = b64url_decode(signature_part)
    except ValueError:
        raise ValueError("the ID token is malformed") from None
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise ValueError("the ID token is malformed")
    claims = cast(dict[str, object], claims)  # a JSON object; each claim is checked below
    if header.get("alg") != "RS256":
        raise ValueError("the ID token is not signed with RS256")
    entries = keys.get("keys") if isinstance(keys, dict) else None
    key = next((entry for entry in entries or [] if isinstance(entry, dict) and entry.get("kid") == header.get("kid")
                and entry.get("kty") == "RSA" and entry.get("use", "sig") == "sig"), None)
    if key is None or not isinstance(key.get("n"), str) or not isinstance(key.get("e"), str):
        raise ValueError("OpenAI's signing key for the ID token was not found")
    try:
        modulus = int.from_bytes(b64url_decode(key["n"]), "big")
        exponent = int.from_bytes(b64url_decode(key["e"]), "big")
    except ValueError:
        raise ValueError("OpenAI's signing key is malformed") from None
    size = (modulus.bit_length() + 7) // 8
    value = int.from_bytes(signature, "big")
    if len(signature) != size or value >= modulus or size < len(SHA256_DIGEST_INFO) + 32 + 11:
        raise ValueError("the ID token signature is invalid")
    # RSASSA-PKCS1-v1_5 verification: the signature to the public exponent is the padded digest.
    digest = SHA256_DIGEST_INFO + hashlib.sha256(f"{header_part}.{claims_part}".encode("ascii")).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    if not hmac.compare_digest(pow(value, exponent, modulus).to_bytes(size, "big"), expected):
        raise ValueError("the ID token signature is invalid")
    audience = claims.get("aud")
    if claims.get("iss") != ISSUER:
        raise ValueError("the ID token has another issuer")
    if client_id not in (audience if isinstance(audience, list) else [audience]):
        raise ValueError("the ID token was issued for another app")
    expiry = claims.get("exp")
    if type(expiry) not in (int, float) or cast(float, expiry) + CLOCK_SKEW < (time.time() if now is None else now):
        raise ValueError("the ID token has expired")
    if claims.get("nonce") != nonce:
        raise ValueError("the ID token does not belong to this sign-in")
    return claims


# --- Sign-in ---

class CallbackServer(http.server.HTTPServer):
    """The loopback listener; it keeps the query of the first callback that carries this sign-in's state."""
    query: dict[str, str] | None = None
    state = ""  # set by wait_for_callback; any other request is refused and the wait goes on


def same_state(value: str | None, state: str) -> bool:
    """Whether a callback belongs to this sign-in; compared in constant time."""
    return value is not None and hmac.compare_digest(value.encode("utf-8", "surrogateescape"), state.encode("utf-8"))


class CallbackHandler(http.server.BaseHTTPRequestHandler):
    timeout = 10  # a connection that sends nothing must not block the wait

    def do_GET(self) -> None:
        parts = urllib.parse.urlsplit(self.path)
        if parts.path != CALLBACK_PATH:
            self.send_error(404)
            return
        server = cast(CallbackServer, self.server)
        fields = query_fields(parts.query)
        if not same_state(fields.get("state"), server.state):
            # A browser prefetch, an old tab or another local program: not this sign-in's answer.
            self.send_error(400)
            return
        server.query = fields
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(CALLBACK_PAGE)))
        self.end_headers()
        self.wfile.write(CALLBACK_PAGE)

    def log_message(self, format: str, *args: object) -> None:
        """Log nothing: the query holds the authorization code."""


def query_fields(query: str) -> dict[str, str]:
    return {name: values[0] for name, values in urllib.parse.parse_qs(query).items()}


def pasted_callback(text: str, state: str) -> dict[str, str] | None:
    """The fields of this sign-in's callback address, pasted from a browser's address bar; None for anything else."""
    parts = urllib.parse.urlsplit(text.strip())
    if not parts.path.endswith(CALLBACK_PATH):
        return None
    fields = query_fields(parts.query)
    return fields if same_state(fields.get("state"), state) else None


def listen() -> CallbackServer:
    try:
        return CallbackServer((HOST, PORT), CallbackHandler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise core.AppError(f"Port {PORT} on this computer is in use, so the sign-in cannot receive its answer. "
                                "Close the program that uses it, for example another sign-in, "
                                "and run ./scribe.sh --setup again.") from None
        raise core.AppError(f"Cannot listen for the sign-in on {HOST}:{PORT}: {exc.strerror or exc}.") from None


def wait_for_callback(server: CallbackServer, deadline: float, state: str) -> dict[str, str] | None:
    """This sign-in's callback from the browser, or its address pasted into the terminal; None after the deadline.

    A callback with another `state` is refused and the wait goes on. Standard input is read from its
    descriptor: a text wrapper would buffer pasted lines out of select's sight.
    """
    server.state = state
    listener = server.fileno()
    try:
        terminal: int | None = int(sys.stdin.fileno())
    except (AttributeError, ValueError, OSError):  # no usable standard input: wait for the browser only
        terminal = None
    pending = b""
    while (remaining := deadline - time.monotonic()) > 0:
        watched = [listener] if terminal is None else [listener, terminal]
        try:
            readable = select.select(watched, [], [], min(remaining, 1.0))[0]
        except (ValueError, OSError):
            terminal = None
            continue
        if listener in readable:
            server.handle_request()
            if server.query is not None:
                return server.query
        if terminal is not None and terminal in readable:
            chunk = os.read(terminal, 65536)
            if not chunk:
                terminal, chunk = None, b"\n"  # end of input: the last line needs no newline
            pending += chunk
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                text = line.decode("utf-8", "replace")
                if (fields := pasted_callback(text, state)) is not None:
                    return fields
                if text.strip():
                    core.say(f"That is not the sign-in address. Paste the whole address that starts with "
                             f"http://{HOST}:{PORT}{CALLBACK_PATH}")
    return None


def open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except (webbrowser.Error, OSError):
        pass  # the URL is printed; the user opens it


def callback_client(callback: Mapping[str, str], state: str, issued: str) -> str:
    """The issued client id after checking the callback; core.AppError for a failed or foreign answer."""
    if callback.get("state") != state:
        raise core.AppError("Sign-in failed: the answer does not belong to this sign-in. "
                            "Run ./scribe.sh --setup to try again.")
    if "error" in callback:
        code = error_code({"error": callback["error"]}) or "not provided"
        if code == "access_denied":
            raise core.AppError("Sign-in was cancelled or access was denied. Run ./scribe.sh --setup to try again.")
        raise core.AppError(f"Sign-in failed, code {code}. Run ./scribe.sh --setup to try again.")
    returned = callback.get("client_id", "")
    if issued and returned and returned != issued:
        raise core.AppError("Sign-in failed: OpenAI answered for another app registration. "
                            "Run ./scribe.sh --setup to try again.")
    client_id = returned or issued
    if not client_id or client_id == DYNAMIC_CLIENT or not callback.get("code"):
        raise core.AppError("Sign-in failed: OpenAI's answer carries no app registration or code. "
                            "Run ./scribe.sh --setup to try again.")
    return client_id


def sign_in() -> Credentials:
    """Sign in with ChatGPT in the browser and save the tokens; core.AppError when that fails."""
    with credentials_lock():
        record = load_credentials()
        if not record.get("ext_agent_host_id"):
            record["ext_agent_host_id"] = "urn:uuid:" + str(uuid.uuid4())
            save_credentials(record)  # the installation id exists before the first sign-in
    issued = record.get("client_id", "")
    verifier = secrets.token_urlsafe(64)
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    server = listen()  # listener first, browser second
    try:
        redirect_uri = f"http://{HOST}:{server.server_port}{CALLBACK_PATH}"
        params = {"client_id": issued or DYNAMIC_CLIENT, "ext_agent_host_id": record["ext_agent_host_id"],
                  "response_type": "code", "redirect_uri": redirect_uri, "scope": SCOPE, "resource": API_RESOURCE,
                  "state": state, "nonce": nonce, "code_challenge_method": "S256",
                  "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
                  .rstrip(b"=").decode("ascii")}
        if not issued:
            params["agent_name_hint"] = AGENT_NAME
        url = AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)
        core.say(f'Continue with ChatGPT: a browser opens. Approve access for "{AGENT_NAME}".')
        core.say("  " + url)
        core.say("If the browser cannot reach this computer, paste the address from its address bar here.")
        core.say(f"Waiting for sign-in (up to {SIGN_IN_SECONDS // 60} minutes)...")
        open_browser(url)
        callback = wait_for_callback(server, time.monotonic() + SIGN_IN_SECONDS, state)
    finally:
        server.server_close()
    if callback is None:
        raise core.AppError(f"No sign-in arrived within {SIGN_IN_SECONDS // 60} minutes. "
                            "Run ./scribe.sh --setup to try again.")
    client_id = callback_client(callback, state, issued)
    if client_id != issued:
        with credentials_lock():
            record = load_credentials()
            record["client_id"] = client_id  # registered now, even if a later step fails
            save_credentials(record)
    try:
        status, tokens = http_json(TOKEN_URL, form={
            "grant_type": "authorization_code", "client_id": client_id, "code": callback["code"],
            "code_verifier": verifier, "redirect_uri": redirect_uri, "resource": API_RESOURCE})
    except NETWORK_ERRORS:
        raise core.AppError("Sign-in failed: could not reach OpenAI. Run ./scribe.sh --setup to try again.") from None
    if (status != 200 or not isinstance(tokens, dict)
            or not all(isinstance(tokens.get(name), str) and tokens[name] for name in
                       ("access_token", "refresh_token", "id_token"))):
        raise core.AppError(f"Sign-in failed: OpenAI returned no tokens (HTTP {status}, "
                            f"code {error_code(tokens) or 'not provided'}). Run ./scribe.sh --setup to try again.")
    try:
        status, keys = http_json(openid_endpoint("jwks_uri"))
    except NETWORK_ERRORS:
        raise core.AppError("Sign-in failed: could not reach OpenAI. Run ./scribe.sh --setup to try again.") from None
    try:
        claims = verify_id_token(tokens["id_token"], keys if status == 200 else {}, client_id=client_id, nonce=nonce)
    except ValueError as exc:
        raise core.AppError(f"Sign-in failed: {exc}. Run ./scribe.sh --setup to try again.") from None
    scope = tokens.get("scope") or callback.get("scope") or ""
    scopes = sorted(scope.split()) if isinstance(scope, str) else []
    if PLAN_SCOPE not in scopes:
        raise core.AppError("This sign-in does not allow Scribe to use your ChatGPT plan. "
                            "Run ./scribe.sh --setup to try again, or choose the API key.")
    expires_in = tokens.get("expires_in")
    with credentials_lock():
        record = load_credentials()
        record.update({
            "client_id": client_id, "access_token": tokens["access_token"], "refresh_token": tokens["refresh_token"],
            "id_token": tokens["id_token"], "token_type": str(tokens.get("token_type") or "Bearer"),
            "expires_in": expires_in if type(expires_in) is int else 3600, "saved_at": int(time.time()),
            "scopes": scopes, "subject": str(claims.get("sub") or ""), "email": str(claims.get("email") or ""),
            "issuer": ISSUER})
        save_credentials(record)
    return record


def refresh(record: Credentials) -> Credentials:
    """Exchange the single-use refresh token for new tokens and save them. Call under the lock."""
    try:
        status, tokens = http_json(TOKEN_URL, form={
            "grant_type": "refresh_token", "client_id": record.get("client_id", ""),
            "refresh_token": record.get("refresh_token", ""), "resource": API_RESOURCE})
    except NETWORK_ERRORS:
        raise core.AppError("Could not reach OpenAI to refresh the ChatGPT sign-in. "
                            "Check the connection and try again.") from None
    code = error_code(tokens)
    if code in UNUSABLE_REFRESH:
        forget_tokens(record)
        raise SignInExpired(EXPIRED)
    access = tokens.get("access_token") if isinstance(tokens, dict) else None
    if status != 200 or not isinstance(access, str) or not access:
        raise core.AppError(f"Could not refresh the ChatGPT sign-in: HTTP {status}, code {code or 'not provided'}. "
                            "Try again later, or run ./scribe.sh --setup to sign in again.")
    tokens = cast(dict[str, object], tokens)
    # The refresh token is single-use: replace it together with the access token, expiry and scopes.
    updated: Credentials = {**record, "access_token": access, "saved_at": int(time.time())}
    expires_in, scope = tokens.get("expires_in"), tokens.get("scope")
    updated["expires_in"] = expires_in if type(expires_in) is int else 3600
    if isinstance(scope, str) and scope.split():
        updated["scopes"] = sorted(scope.split())
    for name in ("refresh_token", "id_token", "token_type"):
        if isinstance(value := tokens.get(name), str) and value:
            updated[name] = value
    save_credentials(updated)
    return updated


def access_token() -> str:
    """The current access token, refreshed when it has less than five minutes left.

    Called before every request: a recording run outlasts the one-hour token. Raises SignInExpired
    when the user has to sign in again in --setup.
    """
    record = load_credentials()
    if not signed_in(record):
        raise SignInExpired(NO_SIGN_IN)
    if fresh(record):
        return record["access_token"]
    with credentials_lock():
        record = load_credentials()  # another process may have refreshed while this one waited
        if not signed_in(record):
            raise SignInExpired(NO_SIGN_IN)
        if not fresh(record):
            record = refresh(record)
    return record["access_token"]


def renew(rejected: str) -> bool:
    """Replace an access token the server has just refused (HTTP 401), whatever its saved expiry says.

    True when access_token() now returns another token: either another process has refreshed it
    already, or this call did. Raises SignInExpired when the refresh token is unusable.
    """
    with credentials_lock():
        record = load_credentials()
        if not signed_in(record):
            raise SignInExpired(NO_SIGN_IN)
        if record["access_token"] != rejected:
            return True
        refresh(record)
    return True


def plan_auth() -> openai_api.Auth:
    """Pay with the saved ChatGPT sign-in: its token is checked before every request and renewed after a 401."""
    return openai_api.Auth("chatgpt-plan", access_token, renew)


def sign_out() -> bool | None:
    """Revoke the refresh token and delete the tokens; the registration stays for the next sign-in.

    None when there was no sign-in; otherwise whether OpenAI confirmed the revocation.
    """
    with credentials_lock():
        record = load_credentials()
        token = record.get("refresh_token", "")
        if not token and not record.get("access_token"):
            return None
        confirmed = False
        if token and record.get("client_id"):
            try:
                status, _ = http_json(openid_endpoint("revocation_endpoint"), form={
                    "token": token, "token_type_hint": "refresh_token", "client_id": record["client_id"]})
                confirmed = status == 200
            except (core.AppError, *NETWORK_ERRORS):
                confirmed = False
        forget_tokens(record)
    return confirmed


def account_models(token: str, *, timeout: float = 60) -> list[str] | None:
    """The models the signed-in account lists; None when the list cannot be read."""
    try:
        status, body = http_json(MODELS_URL, bearer=token, timeout=timeout)
    except NETWORK_ERRORS:
        return None
    models = body.get("models") if isinstance(body, dict) else None
    if status != 200 or not isinstance(models, list):
        return None
    return [entry["slug"] for entry in models if isinstance(entry, dict) and entry.get("visibility") == "list"
            and isinstance(entry.get("slug"), str)]


# --- What pays ---

def status() -> Status:
    chosen, key = choice(), bool(api_key())
    record = load_credentials()
    account = mask_email(record.get("email", "")) if signed_in(record) else ""
    if chosen == "chatgpt-plan":
        return Status(chosen, "chatgpt-plan", account, key)
    if chosen == "none":
        return Status(chosen, None, account, key)
    # "api-key", or no choice yet: an installation that already has a key keeps paying with it.
    return Status(chosen, "api-key" if key else None, account, key)


def resolve() -> openai_api.Auth | None:
    """What pays for this run's text requests; None when nothing is set up to pay.

    For the ChatGPT plan this checks the saved sign-in, refreshing it when needed, and raises
    SignInExpired when the user has to sign in again: before a long recognition, not at the first
    text request. A refresh that fails for a network or server problem is left to that request,
    which refreshes again once recognition has saved the local log.
    """
    source = status().source
    if source == "api-key":
        return openai_api.key_auth(api_key())
    if source == "chatgpt-plan":
        try:
            access_token()
        except SignInExpired:
            raise
        except core.AppError:
            pass
        return plan_auth()
    return None


def payer() -> tuple[openai_api.BillingSource, str] | None:
    """The one description both payment lines show: what pays and the masked account, or None.

    A chosen ChatGPT plan without saved tokens cannot pay, so it reads as not set up. The saved
    tokens decide; a sign-in without an e-mail claim pays with an account of "".
    """
    state = status()
    if state.source == "api-key":
        return "api-key", ""
    if state.source == "chatgpt-plan" and signed_in(load_credentials()):
        return "chatgpt-plan", state.account
    return None


def console_line(*, audio_api: bool = False) -> str:
    """The line a run prints at its start. `audio_api`: this run sends audio to GPT-Transcribe."""
    paid = payer()
    if paid is None:
        return "Billing: not set up · run ./scribe.sh --setup"
    if paid[0] == "api-key":
        return "Billing: API key · pay per request"
    line = "Billing: ChatGPT plan" + (f" · {paid[1]}" if paid[1] else "")
    if not audio_api:
        return line
    audio = "; GPT-Transcribe audio: API key" if status().api_key else "; GPT-Transcribe audio needs OPENAI_API_KEY"
    return line + audio


def models_line() -> str:
    """The line a run on the ChatGPT plan prints under its billing line: the models the account offers.

    It costs one short request, so it is "" when the plan does not pay, when the sign-in needs
    attention or when OpenAI does not answer in time: the line informs, and what stops a run is
    decided where the run resolves its payment.
    """
    paid = payer()
    if paid is None or paid[0] != "chatgpt-plan":
        return ""
    try:
        models = account_models(access_token(), timeout=MODELS_LINE_TIMEOUT)
    except core.AppError:
        return ""
    return MODELS_LABEL + ", ".join(models) if models else ""


def launcher_line() -> tuple[str, bool]:
    """The launcher window's line about payment, and whether it is a warning."""
    paid = payer()
    if paid is None:
        return "Payment is not set up · run ./scribe.sh --setup", True
    if paid[0] == "api-key":
        return "Pays with API key · per request", False
    return "Pays with ChatGPT plan" + (f" · {paid[1]}" if paid[1] else ""), False


# --- The question in --setup ---

CURRENT_LABELS: dict[Choice, str] = {"chatgpt-plan": "ChatGPT plan", "api-key": "API key",
                                     "none": "no payment (offline transcripts only)"}


def env_file_value(path: Path, name: str) -> str | None:
    """The value .env assigns to `name`, read as core.load_env reads it; None when no line sets it."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return None
    for line in lines:
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].strip()
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value
    return None


def write_env_setting(path: Path, name: str, value: str) -> None:
    """Set `name` in .env: replace the first line that sets it, even a commented-out one, or append one.

    Every other byte of the file stays as it was. The file is replaced atomically and keeps its mode.
    """
    path = Path(os.path.realpath(path))  # a symlinked .env keeps its link
    try:
        data, mode = path.read_bytes(), stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        data, mode = b"", 0o600  # .env holds credentials
    text = data.decode("utf-8", "surrogateescape")
    lines = re.findall(r"[^\n]*\n|[^\n]+\Z", text)
    pattern = re.compile(rf"(\ufeff?)[ \t]*(?:#[ \t]*)?(export[ \t]+)?{re.escape(name)}[ \t]*=")
    newline = "\r\n" if "\r\n" in text else "\n"
    for index, line in enumerate(lines):
        if match := pattern.match(line):
            ending = line[len(line.rstrip("\r\n")):]
            lines[index] = f"{match[1]}{match[2] or ''}{name}={value}{ending}"
            break
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += newline
        lines.append(f"{name}={value}{newline}")
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as file:
            file.write("".join(lines).encode("utf-8", "surrogateescape"))
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        raise core.AppError("The payment question got no answer.") from None


def save_choice(env_path: Path, selected: Choice) -> None:
    """Write SCRIBE_BILLING to .env and to this process; say when the environment overrides .env."""
    inherited, in_file = os.environ.get(ENV_NAME), env_file_value(env_path, ENV_NAME)
    write_env_setting(env_path, ENV_NAME, selected)
    os.environ[ENV_NAME] = selected
    core.say(f"Saved {ENV_NAME}={selected} in {env_path}")
    # core.load_env never overrides the environment: a value .env did not provide came from outside.
    if inherited is not None and inherited != in_file and inherited.strip().lower() != selected:
        core.say(f"Note: {ENV_NAME}={inherited} is set in the environment and overrides .env; "
                 "unset it to use this choice.")


def say_signed_out() -> None:
    """Sign out when signed in, and say so."""
    confirmed = sign_out()
    if confirmed is None:
        return
    core.say("Signed out of ChatGPT.")
    if not confirmed:
        core.say("OpenAI did not confirm the sign-out. To be sure, disconnect Scribe in your ChatGPT settings.")


def quietly[T](call: Callable[[], T]) -> T:
    """Run a request without its progress lines: a setup check prints one result line."""
    with contextlib.redirect_stdout(io.StringIO()):
        return call()


def first_sentence(error: Exception) -> str:
    """A request error without the advice written for a recording run, such as "The transcript is saved"."""
    text = str(error).strip()
    end = re.search(r"[.!?]\s+(?=[A-Z])", text)
    return text[:end.start() + 1] if end else text


def signed_in_line(record: Credentials) -> str:
    account = mask_email(record.get("email", ""))
    return f"Signed in as {account}." if account else "Signed in."


def choose_plan() -> bool:
    """Option 1: keep or make a sign-in, check plan usage and the models. True to save the choice."""
    record = load_credentials()
    kept = False
    if signed_in(record):
        core.say(signed_in_line(record))
        if ask("Keep this account? [Y/n] ").lower() in ("", "y", "yes"):
            try:
                access_token()  # refreshes a saved sign-in, or finds that it has expired
                kept = True
            except SignInExpired:
                core.say("The saved sign-in has expired; sign in again.")
        else:
            say_signed_out()
    if not kept:
        record = sign_in()
        core.say(signed_in_line(record))
    auth = plan_auth()
    print("Checking plan usage... ", end="", flush=True)
    try:
        quietly(lambda: openai_api.api_request(auth, PLAN_CHECK_MODEL, "none", "Answer with one word.",
                                               "Reply with the word OK.", max_output_tokens=64))
    except openai_api.PlanNotEligible as exc:
        # No later request can succeed with this account, so the sign-in is of no use.
        core.say(f"failed. {first_sentence(exc)}")
        say_signed_out()
        core.say(UNCHANGED)
        return False
    except core.AppError as exc:  # a network problem or a spent limit passes; the plan itself can pay
        core.say(f"failed. {first_sentence(exc)}")
    else:
        core.say(f"OK ({PLAN_CHECK_MODEL} answered).")
    models = account_models(access_token())
    if models is None:
        core.say(MODELS_LABEL + "the list could not be read.")
    else:
        core.say(MODELS_LABEL + (", ".join(models) or "none"))
        for model, (stages, remedy) in DEFAULT_MODELS.items():
            if model not in models:
                core.say(f"Warning: this account does not list {model}, the default model for {stages}; {remedy}.")
    core.say(f"Scribe cannot read your plan type or remaining limits: {USAGE_URL}")
    core.say("Text requests, including --monitor-dir and Finder actions, now use your ChatGPT plan.")
    core.say("GPT-Transcribe audio recognition still needs OPENAI_API_KEY.")
    return True


def key_problem(key: str) -> str:
    """Why OpenAI does not accept the key, from a free models request; "" for a working key."""
    try:
        status, _ = http_json(MODELS_URL, bearer=key)
    except NETWORK_ERRORS:
        return "could not reach OpenAI."
    if status == 200:
        return ""
    return "rejected." if status in (401, 403) else f"OpenAI answered HTTP {status}."


def choose_key(env_path: Path) -> bool:
    """Option 2: wait for the key in .env and check it. True to save the choice; False when skipped."""
    if not env_path.exists():
        example = env_path.with_name(".env.example")
        if example.is_file():
            shutil.copyfile(example, env_path)
            core.say(f"Created {env_path} from .env.example.")
        else:
            env_path.write_text("OPENAI_API_KEY=\n", encoding="utf-8")
        env_path.chmod(0o600)
    while True:
        ask(f"Put your key into {env_path} as OPENAI_API_KEY=..., then press Enter. ")
        # Read the file again: the environment holds the value from before the edit.
        key = (env_file_value(env_path, "OPENAI_API_KEY") or "").strip()
        if not key or key in PLACEHOLDER_KEYS:
            core.say(f"No API key found in {env_path}.")
        else:
            print("Checking the key... ", end="", flush=True)
            problem = key_problem(key)
            if not problem:
                core.say("OK.")
                os.environ["OPENAI_API_KEY"] = key
                say_signed_out()
                return True
            core.say(problem)
        if ask("Try again or skip? [T/s] ").lower() in ("s", "skip"):
            core.say(UNCHANGED)
            return False


def setup_dialogue() -> None:
    """Ask in --setup how the user pays, sign in or check the key, and save SCRIBE_BILLING to .env."""
    env_path = core.APP_DIR / ".env"
    state = status()
    # What pays now: an installation without a saved choice may already pay with its key.
    current = state.choice or ("api-key" if state.source == "api-key" else None)
    core.say("How will Scribe pay for OpenAI text requests?")
    if current is not None:
        account = state.account if current == "chatgpt-plan" else ""
        core.say("Current: " + CURRENT_LABELS[current] + (f" · {account}" if account else ""))
    core.say("")
    core.say("  1) ChatGPT subscription plan usage (Plus, Pro) - recommended")
    core.say(f"     Requires Sign in with ChatGPT. Usage: {USAGE_URL}")
    core.say("  2) API credit usage - pay per request")
    core.say(f"     Billing: {API_BILLING_URL}")
    core.say("  3) Skip - offline transcripts only")
    core.say("")
    # Enter keeps a choice an earlier setup saved. Until one is saved it takes the recommended answer,
    # also on an installation that has paid with its key so far.
    default = str(CHOICES.index(state.choice) + 1) if state.choice is not None else "1"
    while (answer := ask(f"Choice [{default}]: ") or default) not in ("1", "2", "3"):
        core.say("Enter 1, 2 or 3.")
    selected = CHOICES[int(answer) - 1]
    if selected == "chatgpt-plan":
        chosen = choose_plan()
    elif selected == "api-key":
        chosen = choose_key(env_path)
    else:
        say_signed_out()
        core.say("OpenAI requests are off: run with --offline for a local transcript.")
        chosen = True
    if chosen:
        save_choice(env_path, selected)
