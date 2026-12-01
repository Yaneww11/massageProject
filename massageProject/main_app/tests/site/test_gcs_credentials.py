import json
import os
import subprocess
import sys
import textwrap

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.test import SimpleTestCase

# Runs in a fresh interpreter so settings.py is imported with USE_GCS_STORAGE on.
# The thread limit of production CGI hosting (ADR 0006) is simulated by making
# every Thread.start() fail the way it does there.
SCRIPT = textwrap.dedent('''
    import json
    import threading
    import django
    from unittest import mock

    django.setup()
    from django.conf import settings


    class FakeResponse:
        def __init__(self, payload):
            self.status = 200
            self.headers = {}
            self.data = json.dumps(payload).encode()


    def fake_request(url, method="GET", body=None, headers=None, **kwargs):
        if "token" in url:
            return FakeResponse({"access_token": "tok", "expires_in": 3600})
        return FakeResponse({"locations": [], "encodedLocations": "0x0"})


    def no_threads(self):
        raise RuntimeError("can't start new thread")


    with mock.patch.object(threading.Thread, "start", no_threads):
        settings.GS_CREDENTIALS.before_request(
            fake_request, "GET", "https://storage.googleapis.com/b/o", {}
        )
    print("ok")
''')


def _service_account_json():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return json.dumps({
        "type": "service_account",
        "project_id": "test-project",
        "private_key_id": "abc",
        "private_key": pem,
        "client_email": "test@test-project.iam.gserviceaccount.com",
        "client_id": "1",
        "token_uri": "https://oauth2.googleapis.com/token",
    })


class GcsCredentialsTests(SimpleTestCase):
    def test_storage_credentials_refresh_without_starting_a_thread(self):
        env = {
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "massageProject.settings",
            "USE_GCS_STORAGE": "True",
            "GS_BUCKET_NAME": "test-bucket",
            "GS_CREDENTIALS_JSON": _service_account_json(),
            "SENTRY_DSN": "",
        }
        result = subprocess.run(
            [sys.executable, "-c", SCRIPT],
            cwd=settings.BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok", result.stdout)
