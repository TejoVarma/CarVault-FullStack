import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.utils.security import PasswordHasher
from tests.helpers import PASSWORD, register

SLOW = 0.5


@pytest.fixture
def slow_password_check(monkeypatch):
    real_verify = PasswordHasher.verify_password
    started = threading.Event()

    def slow_verify(plain, hashed):
        started.set()
        time.sleep(SLOW)
        return real_verify(plain, hashed)

    monkeypatch.setattr(PasswordHasher, "verify_password", staticmethod(slow_verify))
    return started


def post_login(client):
    response = client.post("/auth/login", json={"email": "slow@example.com", "password": PASSWORD})
    return response.status_code


def test_a_slow_login_does_not_hold_up_other_requests(client, slow_password_check):
    register(client, "slow@example.com")

    with ThreadPoolExecutor() as pool:
        login = pool.submit(post_login, client)
        assert slow_password_check.wait(timeout=2), "the login never reached the password check"

        started = time.perf_counter()
        health = client.get("/health")
        waited = time.perf_counter() - started

        assert login.result() == 200

    assert health.status_code == 200
    assert waited < SLOW / 2, f"/health waited {waited:.2f}s behind a login"


def test_two_logins_run_side_by_side(client, slow_password_check):
    register(client, "slow@example.com")

    started = time.perf_counter()
    with ThreadPoolExecutor() as pool:
        statuses = list(pool.map(lambda _: post_login(client), range(2)))
    took = time.perf_counter() - started

    assert statuses == [200, 200]
    assert took < SLOW * 1.6, f"two logins took {took:.2f}s, so they ran one after the other"
