"""Shared helpers for auction services: locking order, team status, completion checks."""
from django.utils import timezone

from ..models import AuctionEvent, AuctionLot, AuctionSettings, Member, PremiumReservation, Team, TeamMember
from . import broadcast
from .audit import activity
from .errors import AuctionError


def lock_event(event_id):
    """
    Lock the auction event row. *Every* mutating auction operation starts here, which
    serialises all state changes for one auction (cheap: there are only a handful of
    captains) and gives a single, deadlock-free lock order: event → lot → team → member.
    """
    try:
        event = AuctionEvent.objects.select_for_update().get(pk=event_id)
    except AuctionEvent.DoesNotExist:
        raise AuctionError("Auction not found.", code="not_found", status=404)
    cfg = AuctionSettings.objects.get(event=event)
    return event, cfg


def lock_team(team_id, event):
    try:
        return Team.objects.select_for_update().get(pk=team_id, event=event)
    except Team.DoesNotExist:
        raise AuctionError("Team not found.", code="not_found", status=404)


def lock_member(member_id, event):
    try:
        return Member.objects.select_for_update().get(pk=member_id, event=event)
    except Member.DoesNotExist:
        raise AuctionError("Member not found.", code="not_found", status=404)


def current_lot(event, lock=True):
    if not event.current_lot_id:
        return None
    qs = AuctionLot.objects.select_for_update() if lock else AuctionLot.objects
    return qs.get(pk=event.current_lot_id)


def active_lot(event, lock=True):
    lot = current_lot(event, lock)
    if lot and lot.status in AuctionLot.ACTIVE_STATUSES:
        return lot
    return None


def refresh_team_status(team):
    if team.status == Team.Status.LOCKED:
        return
    allocated = TeamMember.objects.filter(team=team).count()
    held = PremiumReservation.objects.filter(team=team, status=PremiumReservation.Status.HELD).count()
    new = Team.Status.FULL if allocated + held >= team.member_capacity else Team.Status.ACTIVE
    if new != team.status:
        team.status = new
        team.save(update_fields=["status", "updated_at"])


def remaining_pool(event):
    return Member.objects.filter(event=event, status__in=[*Member.POOL_STATUSES, Member.Status.LIVE,
                                                          Member.Status.PREMIUM_HOLD]).count()


def maybe_complete(event, user=None):
    """Completes the auction automatically once every member is allocated."""
    if event.status == AuctionEvent.Status.COMPLETED:
        return False
    if active_lot(event, lock=False):
        return False
    if remaining_pool(event) > 0:
        return False
    if not Member.objects.filter(event=event).exists():
        return False
    _complete(event)
    return True


def _complete(event):
    event.status = AuctionEvent.Status.COMPLETED
    event.completed_at = timezone.now()
    event.save(update_fields=["status", "completed_at", "updated_at"])
    if event.current_round_id:
        event.current_round.ended_at = timezone.now()
        event.current_round.save(update_fields=["ended_at"])
    activity(event, "control", "🏆 Auction completed – all teams are final!")
    broadcast.emit(event, "auction_completed")
