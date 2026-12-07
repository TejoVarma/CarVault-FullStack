import json
import logging
import re

import pytest
from fastapi.testclient import TestClient

from app.logs import JsonFormatter, mask_email
from app.main import app
from tests.helpers import PASSWORD, make_owner, my_host_id, register

UUID_HEX = re.compile(r"^[0-9a-f]{32}$")


def request_lines(caplog):
    return [r for r in caplog.records if r.name == "carvault.request"]


def test_every_response_carries_a_request_id(client):
    response = client.get("/cars")

    assert UUID_HEX.match(response.headers["X-Request-ID"])


def test_one_log_line_per_request_with_the_essentials(client, caplog):
    caplog.set_level(logging.INFO)

    response = client.get("/cars")

    [line] = request_lines(caplog)
    assert line.method == "GET"
    assert line.path == "/cars"
    assert line.status == 200
    assert line.duration_ms >= 0
    assert line.request_id == response.headers["X-Request-ID"]


def test_a_safe_incoming_request_id_is_kept(client):
    response = client.get("/cars", headers={"X-Request-ID": "from-the-frontend-123"})

    assert response.headers["X-Request-ID"] == "from-the-frontend-123"


@pytest.mark.parametrize("bad_id", ["x" * 200, "has spaces", "new\nline", "<script>"])
def test_an_unsafe_incoming_request_id_is_replaced(client, bad_id):
    response = client.get("/cars", headers={"X-Request-ID": bad_id})

    assert UUID_HEX.match(response.headers["X-Request-ID"])


def test_the_request_line_names_the_logged_in_user(client, caplog):
    headers = make_owner(client, "owner@example.com")
    me = client.get("/auth/me", headers=headers).json()
    caplog.set_level(logging.INFO)

    client.get("/host-accounts/mine", headers=headers)

    [line] = request_lines(caplog)
    assert line.user_id == str(me["id"])
    assert line.getMessage().endswith(f"user={me['id']}")


def test_a_successful_login_names_the_user_on_its_request_line(client, caplog):
    register(client, "someone@example.com")
    caplog.set_level(logging.INFO)

    response = client.post("/auth/login", json={"email": "someone@example.com", "password": PASSWORD})

    [line] = request_lines(caplog)
    assert line.user_id == str(response.json()["user"]["id"])


def test_events_inside_a_request_share_its_id(client, caplog):
    register(client, "someone@example.com")
    caplog.set_level(logging.INFO)

    response = client.post("/auth/login", json={"email": "someone@example.com", "password": PASSWORD})

    request_id = response.headers["X-Request-ID"]
    assert {r.request_id for r in caplog.records if r.name.startswith("carvault")} == {request_id}


def test_a_failed_login_is_logged_without_the_password_or_full_email(client, caplog):
    register(client, "someone@example.com")
    caplog.set_level(logging.INFO)

    client.post("/auth/login", json={"email": "someone@example.com", "password": "WrongPassw0rd!"})

    failed = [r for r in caplog.records if r.getMessage().startswith("login failed")]
    assert len(failed) == 1
    assert failed[0].levelno == logging.WARNING
    assert "so***@example.com" in failed[0].getMessage()
    assert "someone@example.com" not in caplog.text
    assert "WrongPassw0rd!" not in caplog.text
    assert PASSWORD not in caplog.text


def test_tokens_never_reach_the_logs(client, caplog):
    register(client, "someone@example.com")
    caplog.set_level(logging.DEBUG)

    response = client.post("/auth/login", json={"email": "someone@example.com", "password": PASSWORD})
    client.get("/auth/me", headers={"Authorization": f"Bearer {response.json()['access_token']}"})

    assert response.json()["access_token"] not in caplog.text


def test_creating_a_car_is_logged_as_an_event(client, owner_headers, caplog):
    host_id = my_host_id(client, owner_headers)
    caplog.set_level(logging.INFO)

    created = client.post(
        f"/host-accounts/{host_id}/cars",
        headers=owner_headers,
        json={"make": "Maruti", "model": "Swift", "year": 2022, "category": "hatchback",
              "city": "Hyderabad", "daily_rate": "1800.00"},
    ).json()

    messages = [r.getMessage() for r in caplog.records]
    assert f"car created car={created['id']} host={host_id}" in messages


@pytest.fixture
def boom_route():
    def boom():
        raise RuntimeError("something exploded")

    app.add_api_route("/boom-for-tests", boom)
    route = app.router.routes[-1]
    yield
    app.router.routes.remove(route)


def test_an_unhandled_error_is_logged_with_its_traceback(boom_route, caplog):
    caplog.set_level(logging.INFO)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom-for-tests")

    assert response.status_code == 500
    assert UUID_HEX.match(response.headers["X-Request-ID"])
    assert response.json()["request_id"] == response.headers["X-Request-ID"]
    assert "something exploded" not in response.text
    [error] = [r for r in caplog.records if r.levelno == logging.ERROR and r.name.startswith("carvault")]
    assert error.exc_info is not None
    assert "something exploded" in caplog.text
    [line] = request_lines(caplog)
    assert line.status == 500
    assert line.request_id == error.request_id


def test_json_lines_are_valid_json_with_the_request_fields():
    record = logging.LogRecord("carvault.request", logging.INFO, __file__, 1, "GET /cars 200", None, None)
    record.request_id = "abc"
    record.method = "GET"
    record.path = "/cars"
    record.status = 200
    record.duration_ms = 12.5
    record.user_id = None

    line = json.loads(JsonFormatter().format(record))

    assert line["level"] == "INFO"
    assert line["logger"] == "carvault.request"
    assert line["message"] == "GET /cars 200"
    assert line["request_id"] == "abc"
    assert line["status"] == 200
    assert line["duration_ms"] == 12.5
    assert "time" in line


@pytest.mark.parametrize(
    "email, masked",
    [
        ("someone@example.com", "so***@example.com"),
        ("a@x.in", "a***@x.in"),
        ("ab@x.com", "a***@x.com"),
        ("abcd@x.com", "ab***@x.com"),
        ("not-an-email", "***"),
    ],
)
def test_mask_email(email, masked):
    assert mask_email(email) == masked


def test_a_line_break_in_the_path_cannot_forge_a_log_line(client, caplog):
    caplog.set_level(logging.INFO)

    client.get("/x%0a2026-01-01 INFO carvault.auth [abc] login ok user=admin")

    [line] = request_lines(caplog)
    assert "\n" not in line.getMessage()
    assert "\n" not in line.path
    assert "\\n" in line.getMessage()


def test_a_very_long_path_is_cut_short_in_the_log(client, caplog):
    caplog.set_level(logging.INFO)

    client.get("/" + "a" * 5000)

    [line] = request_lines(caplog)
    assert len(line.path) <= 200


def test_database_errors_do_not_carry_the_values_that_were_sent():
    from app.database import engine

    assert engine.hide_parameters


def test_the_text_format_does_not_change_the_record_other_handlers_see():
    from app.logs import TextFormatter

    record = logging.LogRecord("carvault.test", logging.INFO, __file__, 1, "hello", None, None)
    record.request_id = None

    assert "[-] hello" in TextFormatter().format(record)
    assert record.request_id is None


def test_a_bad_log_level_falls_back_to_info(monkeypatch):
    from app.logs import setup_logging

    monkeypatch.setenv("LOG_LEVEL", "garbage")
    setup_logging()

    assert logging.getLogger().level == logging.INFO
