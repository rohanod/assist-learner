"""Ask an unlocked phone or watch to approve one sensitive action.

Each request carries a fresh secret per device. Only the first valid answer
counts, only while the request is waiting, and only from the account that owns
the device it was sent to. Everything else, including a spoken yes, is ignored.
"""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
import logging
import secrets

from homeassistant.core import Event, HomeAssistant, callback

_LOGGER = logging.getLogger(__name__)

APPROVAL_TIMEOUT = 30.0
EVENT_NOTIFICATION_ACTION = "mobile_app_notification_action"
_PREFIX = "ASSIST_LEARNER_"


class Decision(StrEnum):
    """How a request ended."""

    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    UNAVAILABLE = "unavailable"


@dataclass(slots=True)
class _Pending:
    future: asyncio.Future[Decision]
    # Action id -> (decision, account that may answer).
    answers: dict[str, tuple[Decision, str]] = field(default_factory=dict)


def _registrations(hass: HomeAssistant) -> dict[str, str]:
    """Return {notify service: owning user id} for every registered mobile app."""
    if "mobile_app" not in hass.config.components:
        return {}
    from homeassistant.components.mobile_app.util import get_notify_service  # noqa: PLC0415

    found: dict[str, str] = {}
    for entry in hass.config_entries.async_loaded_entries("mobile_app"):
        service = get_notify_service(hass, entry.data["webhook_id"])
        if service and (user_id := entry.data.get("user_id")):
            found[service] = user_id
    return found


class Approvals:
    """Sends approval requests and matches their answers."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize."""
        self._hass = hass
        self._by_id: dict[int, _Pending] = {}
        self._counter = 0

    @callback
    def async_start(self):
        """Listen for answers. Returns the unsubscribe callback."""
        return self._hass.bus.async_listen(EVENT_NOTIFICATION_ACTION, self._on_action)

    @callback
    def async_available(self, devices: Iterable[str]) -> list[str]:
        """Return the configured devices that can be asked right now."""
        owners = _registrations(self._hass)
        return [
            device
            for device in devices
            if device in owners and self._hass.services.has_service("notify", device)
        ]

    @callback
    def _on_action(self, event: Event) -> None:
        action = event.data.get("action")
        if not isinstance(action, str) or not action.startswith(_PREFIX):
            return
        for pending in self._by_id.values():
            if (answer := pending.answers.get(action)) is None:
                continue
            decision, owner = answer
            if event.context.user_id != owner:
                _LOGGER.warning("Ignored an approval answer from another account")
                return
            if not pending.future.done():
                pending.future.set_result(decision)
            return
        _LOGGER.debug("Ignored an answer to a request that is no longer waiting")

    async def async_request(
        self, devices: Iterable[str], summary: str, *, timeout: float = APPROVAL_TIMEOUT
    ) -> Decision:
        """Show the action on every device and wait for the first answer."""
        owners = _registrations(self._hass)
        targets = self.async_available(devices)
        if not targets:
            return Decision.UNAVAILABLE

        self._counter += 1
        request_id = self._counter
        pending = _Pending(self._hass.loop.create_future())
        self._by_id[request_id] = pending
        tag = f"{_PREFIX.lower()}{secrets.token_hex(8)}"
        reached: list[str] = []
        try:
            payloads = {}
            for device in targets:
                approve = f"{_PREFIX}APPROVE_{secrets.token_urlsafe(24)}"
                deny = f"{_PREFIX}DENY_{secrets.token_urlsafe(24)}"
                pending.answers[approve] = (Decision.APPROVED, owners[device])
                pending.answers[deny] = (Decision.DENIED, owners[device])
                payloads[device] = {
                    "title": "Approve this action?",
                    "message": summary,
                    "data": {
                        "tag": tag,
                        # Android equivalents, ignored by iOS.
                        "ttl": 0,
                        "priority": "high",
                        "timeout": int(timeout),
                        "push": {"interruption-level": "time-sensitive"},
                        "actions": [
                            {
                                "action": approve,
                                "title": "Approve",
                                "authenticationRequired": True,
                                "activationMode": "background",
                            },
                            {
                                "action": deny,
                                "title": "Deny",
                                "destructive": True,
                                "activationMode": "background",
                            },
                        ],
                    },
                }
            async with asyncio.timeout(timeout):
                results = await asyncio.gather(
                    *(self._async_send(device, payloads[device]) for device in targets)
                )
                reached = [d for d, sent in zip(targets, results, strict=True) if sent]
                if not reached:
                    return Decision.UNAVAILABLE
                return await pending.future
        except TimeoutError:
            return Decision.EXPIRED
        finally:
            # From here on every answer is late.
            del self._by_id[request_id]
            for device in reached:
                self._hass.async_create_task(
                    self._async_send(
                        device, {"message": "clear_notification", "data": {"tag": tag}}
                    ),
                    eager_start=False,
                )

    async def async_tell(self, devices: Iterable[str], message: str) -> None:
        """Tell the approval devices how a request ended."""
        for device in self.async_available(devices):
            await self._async_send(device, {"message": message})

    async def _async_send(self, device: str, data: dict) -> bool:
        try:
            await self._hass.services.async_call("notify", device, data, blocking=True)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Couldn't reach %s: %s", device, err)
            return False
        return True
