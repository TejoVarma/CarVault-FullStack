from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.database import engine

SERVER_DIR = Path(__file__).resolve().parent.parent
BEFORE_HOST_ACCOUNTS = "ff8e8cb7f440"


@pytest.fixture
def alembic_config():
    config = Config(str(SERVER_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(SERVER_DIR / "alembic"))
    yield config
    command.upgrade(config, "head")


def query(sql):
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(sql))]


def test_backfill_gives_every_existing_owner_a_host_account(alembic_config):
    command.downgrade(alembic_config, BEFORE_HOST_ACCOUNTS)
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO users (id, email, password_hash, first_name, last_name, phone, is_active, roles,
                               business_profile, business_verified, date_became_car_owner, created_at, updated_at)
            VALUES
              ('00000000-0000-0000-0000-00000000000a', 'upgraded@example.com', 'x', 'Asha', 'Rao', '9000000001',
               true, ARRAY['customer','car_owner'],
               '{"business_info": {"business_name": "Asha Drives", "business_phone": "9111111111",
                                   "business_description": "Clean cars"},
                 "rental_policies": {"pickup_instructions": "Gate 2"}}',
               true, '2026-08-01 10:00:00', now(), now()),
              ('00000000-0000-0000-0000-00000000000b', 'registered@example.com', 'x', 'Tejo', 'Varma', '9000000002',
               true, ARRAY['customer','car_owner'], NULL, false, '2026-08-02 09:30:00', now(), now()),
              ('00000000-0000-0000-0000-00000000000c', 'roleless@example.com', 'x', 'Kiran', 'Das', NULL,
               true, ARRAY['customer'], NULL, false, NULL, '2026-07-01 00:00:00', now()),
              ('00000000-0000-0000-0000-00000000000d', 'renter@example.com', 'x', 'Priya', 'S', NULL,
               true, ARRAY['customer'], NULL, false, NULL, now(), now()),
              ('00000000-0000-0000-0000-00000000000e', 'longname@example.com', 'x', 'Long', 'Name', NULL,
               true, ARRAY['customer','car_owner'],
               jsonb_build_object('business_info', jsonb_build_object(
                   'business_name', repeat('N', 200), 'business_phone', '+91 98765 43210 ext 12345')),
               false, '2026-08-03 00:00:00', now(), now())
        """))
        conn.execute(text("""
            INSERT INTO cars (id, owner_id, make, model, year, category, city, daily_rate, is_active, created_at, updated_at)
            VALUES
              ('00000000-0000-0000-0000-0000000000c1', '00000000-0000-0000-0000-00000000000a',
               'Maruti', 'Swift', 2022, 'hatchback', 'Hyderabad', 1800, true, now(), now()),
              ('00000000-0000-0000-0000-0000000000c2', '00000000-0000-0000-0000-00000000000a',
               'Hyundai', 'Creta', 2023, 'suv', 'Hyderabad', 3500, true, now(), now()),
              ('00000000-0000-0000-0000-0000000000c3', '00000000-0000-0000-0000-00000000000c',
               'Tata', 'Nexon', 2024, 'suv', 'Pune', 3200, true, now(), now())
        """))

    command.upgrade(alembic_config, "head")

    hosts = query("""
        SELECT u.email, h.name, h.kind, h.phone, h.description, h.pickup_instructions, h.verified,
               to_char(h.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI'), m.role
        FROM memberships m JOIN host_accounts h ON h.id = m.host_id JOIN users u ON u.id = m.user_id
        ORDER BY u.email
    """)
    assert hosts == [
        ("longname@example.com", "N" * 120, "individual", "+91 98765 43210 ext ", None, None, False, "2026-08-03 00:00", "owner"),
        ("registered@example.com", "Tejo's Cars", "individual", "9000000002", None, None, False, "2026-08-02 09:30", "owner"),
        ("roleless@example.com", "Kiran's Cars", "individual", None, None, None, False, "2026-07-01 00:00", "owner"),
        ("upgraded@example.com", "Asha Drives", "individual", "9111111111", "Clean cars", "Gate 2", True, "2026-08-01 10:00", "owner"),
    ]

    cars = query("""
        SELECT c.model, u.email
        FROM cars c JOIN memberships m ON m.host_id = c.host_id JOIN users u ON u.id = m.user_id
        ORDER BY c.model
    """)
    assert cars == [("Creta", "upgraded@example.com"), ("Nexon", "roleless@example.com"), ("Swift", "upgraded@example.com")]
    assert query("SELECT count(*) FROM cars WHERE host_id IS NULL") == [(0,)]
    assert query("SELECT legacy_profile #>> '{rental_policies,pickup_instructions}' FROM host_accounts WHERE name = 'Asha Drives'") == [("Gate 2",)]


def test_migrations_downgrade_and_upgrade_cleanly(alembic_config):
    command.downgrade(alembic_config, BEFORE_HOST_ACCOUNTS)
    assert query("SELECT to_regclass('host_accounts')") == [(None,)]

    command.upgrade(alembic_config, "head")
    assert query("SELECT to_regclass('host_accounts')::text") == [("host_accounts",)]
