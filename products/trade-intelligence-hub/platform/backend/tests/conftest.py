import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp()
os.environ["TIH_DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["TIH_SECRET_KEY"] = "test-secret-key-for-unit-tests-only"
os.environ["TIH_SUPERADMIN_EMAILS"] = '["staff@dataforge.test"]'
os.environ["TIH_LOG_LEVEL"] = "WARNING"
os.environ["TIH_SIGNUP_RATE_PER_HOUR"] = "1000"
os.environ["TIH_PAYSTACK_SECRET_KEY"] = "sk_test_paystack"
os.environ["TIH_STRIPE_WEBHOOK_SECRET"] = "whsec_test"

from fastapi.testclient import TestClient  # noqa: E402

from trade_intel.app import app  # noqa: E402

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
    return {"x-csrf-token": c.cookies.get("tih_csrf")}


def login(c, email, password=PW):
    c.cookies.clear()
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"x-csrf-token": c.cookies.get("tih_csrf")}

