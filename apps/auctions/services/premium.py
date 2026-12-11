"""
Premium member rules – kept in one module so they can be changed without touching the
bidding engine.

Default flow
------------
1. A captain nominates one eligible member as their premium target (``nominate``).
2. The member is auctioned normally from the opening bid.
3. When the nominating captain's bid reaches ``premium_threshold`` (while the price is
   still below it) the hold triggers (``try_trigger_hold`` – called by the bidding
   engine inside its transaction): the member goes to *Premium Hold* and exactly
   ``premium_price`` points move from available → reserved.
4. The administrator confirms (reserved → spent, member joins the team) or cancels
   (reserved → available, member back in the pool).

Conflicts: with the ``first_bid`` policy several captains may nominate the same member
and the first qualifying bid accepted by the server wins (all bids are serialised by the
event row lock). With ``first_nomination`` the first captain to nominate owns it.
"""
from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import (AuctionLot, AuctionSettings, Member, PremiumNomination, PremiumReservation, TeamMember)
from . import broadcast, budget, ledger
from .audit import activity, audit
from .common import lock_event, lock_member, lock_team, maybe_complete, refresh_team_status
from .errors import AuctionError

NS = PremiumNomination.Status
RS = PremiumReservation.Status


def _captain_team(event, user):
    from ..models import Captain

    cap = Captain.objects.filter(user=user, team__event=event).select_related("team").first()
    if not cap:
        raise AuctionError("You are not a captain in this auction.", code="forbidden", status=403)
    return cap.team


# ----------------------------------------------------------------------------- nominations
def nominate(event_id, user, member_id):
    with transaction.atomic():
        event, cfg = lock_event(event_id)
        if not cfg.premium_enabled:
            raise AuctionError("Premium members are disabled for this auction.", code="premium_disabled")
        if event.status == event.Status.COMPLETED:
            raise AuctionError("The auction is complete.", code="closed")
        team = lock_team(_captain_team(event, user).id, event)
        member = lock_member(member_id, event)
        u = budget.usage(team)
        if u.premium_count >= cfg.premium_per_team:
            raise AuctionError("Your team already has its premium member.", code="premium_limit")
        if u.slots_left <= 0:
            raise AuctionError("Your team has no free slots.", code="full")
        if not budget.premium_affordable(team, cfg, u):
            raise AuctionError(f"You need {cfg.premium_price} points plus enough to fill your other slots.",
                               code="insufficient_points")
        if member.status not in (*Member.POOL_STATUSES, Member.Status.LIVE):
            raise AuctionError("That member is not available for premium nomination.", code="not_eligible")
        if member.status == Member.Status.LIVE:
            lot = AuctionLot.objects.filter(pk=event.current_lot_id, member=member).first()
            if lot and lot.current_bid >= cfg.premium_threshold:
                raise AuctionError("Bidding on this member has already passed the premium threshold.",
                                   code="not_eligible")
        others = PremiumNomination.objects.filter(member=member, status=NS.ACTIVE).exclude(team=team)
        if cfg.premium_policy == AuctionSettings.PremiumPolicy.FIRST_NOMINATION and others.exists():
            raise AuctionError("Another captain has already nominated this member.", code="nominated_elsewhere")

        current = PremiumNomination.objects.select_for_update().filter(team=team, status=NS.ACTIVE).first()
        if current and current.member_id == member.id:
            return current
        if current:
            _close_nomination(current, NS.WITHDRAWN, "Replaced by a new nomination")
        try:
            with transaction.atomic():
                nom = PremiumNomination.objects.create(event=event, team=team, member=member, status=NS.ACTIVE,
                                                       team_active_key=team.id, created_by=user)
        except IntegrityError:
            raise AuctionError("You already have an active premium nomination.", code="duplicate")
        audit(event, user, "premium.nominate", {"team": team.id, "member": member.id})
        broadcast.emit(event, "premium_nominated", {"team_id": team.id})
        return nom


def withdraw(event_id, user):
    with transaction.atomic():
        event, cfg = lock_event(event_id)
        team = lock_team(_captain_team(event, user).id, event)
        nom = PremiumNomination.objects.select_for_update().filter(team=team, status=NS.ACTIVE).first()
        if not nom:
            raise AuctionError("You have no active premium nomination.", code="no_nomination")
        _close_nomination(nom, NS.WITHDRAWN, "Withdrawn by captain")
        audit(event, user, "premium.withdraw", {"team": team.id, "member": nom.member_id})
        broadcast.emit(event, "premium_withdrawn", {"team_id": team.id})
        return nom


def _close_nomination(nom, status, note=""):
    nom.status = status
    nom.team_active_key = None
    nom.resolved_at = timezone.now()
    nom.note = note[:200]
    nom.save(update_fields=["status", "team_active_key", "resolved_at", "note", "updated_at"])


def close_nominations_for_member(member, status=NS.LOST, note="Member allocated elsewhere"):
    for nom in PremiumNomination.objects.select_for_update().filter(member=member, status=NS.ACTIVE):
        _close_nomination(nom, status, note)


# ----------------------------------------------------------------------------- hold trigger
def qualifies(cfg, team, lot, amount):
    """Does this bid trigger a premium hold? (No side effects.)"""
    if not cfg.premium_enabled or amount < cfg.premium_threshold or lot.current_bid >= cfg.premium_threshold:
        return None
    nom = PremiumNomination.objects.filter(team=team, member_id=lot.member_id, status=NS.ACTIVE).first()
    if not nom:
        return None
    if budget.usage(team).premium_count >= cfg.premium_per_team:
        return None
    return nom


def trigger_hold(event, cfg, lot, team, nom, user=None):
    """Place the hold. Caller holds event/lot/team locks and has recorded the triggering bid."""
    member = lock_member(lot.member_id, event)
    u = budget.usage(team)
    if u.slots_left <= 0:
        raise AuctionError("Your team has no free slot for a premium member.", code="full")
    if not budget.premium_affordable(team, cfg, u):
        raise AuctionError("Not enough points to reserve this premium member while keeping enough to fill your "
                           "other slots.", code="insufficient_points")
    try:
        with transaction.atomic():
            res = PremiumReservation.objects.create(event=event, team=team, member=member, nomination=nom, lot=lot,
                                                    amount=cfg.premium_price, status=RS.HELD,
                                                    member_active_key=member.id)
    except IntegrityError:
        raise AuctionError("This member already has a premium reservation.", code="duplicate")
    ledger.reserve_premium(team, cfg.premium_price, member=member, lot=lot, user=user,
                           note=f"Premium hold on {member.full_name}")
    _close_nomination(nom, NS.QUALIFIED, "Premium hold placed")
    # Competing nominations for the same member lose (first qualifying bid wins).
    close_nominations_for_member(member, NS.LOST, f"{team.name} reached the premium threshold first")

    now = timezone.now()
    lot.status = AuctionLot.Status.PREMIUM_HOLD
    lot.active_key = None
    lot.closes_at = None
    lot.call_state = ""
    lot.closed_at = now
    lot.result_team = team
    lot.result_price = cfg.premium_price
    lot.save()
    member.status = Member.Status.PREMIUM_HOLD
    member.team = team
    member.save(update_fields=["status", "team", "updated_at"])
    refresh_team_status(team)
    activity(event, "premium", f"👑 {team.name} reserved premium member {member.full_name} for "
                               f"{cfg.premium_price} points", team=team, member=member, amount=cfg.premium_price)
    return res


# ----------------------------------------------------------------------------- admin decisions
def confirm(event_id, user, reservation_id):
    with transaction.atomic():
        event, cfg = lock_event(event_id)
        res = PremiumReservation.objects.select_for_update().filter(pk=reservation_id, event=event).first()
        if not res:
            raise AuctionError("Reservation not found.", code="not_found", status=404)
        if res.status != RS.HELD:
            raise AuctionError(f"Reservation is already {res.get_status_display().lower()}.", code="state")
        team = lock_team(res.team_id, event)
        member = lock_member(res.member_id, event)
        if TeamMember.objects.filter(member=member).exists():
            raise AuctionError("Member is already allocated.", code="duplicate_allocation")
        ledger.confirm_premium(team, res.amount, member=member, lot=res.lot, user=user,
                               note=f"Premium confirmed: {member.full_name}")
        TeamMember.objects.create(event=event, team=team, member=member, lot=res.lot, price=res.amount,
                                  via=TeamMember.Via.PREMIUM, is_premium=True, allocated_by=user)
        res.status = RS.CONFIRMED
        res.resolved_at = timezone.now()
        res.resolved_by = user
        res.save(update_fields=["status", "resolved_at", "resolved_by", "updated_at"])
        if res.nomination_id:
            PremiumNomination.objects.filter(pk=res.nomination_id).update(status=NS.FULFILLED,
                                                                          resolved_at=timezone.now())
        member.status = Member.Status.SOLD
        member.team = team
        member.final_price = res.amount
        member.is_premium = True
        member.save(update_fields=["status", "team", "final_price", "is_premium", "updated_at"])
        if res.lot_id:
            AuctionLot.objects.filter(pk=res.lot_id).update(status=AuctionLot.Status.SOLD)
        refresh_team_status(team)
        activity(event, "sold", f"👑 Premium confirmed: {member.full_name} joins {team.name} for {res.amount} points",
                 team=team, member=member, amount=res.amount)
        audit(event, user, "premium.confirm", {"reservation": res.id, "team": team.id, "member": member.id,
                                               "amount": res.amount})
        broadcast.emit(event, "premium_confirmed", {"team_id": team.id, "member_id": member.id})
        maybe_complete(event, user)
        return res


def cancel(event_id, user, reservation_id, reason=""):
    with transaction.atomic():
        event, cfg = lock_event(event_id)
        res = PremiumReservation.objects.select_for_update().filter(pk=reservation_id, event=event).first()
        if not res:
            raise AuctionError("Reservation not found.", code="not_found", status=404)
        if res.status != RS.HELD:
            raise AuctionError("Only a held reservation can be cancelled. Use undo for confirmed premiums.",
                               code="state")
        team = lock_team(res.team_id, event)
        member = lock_member(res.member_id, event)
        ledger.release_premium(team, res.amount, member=member, lot=res.lot, user=user,
                               note=f"Premium hold released: {member.full_name}")
        res.status = RS.CANCELLED
        res.member_active_key = None
        res.resolved_at = timezone.now()
        res.resolved_by = user
        res.save(update_fields=["status", "member_active_key", "resolved_at", "resolved_by", "updated_at"])
        if res.nomination_id:
            PremiumNomination.objects.filter(pk=res.nomination_id).update(status=NS.CANCELLED,
                                                                          resolved_at=timezone.now())
        member.status = Member.Status.AVAILABLE
        member.team = None
        member.save(update_fields=["status", "team", "updated_at"])
        if res.lot_id:
            AuctionLot.objects.filter(pk=res.lot_id).update(status=AuctionLot.Status.CANCELLED)
        refresh_team_status(team)
        activity(event, "premium", f"Premium hold cancelled: {member.full_name} returns to the pool "
                                   f"({res.amount} points released to {team.name})", team=team, member=member)
        audit(event, user, "premium.cancel", {"reservation": res.id, "team": team.id, "member": member.id,
                                              "reason": reason[:200]})
        broadcast.emit(event, "premium_cancelled", {"team_id": team.id, "member_id": member.id})
        return res
