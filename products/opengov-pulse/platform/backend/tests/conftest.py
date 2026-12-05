import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp()
os.environ["OGP_DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["OGP_SECRET_KEY"] = "test-secret-key-for-unit-tests-only"
os.environ["OGP_SUPERADMIN_EMAILS"] = '["staff@dataforge.test"]'
os.environ["OGP_LOG_LEVEL"] = "WARNING"
os.environ["OGP_SIGNUP_RATE_PER_HOUR"] = "1000"
os.environ["OGP_PAYSTACK_SECRET_KEY"] = "sk_test_paystack"
os.environ["OGP_STRIPE_WEBHOOK_SECRET"] = "whsec_test"
os.environ["OGP_USSD_SHARED_SECRET"] = "ussd-secret"
os.environ["OGP_SMS_SHARED_SECRET"] = "sms-secret"

from fastapi.testclient import TestClient  # noqa: E402

from opengov_pulse.app import app  # noqa: E402

PW = "Str0ng-Passw0rd!"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def signup(c, email, plan="national", modules=(), company=None):
    c.cookies.clear()
    r = c.post("/api/auth/signup", json=dict(name="Test User", email=email, password=PW, company=company or email.split("@")[1], plan=plan,
                                              modules=list(modules), accept_terms=True))
    assert r.status_code == 200, r.text
    return {"x-csrf-token": c.cookies.get("ogp_csrf")}


def login(c, email, password=PW):
    c.cookies.clear()
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"x-csrf-token": c.cookies.get("ogp_csrf")}

import os as _os
_os.environ.setdefault("OGP_USSD_SHARED_SECRET", "ussd-secret")
