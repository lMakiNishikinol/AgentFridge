"""One scheduled V2 batch, or the private read connector on its own installation."""

import argparse
import importlib
import os

import httpx
from fridge_bridge.contracts import ID
from pydantic import TypeAdapter

from app.bridge.config import BridgeSettings
from app.core.config import Settings
from app.db.session import create_database
from app.night_learning.connector import poll_read
from app.night_learning.runner import run_night


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    learn = actions.add_parser("run")
    learn.add_argument("household_id")
    connector = actions.add_parser("connector-once")
    connector.add_argument("consumer_id")
    args = parser.parse_args()
    settings = Settings()
    engine, sessions = create_database(settings)
    try:
        if args.action == "run":
            target = os.environ.get("AF_NIGHT_COMPUTE_FACTORY", "")
            module, separator, attribute = target.partition(":")
            if not separator or not module or not attribute:
                parser.error("set AF_NIGHT_COMPUTE_FACTORY to an authorized module:factory")
            compute = getattr(importlib.import_module(module), attribute)()
            household = TypeAdapter(ID).validate_python(args.household_id)
            receipt = run_night(sessions, household, compute)
            if receipt is not None:
                print(receipt.model_dump_json())
        else:
            bridge = BridgeSettings()
            identity = TypeAdapter(ID).validate_python(args.consumer_id)
            with httpx.Client(timeout=bridge.poll_wait_seconds + 10, trust_env=False) as client:
                poll_read(client, bridge, sessions, identity)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
