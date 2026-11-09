"""Real PostgreSQL persistence, lease recovery and role isolation; no phone/Agent simulation."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from fridge_bridge.contracts import (
    ClaimInput,
    GrantRegistration,
    Heartbeat,
    Renewal,
    ToolInput,
    token_hash,
)
from sqlalchemy import text

from relay_app.application import create_app
from relay_app.config import ROOT
from relay_app.db import now
from relay_app.errors import RelayError
from relay_app.models import Installation
from relay_app.service import RelayService

pytestmark = pytest.mark.postgres


@pytest.fixture
def relay(postgres_database, postgres_settings):
    with postgres_database.begin() as db:
        db.add(
            Installation(
                id="phone_1",
                coordinator_hash=token_hash("coordinator-test"),
                connector_hash=token_hash("connector-test"),
            )
        )
    service = RelayService(postgres_database, postgres_settings)
    grant = GrantRegistration(
        grant_id="grant_1",
        request_id="request_1",
        task_id="task_1",
        invocation_id="invoke_1",
        context_id="context_1",
        role="planner",
        allowed_tools=["fridge_context"],
        token_sha256=token_hash("grant-test"),
        expires_at=now() + timedelta(seconds=120),
    )
    service.register("phone_1", grant)
    service.heartbeat(
        "phone_1",
        Heartbeat(consumer_id="connector_1", capabilities=["fridge_context"], backend_ready=True),
    )
    return service


def test_migration_matches_metadata_and_relay_health(postgres_database, postgres_settings):
    with patch.dict(
        os.environ,
        {
            "AF_RELAY_DATABASE_URL": postgres_settings.database_url.get_secret_value(),
            "AF_RELAY_ENV": "test",
        },
    ):
        command.check(Config(str(ROOT / "alembic.ini")))
    with TestClient(create_app(postgres_settings)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200
    with postgres_database() as db:
        assert db.scalar(text("SHOW transaction_isolation")) == "read committed"


def test_claim_response_loss_and_restart_reconstructs_same_lease(
    relay, postgres_database, postgres_settings
):
    command_id = relay.enqueue("grant_1", "fridge_context", ToolInput(execution_id="execution_1"))
    request = ClaimInput(claim_id="claim_1", consumer_id="connector_1", wait_seconds=0)
    finished, first = relay.claim_step("phone_1", request)
    assert finished and first.command_id == command_id
    # New service and pooled connections represent restarting the process without losing DB state.
    postgres_database.kw["bind"].dispose()
    restored = RelayService(postgres_database, postgres_settings)
    _, replay = restored.claim_step("phone_1", request)
    assert replay.lease_token == first.lease_token and replay.delivery_attempt == 1
    assert (
        restored.enqueue("grant_1", "fridge_context", ToolInput(execution_id="execution_1"))
        == command_id
    )
    renewal = Renewal(
        execution_id=first.execution_id, delivery_attempt=1, lease_token=first.lease_token
    )
    assert restored.renew("phone_1", command_id, renewal)["stop_requested"] is False


def test_concurrent_claims_respect_single_phone_slot(relay):
    relay.enqueue("grant_1", "fridge_context", ToolInput(execution_id="execution_1"))
    relay.enqueue("grant_1", "fridge_context", ToolInput(execution_id="execution_2"))

    def claim(index):
        return relay.claim_step(
            "phone_1",
            ClaimInput(claim_id=f"claim_{index}", consumer_id=f"consumer_{index}", wait_seconds=0),
        )[1]

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(claim, range(2)))
    assert sum(value is not None for value in results) == 1


def test_coordinator_and_connector_credentials_cannot_be_substituted(relay):
    assert relay.authenticate("Bearer connector-test", "connector") == "phone_1"
    with pytest.raises(RelayError) as error:
        relay.authenticate("Bearer coordinator-test", "connector")
    assert error.value.status == 401


def test_empty_claim_replay_does_not_take_later_command(relay):
    request = ClaimInput(claim_id="empty_claim", consumer_id="connector_1", wait_seconds=0)
    assert relay.claim_step("phone_1", request) == (True, None)
    relay.enqueue("grant_1", "fridge_context", ToolInput(execution_id="later_execution"))
    assert relay.claim_step("phone_1", request) == (True, None)
