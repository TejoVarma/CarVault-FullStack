import pytest

from tests.helpers import CAR, become_owner, create_car, login_headers, my_host_id, register, run_sql

UNKNOWN_ID = "00000000-0000-0000-0000-000000000000"


def add_member(host_id, email, role):
    run_sql(
        """
        INSERT INTO memberships (id, host_id, user_id, role)
        SELECT gen_random_uuid(), :host_id, id, :role FROM users WHERE email = :email
        """,
        host_id=host_id,
        email=email,
        role=role,
    )


@pytest.fixture
def staff_headers(client, owner_headers):
    register(client, "staff@example.com")
    add_member(my_host_id(client, owner_headers), "staff@example.com", "staff")
    return login_headers(client, "staff@example.com")


def test_becoming_a_car_owner_creates_an_individual_host_account(client, customer_headers):
    response = become_owner(client, customer_headers)

    assert response.status_code == 200
    accounts = client.get("/host-accounts/mine", headers=customer_headers).json()
    assert len(accounts) == 1
    assert accounts[0]["name"] == "Test Rentals"
    assert accounts[0]["kind"] == "individual"
    assert accounts[0]["role"] == "owner"
    assert accounts[0]["timezone"] == "Asia/Kolkata"
    assert response.json()["host_account"]["id"] == accounts[0]["id"]


def test_registering_as_an_owner_creates_a_host_account_named_after_them(client):
    register(client, "solo@example.com", first_name="Tejo", initial_role="car_owner", phone="9876543210")
    headers = login_headers(client, "solo@example.com")

    accounts = client.get("/host-accounts/mine", headers=headers).json()

    assert [(a["name"], a["role"]) for a in accounts] == [("Tejo's Cars", "owner")]


def test_customers_have_no_host_accounts(client, customer_headers):
    assert client.get("/host-accounts/mine", headers=customer_headers).json() == []


def test_staff_can_list_and_edit_the_hosts_cars(client, car, staff_headers):
    listed = client.get(f"/host-accounts/{car['host_id']}/cars", headers=staff_headers)
    edited = client.patch(f"/cars/{car['id']}", json={"daily_rate": "2100.00"}, headers=staff_headers)
    added = client.post(f"/host-accounts/{car['host_id']}/cars", json={**CAR, "model": "Dzire"}, headers=staff_headers)

    assert [c["id"] for c in listed.json()] == [car["id"]]
    assert edited.status_code == 200
    assert added.status_code == 201


def test_staff_cannot_delete_cars(client, car, staff_headers):
    response = client.delete(f"/cars/{car['id']}", headers=staff_headers)

    assert response.status_code == 403
    assert client.get(f"/cars/{car['id']}").status_code == 200


def test_a_removed_member_loses_access_immediately(client, car, staff_headers):
    run_sql("DELETE FROM memberships WHERE role = 'staff'")

    assert client.get(f"/host-accounts/{car['host_id']}/cars", headers=staff_headers).status_code == 404
    assert client.patch(f"/cars/{car['id']}", json={"daily_rate": "1.00"}, headers=staff_headers).status_code == 404


def test_hosts_cannot_see_each_others_cars(client, car, other_owner_headers):
    create_car(client, other_owner_headers, model="Dzire")

    response = client.get(f"/host-accounts/{car['host_id']}/cars", headers=other_owner_headers)

    assert response.status_code == 404


@pytest.mark.parametrize("host_id", [UNKNOWN_ID])
def test_unknown_host_account_is_404(client, owner_headers, host_id):
    assert client.get(f"/host-accounts/{host_id}/cars", headers=owner_headers).status_code == 404
    assert client.post(f"/host-accounts/{host_id}/cars", json=CAR, headers=owner_headers).status_code == 404


def test_host_routes_need_a_login(client, car):
    assert client.get(f"/host-accounts/{car['host_id']}/cars").status_code == 401
    assert client.get("/host-accounts/mine").status_code == 401


def test_malformed_host_id_is_422(client, owner_headers):
    assert client.get("/host-accounts/abc/cars", headers=owner_headers).status_code == 422


def test_cars_listed_through_a_host_belong_to_it(client, owner_headers):
    host_id = my_host_id(client, owner_headers)

    car = create_car(client, owner_headers)

    assert car["host_id"] == host_id
    assert client.get(f"/cars/{car['id']}").json()["host_id"] == host_id


def test_too_long_owner_details_are_rejected_not_crashing(client, customer_headers):
    long_phone = register(client, "phone@example.com", initial_role="car_owner", phone="98765 43210 98765 43210")
    long_name = client.post(
        "/auth/become-car-owner",
        json={"business_name": "N" * 121, "business_phone": "9876543210"},
        headers=customer_headers,
    )

    assert long_phone.status_code == 422
    assert long_name.status_code == 422


def test_becoming_an_owner_twice_at_once_creates_one_host_account(client, customer_headers):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from fastapi.testclient import TestClient

    from app.main import app

    start = Barrier(2)

    def attempt(_):
        with TestClient(app) as other_client:
            start.wait()
            return become_owner(other_client, customer_headers).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(attempt, range(2)))

    assert codes == [200, 400]
    assert len(client.get("/host-accounts/mine", headers=customer_headers).json()) == 1
