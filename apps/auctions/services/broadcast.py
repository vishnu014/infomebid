"""
Real-time fan-out. Messages are sent only from ``transaction.on_commit`` callbacks so a
client can never see a state that was rolled back. Every message carries a full public
snapshot read *after* the commit, plus a monotonically increasing ``version``.
"""
import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.db.models import F

from ..models import AuctionEvent

logger = logging.getLogger("teambid")


def group_name(event_id):
    return f"auction_{event_id}"


def bump(event: AuctionEvent):
    AuctionEvent.objects.filter(pk=event.pk).update(state_version=F("state_version") + 1)


def send_now(event_id, event_type, data=None):
    from .state import public_state

    layer = get_channel_layer()
    if layer is None:
        return
    try:
        snapshot = public_state(event_id)
        async_to_sync(layer.group_send)(group_name(event_id), {
            "type": "auction.message", "event_type": event_type, "data": data or {}, "state": snapshot,
        })
    except Exception:  # never let a broadcast failure break a committed auction action
        logger.exception("Broadcast failed for event %s (%s)", event_id, event_type)


def emit(event: AuctionEvent, event_type: str, data=None):
    """Bump the version inside the current transaction and broadcast after commit."""
    bump(event)
    event_id = event.pk
    transaction.on_commit(lambda: send_now(event_id, event_type, data))
