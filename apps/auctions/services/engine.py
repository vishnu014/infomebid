"""
Auction engine – every operation locks the event row first, so actions from two
browser tabs can never interleave, and broadcasts only after the commit.
"""
import random

from django.db import transaction
from django.utils import timezone

from ..models import ActionLog, AuctionEvent, Member, PointTransaction, Team
from . import broadcast, ledger
from .audit import log
from .errors import AuctionError

_rng = random.SystemRandom()
S = Member.Status


# ----------------------------------------------------------------------------- helpers
def lock_event(event_id):
    try:
        return AuctionEvent.objects.select_for_update().get(pk=event_id)
    except AuctionEvent.DoesNotExist:
        raise AuctionError("Auction not found.", code="not_found", status=404)


def lock_member(event, member_id):
    try:
        return Member.objects.select_for_update().get(pk=member_id, event=event)
    except (Member.DoesNotExist, ValueError, TypeError):
        raise AuctionError("Member not found.", code="not_found", status=404)


def lock_team(event, team_id):
    try:
        return Team.objects.select_for_update().get(pk=team_id, event=event)
    except (Team.DoesNotExist, ValueError, TypeError):
        raise AuctionError("Choose a team.", code="no_team")


def slots_left(team):
    return max(0, team.capacity - Member.objects.filter(team=team, status=S.SOLD).count())


def max_price(team, event, left=None):
    """Highest price this team can pay now while still being able to fill its other slots."""
    left = slots_left(team) if left is None else left
    if left <= 0:
        return 0
    keep = event.min_price * (left - 1) if event.reserve_for_slots else 0
    return max(0, team.available_points - keep)


def distribute_capacity(total, team_count, smaller_index=None):
    """47 members over 3 teams → [16, 16, 15]; optionally choose which team is smaller."""
    if team_count <= 0:
        return []
    base, extra = divmod(total, team_count)
    caps = [base + 1 if i < extra else base for i in range(team_count)]
    if smaller_index is not None and extra and 0 <= smaller_index < team_count:
        caps.sort(reverse=True)
        caps.insert(smaller_index, caps.pop())
    return caps


def _parse_price(price, event):
    try:
        price = int(price)
    except (TypeError, ValueError):
        raise AuctionError("Enter the agreed price as a whole number.", code="invalid_price")
    if price < event.min_price:
        raise AuctionError(f"Price must be at least {event.min_price}.", code="invalid_price")
    if price > 100000:
        raise AuctionError("Price is too large.", code="invalid_price")
    return price


def member_payload(m):
    return {"id": m.id, "name": m.full_name, "code": m.member_code, "photo": m.photo.url if m.photo else "",
            "initials": m.initials}


# ----------------------------------------------------------------------------- screen
def show_member(event_id, user, member_id=None, randomize=False, premium_round=False):
    with transaction.atomic():
        event = lock_event(event_id)
        if member_id:
            member = lock_member(event, member_id)
            if member.status == S.SOLD:
                raise AuctionError(f"{member.full_name} is already in {member.team.name}.", code="sold")
        else:
            status = S.PREMIUM if premium_round else S.POOL
            ids = list(Member.objects.filter(event=event, status=status).values_list("id", flat=True))
            if not ids:
                raise AuctionError("No premium members are waiting." if premium_round
                                   else "No members are waiting – use the Premium list or publish the teams.",
                                   code="empty")
            if randomize:
                member = lock_member(event, _rng.choice(ids))
            else:
                first = Member.objects.filter(pk__in=ids).order_by("member_number", "member_code").first()
                member = lock_member(event, first.id)
        member.times_shown += 1
        member.save(update_fields=["times_shown"])
        event.on_screen = member
        event.on_screen_since = timezone.now()
        event.save(update_fields=["on_screen", "on_screen_since", "updated_at"])
        log(event, user, "show", f"On screen: {member.full_name}", member=member)
        reveal = []
        if randomize:
            pool = Member.objects.filter(event=event, status=member.status).exclude(pk=member.pk).order_by("?")[:10]
            reveal = [member_payload(m) for m in pool]
        broadcast.emit(event, "member_shown", {"member_id": member.id, "random": bool(randomize), "reveal": reveal})
        return member


def clear_screen(event_id, user):
    with transaction.atomic():
        event = lock_event(event_id)
        event.on_screen = None
        event.on_screen_since = None
        event.save(update_fields=["on_screen", "on_screen_since", "updated_at"])
        broadcast.emit(event, "screen_cleared")


# ----------------------------------------------------------------------------- assign
def assign(event_id, user, member_id, team_id, price):
    """
    Record the agreed price. Main-round member at/above the premium threshold → held in
    Premium (no deduction). Otherwise the member joins the team and points are deducted.
    Returns ("premium" | "assigned", member).
    """
    with transaction.atomic():
        event = lock_event(event_id)
        member = lock_member(event, member_id)
        price = _parse_price(price, event)
        if member.status == S.SOLD:
            raise AuctionError(f"{member.full_name} is already in {member.team.name}.", code="sold")

        if member.status == S.POOL and price >= event.premium_threshold:
            member.status = S.PREMIUM
            member.is_premium = True
            member.premium_price = price
            member.premium_at = timezone.now()
            member.save(update_fields=["status", "is_premium", "premium_price", "premium_at"])
            if event.on_screen_id == member.id:
                event.on_screen = None
                event.save(update_fields=["on_screen", "updated_at"])
            log(event, user, "premium", f"⭐ {member.full_name} is a PREMIUM member ({price} pts) – "
                                        f"will be auctioned again", member=member, amount=price)
            broadcast.emit(event, "premium", {"member": member_payload(member), "price": price})
            return "premium", member

        team = lock_team(event, team_id)
        left = slots_left(team)
        if left <= 0:
            raise AuctionError(f"{team.name} is already full ({team.capacity} members).", code="full")
        limit = max_price(team, event, left)
        if price > limit:
            hint = f" It must keep {event.min_price * (left - 1)} points to fill its other {left - 1} slot(s)." \
                if event.reserve_for_slots and left > 1 else ""
            raise AuctionError(f"{team.name} can pay at most {limit} points now.{hint}", code="insufficient_points")

        prev_status = member.status
        ledger.post(team, "spend", price, member=member, user=user, note=f"{member.full_name}")
        member.status = S.SOLD
        member.team = team
        member.price = price
        member.assigned_at = timezone.now()
        member.save(update_fields=["status", "team", "price", "assigned_at"])
        if event.on_screen_id == member.id:
            event.on_screen = None
            event.save(update_fields=["on_screen", "updated_at"])
        star = "⭐ " if member.is_premium else ""
        log(event, user, "assign", f"{star}{member.full_name} joins {team.name} for {price} pts", member=member,
            team=team, amount=price, details={"prev_status": prev_status})
        broadcast.emit(event, "assigned", {"member": member_payload(member), "team_id": team.id, "price": price,
                                           "premium": member.is_premium})
        return "assigned", member


def _reverse(event, entry, user):
    member = Member.objects.select_for_update().get(pk=entry.member_id)
    if entry.action == "assign":
        if member.status != S.SOLD:
            raise AuctionError("That assignment was already changed.", code="state")
        team = lock_team(event, member.team_id)
        price = member.price or 0
        if price:
            ledger.post(team, "refund", -price, member=member, user=user, note=f"Undo {member.full_name}")
        member.status = entry.details.get("prev_status", S.POOL)
        member.team = None
        member.price = None
        member.assigned_at = None
        member.shuffled = False
        member.save(update_fields=["status", "team", "price", "assigned_at", "shuffled"])
        msg = f"↩ Undo: {member.full_name} removed from {team.name}, {price} pts refunded"
    else:  # premium hold
        if member.status != S.PREMIUM:
            raise AuctionError("That premium member was already assigned – undo that first.", code="state")
        member.status = S.POOL
        member.is_premium = False
        member.premium_price = None
        member.premium_at = None
        member.save(update_fields=["status", "is_premium", "premium_price", "premium_at"])
        team = None
        msg = f"↩ Undo: {member.full_name} moved back from Premium to waiting"
    if entry.pk:
        entry.undone = True
        entry.save(update_fields=["undone"])
    log(event, user, "undo", msg, member=member, team=team, details={"undid": entry.pk})
    broadcast.emit(event, "undone", {"member_id": member.id})
    return msg


def undo_last(event_id, user):
    with transaction.atomic():
        event = lock_event(event_id)
        entry = ActionLog.objects.select_for_update().filter(event=event, action__in=["assign", "premium", "shuffle"],
                                                             undone=False).order_by("-created_at", "-id").first()
        if not entry:
            raise AuctionError("Nothing to undo.", code="nothing")
        if entry.action == "shuffle":
            return _reverse_shuffle(event, entry, user)
        if not entry.member_id:
            raise AuctionError("Nothing to undo.", code="nothing")
        return _reverse(event, entry, user)


def unassign(event_id, user, member_id):
    """Undo one specific assignment or premium hold (not only the last one)."""
    with transaction.atomic():
        event = lock_event(event_id)
        member = lock_member(event, member_id)
        action = "assign" if member.status == S.SOLD else "premium" if member.status == S.PREMIUM else None
        if not action:
            raise AuctionError("This member is not assigned.", code="state")
        entry = ActionLog.objects.select_for_update().filter(event=event, member=member, action=action,
                                                             undone=False).order_by("-created_at", "-id").first()
        if entry is None:  # e.g. placed by the shuffle – build a synthetic entry
            entry = ActionLog(event=event, member=member, action=action,
                              details={"prev_status": S.PREMIUM if member.is_premium else S.POOL})
        return _reverse(event, entry, user)


# ----------------------------------------------------------------------------- random teams
def shuffle_teams(event_id, user, scope="remaining", spread_premium=True):
    """
    Randomly place members into teams without an auction.

    scope="remaining": only members not yet in a team (waiting + premium).
    scope="all":       first clear every team (points refunded), then shuffle everyone.
    Members are spread so team sizes stay balanced within each team's capacity; premium
    members are dealt out first so every team gets a fair share of them.
    """
    if scope not in ("remaining", "all"):
        raise AuctionError("Unknown shuffle option.", code="invalid")
    with transaction.atomic():
        event = lock_event(event_id)
        teams = list(Team.objects.select_for_update().filter(event=event))
        if not teams:
            raise AuctionError("Create teams first.", code="no_team")
        previous = {}
        if scope == "all":
            for mem in Member.objects.select_for_update().filter(event=event, status=S.SOLD).select_related("team"):
                previous[mem.id] = {"status": S.SOLD, "team": mem.team_id, "price": mem.price, "shuffled": mem.shuffled,
                                    "is_premium": mem.is_premium, "premium_price": mem.premium_price}
                if mem.price:
                    team = next(t for t in teams if t.id == mem.team_id)
                    ledger.post(team, "refund", -mem.price, member=mem, user=user, note=f"Re-shuffle {mem.full_name}")
                mem.status = S.PREMIUM if mem.is_premium else S.POOL
                mem.team, mem.price, mem.assigned_at, mem.shuffled = None, None, None, False
                mem.save(update_fields=["status", "team", "price", "assigned_at", "shuffled"])
        members = list(Member.objects.select_for_update().filter(event=event, status__in=[S.POOL, S.PREMIUM]))
        if not members:
            raise AuctionError("Every member is already in a team.", code="nothing")
        free = {t.id: slots_left(t) for t in teams}
        if sum(free.values()) == 0:
            raise AuctionError("All teams are full – raise team sizes on the Teams tab.", code="full")
        _rng.shuffle(members)
        if spread_premium:
            members.sort(key=lambda m: m.status != S.PREMIUM)  # premium first, still random among themselves
        counts = {t.id: Member.objects.filter(team=t, status=S.SOLD).count() for t in teams}
        prem_counts = {t.id: Member.objects.filter(team=t, status=S.SOLD, is_premium=True).count() for t in teams}
        placed, left_over, now = [], [], timezone.now()
        for mem in members:
            open_teams = [t for t in teams if free[t.id] > 0]
            if not open_teams:
                left_over.append(mem)
                continue
            if mem.status == S.PREMIUM and spread_premium:
                key = lambda t: (prem_counts[t.id], counts[t.id], -free[t.id], _rng.random())  # noqa: E731
            else:
                key = lambda t: (counts[t.id], -free[t.id], _rng.random())  # noqa: E731
            team = min(open_teams, key=key)
            previous.setdefault(mem.id, {"status": mem.status, "team": None, "price": None, "shuffled": False,
                                         "is_premium": mem.is_premium, "premium_price": mem.premium_price})
            mem.status, mem.team, mem.price, mem.shuffled, mem.assigned_at = S.SOLD, team, 0, True, now
            mem.save(update_fields=["status", "team", "price", "shuffled", "assigned_at"])
            free[team.id] -= 1
            counts[team.id] += 1
            if mem.is_premium:
                prem_counts[team.id] += 1
            placed.append({"member": member_payload(mem), "team_id": team.id, "premium": mem.is_premium})
        event.on_screen = None
        event.save(update_fields=["on_screen", "updated_at"])
        msg = f"🔀 Teams shuffled – {len(placed)} member(s) placed at random"
        if left_over:
            msg += f", {len(left_over)} left (no space)"
        log(event, user, "shuffle", msg, details={"scope": scope, "previous": {str(k): v for k, v in previous.items()}})
        broadcast.emit(event, "shuffled", {"placed": placed, "left": len(left_over)})
        return len(placed), len(left_over)


def _reverse_shuffle(event, entry, user):
    teams = {t.id: t for t in Team.objects.select_for_update().filter(event=event)}
    restored = 0
    for mid, prev in entry.details.get("previous", {}).items():
        mem = Member.objects.select_for_update().filter(pk=int(mid), event=event).first()
        if not mem:
            continue
        if mem.status == S.SOLD and mem.price:
            ledger.post(teams[mem.team_id], "refund", -mem.price, member=mem, user=user, note="Undo shuffle")
        if prev["status"] == S.SOLD and prev["price"]:
            ledger.post(teams[prev["team"]], "spend", prev["price"], member=mem, user=user, note="Undo shuffle")
        mem.status, mem.team_id, mem.price = prev["status"], prev["team"], prev["price"]
        mem.shuffled, mem.is_premium, mem.premium_price = prev["shuffled"], prev["is_premium"], prev["premium_price"]
        mem.assigned_at = timezone.now() if prev["status"] == S.SOLD else None
        mem.save(update_fields=["status", "team", "price", "shuffled", "is_premium", "premium_price", "assigned_at"])
        restored += 1
    entry.undone = True
    entry.save(update_fields=["undone"])
    msg = f"↩ Undo shuffle: {restored} member(s) put back"
    log(event, user, "undo", msg, details={"undid": entry.id})
    broadcast.emit(event, "undone", {})
    return msg


# ----------------------------------------------------------------------------- publish / reset
def publish(event_id, user, on=True):
    with transaction.atomic():
        event = lock_event(event_id)
        event.published = bool(on)
        event.published_at = timezone.now() if on else None
        if on:
            event.on_screen = None
        event.save(update_fields=["published", "published_at", "on_screen", "updated_at"])
        waiting = Member.objects.filter(event=event).exclude(status=S.SOLD).count()
        log(event, user, "publish" if on else "unpublish",
            "🏆 Final teams published!" if on else "Final teams hidden", details={"unassigned": waiting})
        broadcast.emit(event, "published" if on else "unpublished")
        return waiting


def reset(event_id, user, request=None):
    with transaction.atomic():
        event = lock_event(event_id)
        summary = {"assigned": Member.objects.filter(event=event, status=S.SOLD).count(),
                   "premium": Member.objects.filter(event=event, status=S.PREMIUM).count()}
        PointTransaction.objects.filter(event=event)._purge_for_reset()
        Member.objects.filter(event=event).update(status=S.POOL, team=None, price=None, premium_price=None,
                                                  is_premium=False, premium_at=None, assigned_at=None, times_shown=0,
                                                  shuffled=False)
        Team.objects.filter(event=event).update(spent_points=0, initial_budget=event.initial_budget)
        ActionLog.objects.filter(event=event, action__in=["assign", "premium", "shuffle", "undo", "show"]).update(undone=True)
        event.on_screen = None
        event.published = False
        event.published_at = None
        event.save()
        log(event, user, "reset", "Auction reset – all assignments cleared", details=summary, request=request)
        broadcast.emit(event, "reset")
        return summary
