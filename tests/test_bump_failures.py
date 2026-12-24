import contextlib
import io
import subprocess
import unittest

from bumplib import failures


def _done(stdout="", stderr=""):
    return subprocess.CompletedProcess([], 1, stdout, stderr)


class TestErrorTail(unittest.TestCase):
    def test_keeps_the_last_300_characters_of_stderr(self):
        self.assertEqual(failures.error_tail(_done("OUT", "ERR" + "e" * 400)), "e" * 300)

    def test_falls_back_to_stdout_only_when_asked(self):
        r = _done("  out text  ", "  \n")
        self.assertEqual(failures.error_tail(r), "out text")
        self.assertEqual(failures.error_tail(r, stdout_fallback=True), "out text")
        self.assertEqual(failures.error_tail(r, stdout_fallback=False), "")

    def test_stderr_wins_over_stdout_without_the_fallback(self):
        self.assertEqual(failures.error_tail(_done("out", "err"), stdout_fallback=False), "err")

    def test_masks_a_url_credential_and_a_token_query(self):
        tail = failures.error_tail(_done("", "Get https://user:pw@host/x?a=1&token=abc123: 401"))
        self.assertIn("://***@host/x", tail)
        self.assertIn("token=***", tail)
        self.assertNotIn("pw@", tail)
        self.assertNotIn("abc123", tail)

    def test_masks_every_query_credential_name(self):
        for name in ("token", "access_token", "key", "password", "secret"):
            with self.subTest(name=name):
                tail = failures.error_tail(_done("", f"Get https://host/x?a=1&{name}=hunter2: 401"))
                self.assertIn(f"{name}=***", tail)
                self.assertNotIn("hunter2", tail)


class TestMask(unittest.TestCase):
    def test_masks_a_credential_url_and_a_token_query(self):
        out = failures.mask("GET https://user:hunter2@host/?token=abc failed")
        self.assertNotIn("hunter2", out)
        self.assertNotIn("abc", out)
        self.assertIn("://***@host", out)
        self.assertIn("token=***", out)

    def test_masks_every_credential_form(self):
        blob = "aB3dE5gH7jK9mN1pQ3rS5tU7vW9xY1zA3bC5"  # not a real token
        for text in (
            f"Authorization: Bearer {blob}",
            f'{{"authorization": "Basic {blob}"}}',
            f"sent bearer {blob} to host",
            f"remote: ghp_{blob} rejected",
            f"gho_{blob}",
            f"github_pat_11AB_{blob}",
            f"npm_{blob}",
            f"glpat-{blob}",
            f"pypi-{blob}{blob}",
            f"//registry.npmjs.org/:_authToken={blob}",
            f"//registry.npmjs.org/:_auth={blob}",
            f"private_token={blob}",
            f"--api_key={blob}",
            f"api-key='{blob}'",
            f'{{"access_token": "{blob}"}}',
            f"https://user:{blob}/x@host/simple",
            f"https://user:x/{blob}@host/simple",
            f"https://{blob}/x@host/simple",
            f"https://x/{blob}@host/simple",
            f"password: {blob}",
            f"--password {blob}",
            f"npm --auth-token '{blob}' x",
            f"password = {blob}",
            f"password='two {blob}'",
            f'password: "a&{blob}"',
            f'password="a\\"{blob}"',
            f"password=a\\{blob}",
            f"password=a***{blob}",
            f"password=a&{blob}",
            f'"Authorization": ["Basic {blob}"]',
            f'"Authorization": [\n  "Basic {blob}"\n]',
            f'Authorization: Digest username="u", response="{blob}"',
            f'{{\\"token\\":\\"{blob}\\"}}',
            f"AWS_SECRET_ACCESS_KEY={blob}",
            f"STRIPE_KEY: {blob}",
            f"password=***{blob}",
            f"password=\\\\{blob}",
            f"unexpected token={blob}",
            f"Authorization: \\{blob}",
            f'"Authorization": "Digest username=\\"u\\", response=\\"{blob}\\""',
            f'\\"token\\":\\"ab\\\\\\"{blob}\\"',
            f"['npm', '--token', '{blob}']",
            f"https://h/x?X-Amz-Signature={blob}&a=1",
            f"Cookie: sid={blob}; theme=dark",
            f"theme=dark; Set-Cookie: a=b; sid={blob}",
            f'{{"cookie": "a=b; sid={blob}"}}',
            f'{{\\"cookie\\":\\"sid={blob}\\"}}',
            f"'set-cookie': [ 'a=b', 'sid={blob}' ]",
            f"machine h login u password {blob}",
            f"machine h\n  login u\n  password {blob}\n",
            f"machine h password {blob} login u",
            f"SECRET_KEY_BASE={blob}",
            f"API_KEY_2: {blob}",
            f'"secret_value": "{blob}"',
            f"password={{noop}}{blob}",
            f"NPM_TOKEN={{}}{blob}",
            f"machine h login u password = {blob}",
            f'login failed password = "a {blob}"',
            f"API_KEY_STAGING={blob}",
            f"SECRET_KEY_BASE_PROD={blob}",
            f"stripe_key: {blob}",
            f'"deploy-key": "{blob}"',
            f'{{\\"stripe_key\\":\\"{blob}\\"}}',
            f'{{"token": {{"value": "{blob}"}}}}',
            f'{{"token": {{"meta": {{"a": 1}}, "value": "{blob}"}}}}',
            f'{{"password": [\n  "{blob}"\n]}}',
            f"stripeKey: {blob}",
            f'"stripeKey": "{blob}"',
            f"licensekey={blob[:8]}",
            f"--stripe_key {blob}",
            f"['--stripe-key', '{blob}']",
            f"tokens: {blob}",
            f"tokens: 12345678-{blob}",
            f'"secrets": ["{blob}"]',
            f"API_KEYS={blob}",
            f"['Set-Cookie', 'sid={blob}']",
            f'("Authorization", "Basic {blob}")',
            f"['Proxy-Authorization', 'Basic {blob}']",
            f"(b'authorization', b'Basic {blob}')",
            f"API_KEYS=77+{blob}",
            f"tokens: 123,{blob}",
            f"secrets=1.2.3-{blob}",
            f"Cookie: $Version=1; sid={blob}",
        ):
            with self.subTest(text=text):
                out = failures.mask(text)
                self.assertNotIn(blob[:8], out)
                self.assertIn("***", out)

    def test_a_query_value_ends_at_the_next_parameter(self):
        self.assertEqual(failures.mask("https://h/?token=abc&page=2"), "https://h/?token=***&page=2")

    def test_keeps_what_follows_a_masked_cookie_or_object(self):
        self.assertEqual(failures.mask('{"cookie": "a=b", "x": 1}'), '{"cookie": "***", "x": 1}')
        self.assertEqual(failures.mask('{"token": {"value": "s"}, "x": 1}'), '{"token": "***", "x": 1}')

    def test_an_object_that_is_never_closed_does_not_hide_the_error_after_it(self):
        self.assertIn("ELIFECYCLE", failures.mask("const secret = {\nError: failed\nnpm error code ELIFECYCLE"))

    def test_leaves_plain_text_alone(self):
        for text in (
            "ENOLOCK: no lockfile",
            "GET https://registry.npmjs.org/@scope/pkg/-/pkg-1.2.3.tgz 404",
            "GET http://localhost:4873/@scope/pkg 404",
            "GET http://localhost:8080/api/users/@me 404",
            "GET http://nexus/repo/@scope/pkg 404",
            "https://github.com/org/repo@v1.2",
            "SyntaxError: Unexpected token: }",
            "primary_key: id",
            "GET http://verdaccio/lodash@4.17.21 404",
            "jsonwebtoken: 9.0.2 -> 9.0.3",
            "npm_config_registry is set; npm_lifecycle_event=test",
            "Bearer authentication is required",
            "cookie: 0.7.1 -> 0.7.2",
            '"cookie": "^0.7.1"',
            "password authentication failed for user",
            "sort_key: created_at_descending_order",
            "SyntaxError: Unexpected token: {",
            "Unexpected token_type",
            "cache_key: node-modules-linux-x64-1a2b3c4d5e6f",
            "cacheKey: node-modules-linux-x64-1a2b3c4d5e6f",
            "login with password failed",
            '"js-tokens": "^4.0.0"',
            "js-tokens: 4.0.0 -> 9.0.0-beta.1",
            "max_tokens: 4096",
            '{"max_tokens": 4096,"js-tokens": "^4.0"}',
            "['body-parser', 'cookie', 'cookie-signature', 'debug']",
            '("cookie", "0.7.1")',
            "--sort-key created_at",
        ):
            with self.subTest(text=text):
                self.assertEqual(failures.mask(text), text)


class TestExitNote(unittest.TestCase):
    def test_with_a_tail(self):
        self.assertEqual(failures.exit_note(_done("", "boom")), "(exit 1): boom")

    def test_empty_tail_has_no_dangling_colon(self):
        self.assertEqual(failures.exit_note(_done("", "")), "(exit 1)")

    def test_explicit_tail_overrides(self):
        self.assertEqual(failures.exit_note(_done("o", "e"), tail=""), "(exit 1)")


class TestWarn(unittest.TestCase):
    def test_writes_exactly_one_warning_line_to_stderr(self):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            failures.warn("x")
        self.assertEqual(err.getvalue(), "warning: x\n")
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
