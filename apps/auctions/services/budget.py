"""
Budget protection maths. Pure read helpers – callers hold the locks.

Maximum bid for a team on the current lot::

    slots_left      = capacity - allocated - held_premium_reservations
    keep_for_rest   = min_price * (slots_left - 1)          # fill every other slot at minimum price
    premium_extra   = premium_price - min_price             # only while a premium nomination is pending
    max_bid         = available - keep_for_rest - premium_extra

Reserved premium points are already outside ``available`` so they can never be bid.
"""
from dataclasses import asdict, dataclass

from ..models import AuctionLot, PremiumNomination, PremiumReservation, Team, TeamMember


@dataclass
class Usage:
    allocated: int
    held: int
    premium_count: int  # held + confirmed premium reservations
    slots_left: int

    def as_dict(self):
        return asdict(self)


def usage(team: Team) -> Usage:
    allocated = TeamMember.objects.filter(team=team).count()
    held = PremiumReservation.objects.filter(team=team, status=PremiumReservation.Status.HELD).count()
    premium_count = PremiumReservation.objects.filter(
        team=team, status__in=[PremiumReservation.Status.HELD, PremiumReservation.Status.CONFIRMED]).count()
    return Usage(allocated, held, premium_count, max(0, team.member_capacity - allocated - held))


def pending_nomination(team: Team):
    return PremiumNomination.objects.filter(team=team, status=PremiumNomination.Status.ACTIVE) \
        .select_related("member").first()


def premium_extra(team: Team, cfg, u: Usage, exclude_member_id=None) -> int:
    """Extra points to keep aside so a pending premium nomination stays affordable."""
    if not (cfg.premium_enabled and cfg.protect_premium_budget):
        return 0
    if u.premium_count >= cfg.premium_per_team:
        return 0
    nom = pending_nomination(team)
    if not nom or nom.member_id == exclude_member_id:
        return 0
    return max(0, cfg.premium_price - cfg.starting_bid)


def min_next_bid(lot: AuctionLot, cfg) -> int:
    if lot.current_bid and lot.leading_team_id:
        return lot.current_bid + cfg.bid_increment
    return max(lot.opening_bid, cfg.starting_bid)


def max_bid(team: Team, cfg, lot: AuctionLot = None, u: Usage = None) -> int:
    u = u or usage(team)
    if u.slots_left <= 0:
        return 0
    keep = cfg.starting_bid * (u.slots_left - 1)
    # The nomination's own slot is one of the "rest" slots only when it is not this lot.
    extra = premium_extra(team, cfg, u, exclude_member_id=lot.member_id if lot else None) if u.slots_left > 1 else 0
    return max(0, team.available_points - keep - extra)


def premium_affordable(team: Team, cfg, u: Usage = None) -> bool:
    u = u or usage(team)
    if u.slots_left <= 0:
        return False
    return team.available_points - cfg.premium_price >= cfg.starting_bid * (u.slots_left - 1)


def bid_status(team: Team, cfg, lot: AuctionLot = None, event=None):
    """What a captain may do right now. Used for UI state; the bidding service re-validates."""
    u = usage(team)
    info = {"usage": u.as_dict(), "max_bid": 0, "min_next": None, "can_bid": False, "reason": "",
            "leading": False}
    if lot is None:
        info["reason"] = "no_lot"
        info["max_bid"] = max_bid(team, cfg, None, u)
        return info
    info["min_next"] = min_next_bid(lot, cfg)
    info["max_bid"] = max_bid(team, cfg, lot, u)
    info["leading"] = lot.leading_team_id == team.id and lot.status in AuctionLot.ACTIVE_STATUSES
    if event is not None and event.status != event.Status.LIVE:
        info["reason"] = "paused" if event.status == event.Status.PAUSED else "not_live"
    elif lot.status != AuctionLot.Status.OPEN:
        info["reason"] = {"ready": "not_open", "paused": "paused"}.get(lot.status, "closed")
    elif u.slots_left <= 0:
        info["reason"] = "full"
    elif info["leading"]:
        info["reason"] = "leading"
    elif info["max_bid"] < info["min_next"]:
        info["reason"] = "insufficient"
    else:
        info["can_bid"] = True
    return info
