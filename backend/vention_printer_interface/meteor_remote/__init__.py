"""Meteor Remote API (MRA) client: drive MetPrint / MetIndustrial over TCP/JSON.

Stdlib-only so the same package works on the controller PC (``localhost``) or any other machine
that can reach the controller PC's ports 5555/5556. See
docs/superpowers/specs/2026-12-08-meteor-remote-api-integration-design.md.
"""

from .client import MeteorClient, MeteorConnectionError, MeteorError
from .protocol import (
    DEFAULT_DOWNLINK_PORT,
    DEFAULT_UPLINK_PORT,
    DocState,
    JobEvent,
    JobState,
    Operate,
    Result,
    Sig,
    signal_id,
)
from .spit import SpitInterlockError, SpitPolicy, SpitRecord, SpitScheduler

__all__ = [
    "DEFAULT_DOWNLINK_PORT",
    "DEFAULT_UPLINK_PORT",
    "DocState",
    "JobEvent",
    "JobState",
    "MeteorClient",
    "MeteorConnectionError",
    "MeteorError",
    "Operate",
    "Result",
    "Sig",
    "SpitInterlockError",
    "SpitPolicy",
    "SpitRecord",
    "SpitScheduler",
    "signal_id",
]
