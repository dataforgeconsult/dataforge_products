import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp()
os.environ["DFRE_DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["DFRE_SECRET_KEY"] = "test-secret-key-for-unit-tests-only"
os.environ["DFRE_SUPERADMIN_EMAILS"] = '["staff@dataforge.test"]'
os.environ["DFRE_LOG_LEVEL"] = "WARNING"
os.environ["DFRE_SIGNUP_RATE_PER_HOUR"] = "1000"
os.environ["DFRE_PAYSTACK_SECRET_KEY"] = "sk_test_paystack"
os.environ["DFRE_STRIPE_WEBHOOK_SECRET"] = "whsec_test"
os.environ["DFRE_TWILIO_AUTH_TOKEN"] = "twilio-test-token"

from fastapi.testclient import TestClient  # noqa: E402

from dataforge_re.app import app  # noqa: E402

PW = "Str0ng-Passw0rd!"


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def signup(c, email, plan="growth", modules=("entity", "avm", "rentrisk"), company=None):
    c.cookies.clear()
    r = c.post("/api/auth/signup", json=dict(name="Test User", email=email, password=PW, company=company or email.split("@")[1], plan=plan,
                                              modules=list(modules), accept_terms=True))
    assert r.status_code == 200, r.text
    return {"x-csrf-token": c.cookies.get("dfre_csrf")}


def login(c, email, password=PW):
    c.cookies.clear()
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"x-csrf-token": c.cookies.get("dfre_csrf")}
