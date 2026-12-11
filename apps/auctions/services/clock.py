"""
Server-authoritative auction clock.

The deadline of the running lot is stored in the database (``AuctionLot.closes_at``);
clients only render it. ``tick`` closes expired lots and announces "Going once / Going
twice". It is idempotent and lock-protected, so running it in several processes at the
same time is harmless. It runs either embedded in the ASGI process (a daemon thread) or
as ``python manage.py auction_clock``.
"""
import logging
import threading
import time

from django.db import close_old_connections, transaction
from django.utils import timezone

from ..models import AuctionEvent, AuctionLot
from . import broadcast
from .common import lock_event

logger = logging.getLogger("teambid")
_started = False
_lock = threading.Lock()


def tick(now=None):
    from .engine import close_bidding

    now = now or timezone.now()
    closed = 0
    lots = AuctionLot.objects.filter(status=AuctionLot.Status.OPEN, event__status=AuctionEvent.Status.LIVE,
                                     closes_at__isnull=False).select_related("event__settings")
    for lot in lots:
        cfg = lot.event.settings
        remaining = (lot.closes_at - now).total_seconds()
        if remaining <= 0:
            if close_bidding(lot.event_id, by_timer=True, expected_lot_id=lot.id, now=now):
                closed += 1
            continue
        wanted = ""
        if remaining <= cfg.going_twice_at:
            wanted = AuctionLot.CallState.TWICE
        elif remaining <= cfg.going_once_at:
            wanted = AuctionLot.CallState.ONCE
        if wanted and wanted != lot.call_state:
            _announce(lot.event_id, lot.id, wanted)
    return closed


def _announce(event_id, lot_id, call_state):
    with transaction.atomic():
        event, cfg = lock_event(event_id)
        lot = AuctionLot.objects.select_for_update().filter(pk=lot_id, status=AuctionLot.Status.OPEN).first()
        if not lot or lot.call_state == call_state or event.current_lot_id != lot.id:
            return
        if call_state == AuctionLot.CallState.ONCE and lot.call_state == AuctionLot.CallState.TWICE:
            return
        lot.call_state = call_state
        lot.save(update_fields=["call_state", "updated_at"])
        broadcast.emit(event, "going_" + call_state, {"lot_id": lot.id})


def run_forever(interval=0.25, stop_event=None):
    logger.info("Auction clock running (interval %.2fs)", interval)
    while not (stop_event and stop_event.is_set()):
        try:
            close_old_connections()
            tick()
        except Exception:
            logger.exception("Auction clock tick failed")
        time.sleep(interval)


def start_embedded_clock():
    global _started
    from django.conf import settings

    with _lock:
        if _started:
            return
        _started = True
    t = threading.Thread(target=run_forever, kwargs={"interval": settings.AUCTION_CLOCK_INTERVAL},
                         name="teambid-clock", daemon=True)
    t.start()
