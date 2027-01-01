"""A disposable, migrated PostgreSQL database for the Safety D20 tests.

The database URL comes from ``TOWNLIGHT_SAFETY_TEST_PG_URL`` when it is set, so
a developer can point the tests at a throwaway server.  Otherwise a
``pgvector/pgvector:pg16`` container is started with testcontainers, the same
idea as Library's ``tests/_pg.py``.  When neither is available the tests skip
with one clear reason instead of failing.

Both fixtures are imported into the PostgreSQL test modules, which is why this
file does not match ``test_*.py`` and is not collected on its own.
"""

import os

import pytest
import sqlalchemy as sa

PG_URL_ENV = "TOWNLIGHT_SAFETY_TEST_PG_URL"
PG_REQUIRED_ENV = "TOWNLIGHT_SAFETY_TEST_REQUIRE_PG"

TABLES = (
    "civicsafety_d20_audit_events",
    "civicsafety_d20_releases",
    "civicsafety_d20_items",
    "townlight_core_source_links",
    "townlight_core_source_approvals",
    "townlight_core_source_revisions",
    "townlight_core_source_items",
)


def _skip_or_fail(reason: str) -> None:
    """Skip when no PostgreSQL is available, or fail when CI requires it."""
    required = os.environ.get(PG_REQUIRED_ENV, "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if required:
        pytest.fail(f"{PG_REQUIRED_ENV} is set but {reason}")
    pytest.skip(reason)


@pytest.fixture(scope="session")
def pg_database():
    """A migrated PostgreSQL database URL, or skip with one clear reason."""
    url = os.environ.get(PG_URL_ENV)
    if url:
        _migrate(url)
        yield url
        return
    try:
        from testcontainers.postgres import PostgresContainer
    except ImportError:
        _skip_or_fail(
            f"{PG_URL_ENV} is not set and testcontainers is not installed; set the "
            "variable to a disposable PostgreSQL database or install the dev extras"
        )
        return
    try:
        container = PostgresContainer("pgvector/pgvector:pg16")
        container.start()
    except Exception as error:  # noqa: BLE001 - any start failure means no Docker
        _skip_or_fail(
            f"{PG_URL_ENV} is not set and Docker/testcontainers could not start "
            f"pgvector/pgvector:pg16: {error}"
        )
        return
    try:
        url = container.get_connection_url()
        _migrate(url)
        yield url
    finally:
        container.stop()


def _migrate(url):
    """Migrate an empty database to Core's head and add the Safety D20 tables."""
    from civicsafety.d20_pg import ensure_safety_schema

    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            present = connection.execute(
                sa.text("SELECT to_regclass('townlight_core_source_revisions')")
            ).scalar()
        if present is None:
            from townlight_core.migrations.runner import upgrade_to_head

            previous = os.environ.get("DATABASE_URL")
            os.environ["DATABASE_URL"] = url
            try:
                upgrade_to_head()
            finally:
                if previous is None:
                    os.environ.pop("DATABASE_URL", None)
                else:
                    os.environ["DATABASE_URL"] = previous
        ensure_safety_schema(engine)
    finally:
        engine.dispose()


@pytest.fixture()
def engine(pg_database):
    """Connect to the migrated database with the Safety tables emptied."""
    created = sa.create_engine(pg_database)
    with created.begin() as connection:
        connection.execute(sa.text(f"TRUNCATE {', '.join(TABLES)}"))
    try:
        yield created
    finally:
        created.dispose()
