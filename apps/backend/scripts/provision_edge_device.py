"""Provision or revoke a dedicated W04 bearer for an existing household."""

import argparse
import os

from app.core.config import Settings
from app.core.security import new_id, token_digest
from app.db.session import create_database
from app.devices.contracts import DeviceBinding
from app.devices.models import EdgeDevice
from app.sessions.models import Household


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--household-id", required=True)
    parser.add_argument("--device-id")
    parser.add_argument("--revoke", action="store_true")
    args = parser.parse_args()
    if args.revoke and not args.device_id:
        parser.error("--revoke requires --device-id")
    binding = DeviceBinding(
        device_id=args.device_id or new_id("device"), household_id=args.household_id
    )
    token = os.environ.get("AF_EDGE_DEVICE_TOKEN", "")
    if not args.revoke and (
        not 32 <= len(token) <= 128
        or not token.isascii()
        or any(not (c.isalnum() or c in "_-") for c in token)
    ):
        parser.error("set AF_EDGE_DEVICE_TOKEN to a generated URL-safe secret of 32–128 characters")
    engine, sessions = create_database(Settings())
    try:
        with sessions.begin() as db:
            db.connection(execution_options={"isolation_level": "READ COMMITTED"})
            if db.get(Household, binding.household_id) is None:
                parser.error("household does not exist")
            device = db.get(EdgeDevice, binding.device_id, with_for_update=True)
            if device is not None and device.household_id != binding.household_id:
                parser.error("device is bound to another household")
            if device is None:
                if args.revoke:
                    parser.error("device does not exist")
                device = EdgeDevice(id=binding.device_id, household_id=binding.household_id)
                db.add(device)
            device.token_digest = None if args.revoke else token_digest(token)
        print(binding.device_id)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
