"""ChatGPT plan sign-in, saved tokens, refresh and sign-out, with no network, browser or real home folder."""
import base64
from collections.abc import Callable
import contextlib
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest.mock import patch
import webbrowser

import billing
import core

# A 1024-bit RSA key pair generated offline for these tests only; it signs nothing else.
TEST_N = int(
    "9d734014cf9f9471d5d0d47a1a5e3faa27c91ea439967d494b3f72f5d19317fbfddcb1d385d69a8d9e1c6a48b3ec4cbd"
    "1ed3f03b4c15facd4710c8af22700e610b4aa91472c29448c54556938bbeda20462d62ba8a4a194949e7823ad428a1a7"
    "d75437479f5d1a9787c5f7f1509023e3e24e28fd35bd984022acb18ac1095f3b", 16)
TEST_D = int(
    "5c3a675e09648bbac6a965dd045712e9e4163e39aa76097b86756b2cad0f81ac1d3f4a7701ddfc785a1680f78755327a"
    "51758a31e1d6ba2bc6a60137fd6f302c230f5327f0d9b6601b42c587b25f1399acc0eb2e552cfef0df5048e4c6acc88b"
    "238e048666dfb2d776188cb30c25d31844ca15d20a395a6dfd765e59fc2d08a9", 16)
TEST_E = 65537
KID = "test-key"
ISSUED = "issued-client"
JWKS_URL = "https://auth.openai.test/jwks"
REVOKE_URL = "https://auth.openai.test/revoke"


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64_int(value):
    return b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def jwks():
    return {"keys": [{"kty": "RSA", "kid": KID, "use": "sig", "alg": "RS256", "n": b64_int(TEST_N), "e": b64_int(TEST_E)}]}


def sign(header, claims):
    signed = b64(json.dumps(header).encode()) + "." + b64(json.dumps(claims).encode())
    size = (TEST_N.bit_length() + 7) // 8
    digest = billing.SHA256_DIGEST_INFO + hashlib.sha256(signed.encode()).digest()
    padded = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    signature = pow(int.from_bytes(padded, "big"), TEST_D, TEST_N).to_bytes(size, "big")
    return signed + "." + b64(signature)


def id_token(nonce, **changes):
    claims = {"iss": billing.ISSUER, "aud": ISSUED, "sub": "user-1", "email": "alice@example.com",
              "email_verified": True, "name": "Alice", "exp": int(time.time()) + 3600, "iat": int(time.time()),
              "nonce": nonce, **changes}
    return sign({"alg": "RS256", "kid": KID, "typ": "JWT"}, claims)


class FakeOpenAI:
    """Stands in for billing.http_json: the sign-in service and the models list."""

    def __init__(self):
        self.calls = []
        self.nonce = ""
        self.scope = billing.SCOPE
        self.id_token: Callable[[str], str] = id_token  # builds the ID token from the sign-in's nonce
        self.refresh_answer: object = (200, {"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 3600,
                                     "scope": billing.SCOPE, "token_type": "Bearer"})
        self.revocation: object = (200, {})
        self.models = (200, {"models": []})

    def urls(self):
        return [url for url, _, _ in self.calls]

    def __call__(self, url, *, form=None, bearer=""):
        self.calls.append((url, dict(form or {}), bearer))
        if url == billing.OPENID_CONFIGURATION_URL:
            return 200, {"jwks_uri": JWKS_URL, "revocation_endpoint": REVOKE_URL}
        if url == JWKS_URL:
            return 200, jwks()
        if url == billing.TOKEN_URL and form and form["grant_type"] == "authorization_code":
            return 200, {"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600,
                         "id_token": self.id_token(self.nonce), "scope": self.scope,
                         "token_type": "Bearer", "earliest_refresh_at": 0}
        if url == billing.TOKEN_URL:
            if isinstance(self.refresh_answer, Exception):
                raise self.refresh_answer
            return self.refresh_answer
        if url == REVOKE_URL:
            if isinstance(self.revocation, Exception):
                raise self.revocation
            return self.revocation
        if url == billing.MODELS_URL:
            return self.models
        raise AssertionError(f"Unexpected request to {url}")


def signed_in_record(**changes):
    record = {"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED, "access_token": "access-1",
              "refresh_token": "refresh-1", "id_token": "id-1", "token_type": "Bearer", "expires_in": 3600,
              "saved_at": int(time.time()), "scopes": sorted(billing.SCOPE.split()), "subject": "user-1",
              "email": "alice@example.com", "issuer": billing.ISSUER}
    record.update(changes)
    return record


class BillingTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "config"
        self.credentials = self.folder / "chatgpt.json"
        self.openai = FakeOpenAI()
        for patcher in (patch.object(billing, "CREDENTIALS", self.credentials),
                        patch.object(billing, "http_json", side_effect=self.openai),
                        patch.object(webbrowser, "open", side_effect=AssertionError("No browser in tests")),
                        patch.dict(os.environ, {}, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save(self, record):
        billing.save_credentials(record)

    def saved(self):
        return json.loads(self.credentials.read_text())


class SignInTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        reader, self.writer = os.pipe()
        self.stdin = os.fdopen(reader, "r")
        self.addCleanup(self.stdin.close)
        self.addCleanup(lambda: os.close(self.writer) if self.writer is not None else None)
        self.opened = []
        # A test that fails to answer ends after ten seconds rather than ten minutes.
        for patcher in (patch.object(billing, "PORT", 0), patch.object(sys, "stdin", self.stdin),
                        patch.object(billing, "SIGN_IN_SECONDS", 10)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def paste(self, text):
        os.write(self.writer, (text + "\n").encode())

    def answer(self, **fields):
        """The browser approves: its address bar shows the callback, which the user pastes."""
        def open_(url):
            query = {name: values[0] for name, values in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
            self.opened.append(query)
            self.openai.nonce = query["nonce"]
            answer = {"code": "the-code", "state": query["state"], "client_id": ISSUED, "iss": billing.ISSUER,
                      "scope": billing.SCOPE, **fields}
            self.paste(query["redirect_uri"] + "?" + urllib.parse.urlencode({k: v for k, v in answer.items() if v is not None}))
            return True
        return patch.object(webbrowser, "open", side_effect=open_)

    def sign_in(self, **fields):
        output = io.StringIO()
        with self.answer(**fields), contextlib.redirect_stdout(output):
            try:
                return billing.sign_in(), output.getvalue()
            finally:
                self.output = output.getvalue()

    def test_first_sign_in_registers_scribe_and_saves_the_tokens_privately(self):
        record, output = self.sign_in()
        query = self.opened[0]
        self.assertEqual(query["client_id"], billing.DYNAMIC_CLIENT)
        self.assertEqual(query["agent_name_hint"], "Scribe")
        self.assertTrue(query["ext_agent_host_id"].startswith("urn:uuid:"))
        self.assertEqual((query["response_type"], query["scope"], query["resource"], query["code_challenge_method"]),
                         ("code", billing.SCOPE, "https://api.openai.com/v1", "S256"))
        self.assertTrue(query["redirect_uri"].startswith("http://127.0.0.1:"))
        self.assertTrue(query["redirect_uri"].endswith("/auth/callback"))
        self.assertNotIn("id_token_hint", query)
        self.assertIn('Approve access for "Scribe".', output)
        self.assertIn("  " + billing.AUTHORIZE_URL + "?", output)  # the URL is always printed
        self.assertIn("paste the address from its address bar here", output)
        self.assertRegex(output, r"Waiting for sign-in \(up to \d+ minutes\)\.\.\.")
        exchange = next(form for url, form, _ in self.openai.calls if url == billing.TOKEN_URL)
        self.assertEqual(exchange["grant_type"], "authorization_code")
        self.assertEqual((exchange["client_id"], exchange["code"], exchange["redirect_uri"]),
                         (ISSUED, "the-code", query["redirect_uri"]))
        challenge = b64(hashlib.sha256(exchange["code_verifier"].encode()).digest())
        self.assertEqual(challenge, query["code_challenge"])
        saved = self.saved()
        self.assertEqual(saved, record)
        self.assertEqual((saved["client_id"], saved["access_token"], saved["refresh_token"], saved["email"],
                          saved["subject"], saved["issuer"], saved["expires_in"]),
                         (ISSUED, "access-1", "refresh-1", "alice@example.com", "user-1", billing.ISSUER, 3600))
        self.assertEqual(saved["ext_agent_host_id"], query["ext_agent_host_id"])
        self.assertIn(billing.PLAN_SCOPE, saved["scopes"])
        self.assertEqual(self.credentials.stat().st_mode & 0o777, 0o600)
        for secret in ("access-1", "refresh-1", "the-code"):
            self.assertNotIn(secret, output)

    def test_returning_sign_in_uses_the_issued_client_and_the_same_installation(self):
        self.save({"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED})
        self.sign_in()
        query = self.opened[0]
        self.assertEqual((query["client_id"], query["ext_agent_host_id"]), (ISSUED, "urn:uuid:host"))
        self.assertNotIn("agent_name_hint", query)
        self.assertEqual(self.saved()["access_token"], "access-1")

    def test_a_different_client_on_return_fails_and_saves_no_tokens(self):
        self.save({"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED})
        with self.assertRaisesRegex(core.AppError, "another app registration"):
            self.sign_in(client_id="someone-else")
        self.assertEqual(self.saved(), {"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED})
        self.assertNotIn(billing.TOKEN_URL, self.openai.urls())

    def test_an_answer_for_another_sign_in_fails_before_any_request(self):
        with self.assertRaisesRegex(core.AppError, "does not belong to this sign-in"):
            self.sign_in(state="forged", error="access_denied")
        self.assertEqual(self.openai.calls, [])
        self.assertNotIn("access_token", self.saved())

    def test_denied_access_fails(self):
        with self.assertRaisesRegex(core.AppError, "cancelled or access was denied"):
            self.sign_in(error="access_denied", code=None, client_id=None)
        with self.assertRaisesRegex(core.AppError, "code server_error"):
            self.sign_in(error="server_error<script>", code=None)
        self.assertEqual(self.openai.calls, [])

    def test_a_sign_in_without_plan_usage_is_refused(self):
        self.openai.scope = "openid profile email offline_access"
        with self.assertRaisesRegex(core.AppError, "does not allow Scribe to use your ChatGPT plan"):
            self.sign_in(scope=None)
        saved = self.saved()
        self.assertNotIn("access_token", saved)
        self.assertEqual(saved["client_id"], ISSUED)  # the registration is kept for the next sign-in

    def test_an_id_token_that_does_not_verify_is_refused(self):
        for case, token in (("tampered", lambda nonce: id_token(nonce)[:-8] + "AAAAAAAA"),
                            ("other nonce", lambda nonce: id_token("other")),
                            ("other audience", lambda nonce: id_token(nonce, aud="another-client"))):
            with self.subTest(case=case), self.assertRaisesRegex(core.AppError, "Sign-in failed: .*ID token"):
                self.openai.id_token = token
                self.sign_in()
                self.assertNotIn("access_token", self.saved())

    def test_a_pasted_address_that_is_not_the_callback_gets_a_hint(self):
        def open_(url):
            query = {name: values[0] for name, values in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
            self.openai.nonce = query["nonce"]
            self.paste("https://chatgpt.com/")
            self.paste("")
            self.paste(query["redirect_uri"] + "?" + urllib.parse.urlencode(
                {"code": "the-code", "state": query["state"], "client_id": ISSUED, "scope": billing.SCOPE}))
            return True
        output = io.StringIO()
        with patch.object(webbrowser, "open", side_effect=open_), contextlib.redirect_stdout(output):
            billing.sign_in()
        self.assertEqual(output.getvalue().count("That is not the sign-in address."), 1)
        self.assertEqual(self.saved()["access_token"], "access-1")

    def test_the_browser_can_answer_on_the_loopback_listener(self):
        received = []

        def open_(url):
            query = {name: values[0] for name, values in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
            self.openai.nonce = query["nonce"]
            target = urllib.parse.urlsplit(query["redirect_uri"])

            def browser():
                for path in ("/favicon.ico", target.path + "?" + urllib.parse.urlencode(
                        {"code": "the-code", "state": query["state"], "client_id": ISSUED, "scope": billing.SCOPE})):
                    connection = http.client.HTTPConnection(target.hostname, target.port, timeout=10)
                    connection.request("GET", path)
                    response = connection.getresponse()
                    received.append((response.status, response.read()))
                    connection.close()
            threading.Thread(target=browser, daemon=True).start()
            return True

        output = io.StringIO()
        with patch.object(webbrowser, "open", side_effect=open_), contextlib.redirect_stdout(output):
            billing.sign_in()
        self.assertEqual([status for status, _ in received], [404, 200])
        self.assertIn(b"You can close this tab", received[1][1])
        self.assertNotIn("the-code", output.getvalue())
        self.assertEqual(self.saved()["access_token"], "access-1")

    def test_a_busy_port_fails_with_a_clear_message(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            with patch.object(billing, "PORT", busy.getsockname()[1]), \
                    self.assertRaisesRegex(core.AppError, r"Port \d+ on this computer is in use"):
                billing.listen()

    def test_no_answer_within_the_time_limit_fails(self):
        with patch.object(billing, "SIGN_IN_SECONDS", 0.2), patch.object(webbrowser, "open", return_value=False), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(core.AppError, "No sign-in arrived"):
            billing.sign_in()
        self.assertEqual(self.openai.calls, [])


class IdTokenTests(unittest.TestCase):
    def verify(self, token, **changes):
        return billing.verify_id_token(token, jwks(), client_id=changes.get("client_id", ISSUED),
                                       nonce=changes.get("nonce", "n-1"))

    def test_a_valid_token_returns_its_claims(self):
        claims = self.verify(id_token("n-1"))
        self.assertEqual((claims["email"], claims["sub"]), ("alice@example.com", "user-1"))
        self.assertEqual(self.verify(id_token("n-1", aud=["other", ISSUED]))["sub"], "user-1")

    def test_every_check_rejects_its_case(self):
        valid = id_token("n-1")
        header, claims, signature = valid.split(".")
        forged_claims = b64(json.dumps({**json.loads(billing.b64url_decode(claims)), "email": "mallory@example.com"}).encode())
        unsigned = b64(json.dumps({"alg": "none", "kid": KID}).encode()) + "." + claims + "."
        hmac_header = b64(json.dumps({"alg": "HS256", "kid": KID}).encode())
        cases = {
            "tampered claims": (header + "." + forged_claims + "." + signature, {}, "signature is invalid"),
            "tampered signature": (valid[:-6] + ("AAAAAA" if not valid.endswith("AAAAAA") else "BBBBBB"), {},
                                   "signature is invalid"),
            "alg none": (unsigned, {}, "not signed with RS256"),
            "alg HS256": (hmac_header + "." + claims + "." + signature, {}, "not signed with RS256"),
            "unknown key": (sign({"alg": "RS256", "kid": "other"}, {"iss": billing.ISSUER}), {}, "signing key"),
            "issuer": (id_token("n-1", iss="https://evil.example"), {}, "another issuer"),
            "audience": (valid, {"client_id": "another-client"}, "another app"),
            "expired": (id_token("n-1", exp=int(time.time()) - 3600), {}, "expired"),
            "nonce": (valid, {"nonce": "n-2"}, "does not belong"),
            "malformed": ("not-a-token", {}, "malformed"),
        }
        for case, (token, changes, message) in cases.items():
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, message):
                self.verify(token, **changes)


class TokenTests(BillingTestCase):
    def test_a_fresh_token_needs_no_request(self):
        self.save(signed_in_record())
        self.assertEqual(billing.access_token(), "access-1")
        self.assertEqual(self.openai.calls, [])

    def test_a_token_about_to_expire_is_refreshed_and_the_refresh_token_rotates(self):
        self.save(signed_in_record(saved_at=int(time.time()) - 3600 + 200, scopes=["openid"]))
        self.assertEqual(billing.access_token(), "access-2")
        (url, form, _), = self.openai.calls
        self.assertEqual(url, billing.TOKEN_URL)
        self.assertEqual(form, {"grant_type": "refresh_token", "client_id": ISSUED, "refresh_token": "refresh-1",
                                "resource": "https://api.openai.com/v1"})
        saved = self.saved()
        self.assertEqual((saved["access_token"], saved["refresh_token"], saved["expires_in"]), ("access-2", "refresh-2", 3600))
        self.assertGreaterEqual(saved["saved_at"], int(time.time()) - 5)
        self.assertEqual(saved["scopes"], sorted(billing.SCOPE.split()))
        self.assertEqual(self.credentials.stat().st_mode & 0o777, 0o600)
        self.assertEqual(billing.access_token(), "access-2")
        self.assertEqual(len(self.openai.calls), 1)

    def test_a_refresh_by_another_process_is_reused(self):
        self.save(signed_in_record(saved_at=int(time.time()) - 4000))
        lock = billing.credentials_lock

        @contextlib.contextmanager
        def other_process_refreshed_first():
            with lock():
                billing.save_credentials(signed_in_record(access_token="access-other", refresh_token="refresh-other"))
                yield

        with patch.object(billing, "credentials_lock", other_process_refreshed_first):
            self.assertEqual(billing.access_token(), "access-other")
        self.assertEqual(self.openai.calls, [])
        self.assertEqual(self.saved()["refresh_token"], "refresh-other")

    def test_an_unusable_refresh_token_deletes_the_tokens_and_asks_for_setup(self):
        for code in sorted(billing.UNUSABLE_REFRESH):
            with self.subTest(code=code):
                self.save(signed_in_record(saved_at=0))
                self.openai.refresh_answer = (400, {"error": code, "error_description": "refresh-1 is gone"})
                with self.assertRaises(billing.SignInExpired) as error:
                    billing.access_token()
                self.assertEqual(str(error.exception), "ChatGPT sign-in expired. Run ./scribe.sh --setup to sign in again.")
                self.assertEqual(self.saved(), {"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED})

    def test_network_and_server_failures_keep_the_sign_in(self):
        for answer, message in ((OSError("offline"), "Could not reach OpenAI"),
                                ((503, {"error": "temporarily_unavailable"}), "HTTP 503, code temporarily_unavailable")):
            with self.subTest(answer=answer):
                record = signed_in_record(saved_at=0)
                self.save(record)
                self.openai.refresh_answer = answer
                with self.assertRaisesRegex(core.AppError, message) as error:
                    billing.access_token()
                self.assertNotIsInstance(error.exception, billing.SignInExpired)
                self.assertEqual(self.saved(), record)

    def test_resolve_pays_with_the_plan_and_checks_expiry_on_every_call(self):
        os.environ["SCRIBE_BILLING"] = "chatgpt-plan"
        with self.assertRaisesRegex(core.AppError, "ChatGPT sign-in expired"):
            billing.resolve()
        self.save(signed_in_record())
        auth = billing.resolve()
        assert auth is not None
        self.assertEqual((auth.source, auth.token()), ("chatgpt-plan", "access-1"))
        self.save(signed_in_record(saved_at=int(time.time()) - 3500))  # an hour into a long recording
        self.assertEqual(auth.token(), "access-2")
        os.environ["OPENAI_API_KEY"] = "sk-test"
        os.environ["SCRIBE_BILLING"] = "api-key"
        auth = billing.resolve()
        assert auth is not None
        self.assertEqual((auth.source, auth.token()), ("api-key", "sk-test"))
        os.environ["SCRIBE_BILLING"] = "none"
        self.assertIsNone(billing.resolve())

    def test_status_reads_only_local_facts_and_masks_the_address(self):
        self.save(signed_in_record())
        os.environ["SCRIBE_BILLING"] = "chatgpt-plan"
        self.assertEqual(billing.status(), billing.Status("chatgpt-plan", "chatgpt-plan", "a***@example.com", False))
        self.assertEqual(billing.console_line(), "Billing: ChatGPT plan · a***@example.com")
        self.assertEqual(billing.console_line(audio_api=True),
                         "Billing: ChatGPT plan · a***@example.com; GPT-Transcribe audio: API key")
        self.save({"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED})
        self.assertEqual(billing.status().account, "")
        self.assertEqual(billing.console_line(), "Billing: not set up · run ./scribe.sh --setup")
        self.assertEqual(self.openai.calls, [])

    def test_masking_keeps_the_first_character_and_the_domain(self):
        for email, masked in (("alice@example.com", "a***@example.com"), ("A.B@mail.example.org", "A***@mail.example.org"),
                              ("x@y", "x***@y"), ("", ""), ("no-at-sign", "***")):
            with self.subTest(email=email):
                self.assertEqual(billing.mask_email(email), masked)

    def test_the_file_and_its_folder_are_private_and_unknown_fields_are_dropped(self):
        self.save(signed_in_record())
        self.assertEqual(self.credentials.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(self.folder.iterdir()), [self.credentials])
        self.credentials.write_text(json.dumps({"access_token": 5, "scopes": [1], "email": "a@b", "extra": "x"}))
        self.assertEqual(billing.load_credentials(), {"email": "a@b"})
        self.credentials.write_text("not json")
        self.assertEqual(billing.load_credentials(), {})


class SignOutTests(BillingTestCase):
    def test_sign_out_revokes_and_keeps_the_registration(self):
        self.save(signed_in_record())
        self.assertTrue(billing.sign_out())
        url, form, _ = self.openai.calls[-1]
        self.assertEqual(url, REVOKE_URL)
        self.assertEqual(form, {"token": "refresh-1", "token_type_hint": "refresh_token", "client_id": ISSUED})
        self.assertEqual(self.saved(), {"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED})
        self.assertIsNone(billing.sign_out())

    def test_an_unconfirmed_revocation_still_deletes_the_tokens(self):
        for answer in ((503, {}), OSError("offline")):
            with self.subTest(answer=answer):
                self.save(signed_in_record())
                self.openai.revocation = answer
                self.assertIs(billing.sign_out(), False)
                self.assertEqual(self.saved(), {"ext_agent_host_id": "urn:uuid:host", "client_id": ISSUED})

    def test_without_a_sign_in_nothing_is_sent(self):
        self.assertIsNone(billing.sign_out())
        self.assertEqual(self.openai.calls, [])


class DefaultModelTests(unittest.TestCase):
    def test_the_named_defaults_are_the_stages_defaults(self):
        from judge import api as judge_api
        import reconciliation
        import summarization
        import youtube_comments
        self.assertEqual(set(billing.DEFAULT_MODELS), {summarization.DEFAULT_SUMMARY_MODEL, reconciliation.DEFAULT_MODEL,
                                                       judge_api.DEFAULT_MODEL, youtube_comments.COMMENT_FILTER_MODEL})
        self.assertEqual(billing.PLAN_CHECK_MODEL, youtube_comments.COMMENT_FILTER_MODEL)


if __name__ == "__main__":
    unittest.main()
