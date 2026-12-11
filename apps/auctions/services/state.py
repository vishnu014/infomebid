"""Snapshots sent to the live screen (public) and the admin portal (admin)."""
import time

from django.templatetags.static import static

from ..models import ActionLog, AuctionEvent, Member, Team
from .engine import max_price

S = Member.Status


def now_ms():
    return int(time.time() * 1000)


def _ms(dt):
    return int(dt.timestamp() * 1000) if dt else None


def member_dict(m, full=False):
    d = {"id": m.id, "code": m.member_code, "name": m.full_name, "initials": m.initials,
         "photo": m.photo.url if m.photo else "", "number": m.member_number, "category": m.category,
         "skill": m.skill, "status": m.status, "team_id": m.team_id, "price": m.price,
         "premium_price": m.premium_price, "is_premium": m.is_premium, "shuffled": m.shuffled, "at": _ms(m.assigned_at or m.premium_at)}
    if full:
        d.update({"description": m.description, "photo_filename": m.photo_filename, "base_price": m.base_price,
                  "times_shown": m.times_shown})
    return d


def team_dict(t, event, roster):
    left = max(0, t.capacity - len(roster))
    return {"id": t.id, "name": t.name, "short": t.short_name or t.name[:3].upper(), "color": t.color,
            "logo": t.logo.url if t.logo else static("img/team-default.svg"),
            "captain": t.captain_name, "captain_photo": t.captain_photo.url if t.captain_photo else "",
            "captain_initials": ("".join(p[0] for p in t.captain_name.split()[:2]) or "C").upper(),
            "initial": t.initial_budget, "spent": t.spent_points, "available": t.available_points,
            "capacity": t.capacity, "size": len(roster) + 1, "slots_left": left,
            "max_price": max_price(t, event, left), "roster": roster,
            "premium_count": sum(1 for r in roster if r["is_premium"])}


def stage_of(event, counts, on_screen=None):
    if event.published:
        return "final"
    if on_screen is not None and on_screen.status == S.PREMIUM:
        return "premium"
    if counts["pool"] == 0 and counts["premium"] > 0:
        return "premium"
    if counts["pool"] == 0 and counts["premium"] == 0 and counts["total"]:
        return "done"
    return "main" if counts["sold"] or counts["premium"] or event.on_screen_id else "ready"


def public_state(event_id):
    event = AuctionEvent.objects.get(pk=event_id)
    members = list(Member.objects.filter(event=event).order_by("member_number", "member_code"))
    teams = list(Team.objects.filter(event=event))
    rosters = {t.id: [] for t in teams}
    sold = sorted((m for m in members if m.status == S.SOLD), key=lambda m: m.assigned_at or m.created_at)
    for m in sold:
        rosters.setdefault(m.team_id, []).append(member_dict(m))
    premium = sorted((m for m in members if m.status == S.PREMIUM), key=lambda m: m.premium_at or m.created_at)
    counts = {"total": len(members), "sold": len(sold), "premium": len(premium),
              "pool": sum(1 for m in members if m.status == S.POOL)}
    on_screen = next((m for m in members if m.id == event.on_screen_id), None)
    counts["pct"] = round(100 * counts["sold"] / counts["total"], 1) if counts["total"] else 0
    return {
        "version": event.state_version, "server_time": now_ms(),
        "event": {"id": event.id, "name": event.name, "slug": event.slug, "published": event.published,
                  "premium_threshold": event.premium_threshold, "min_price": event.min_price,
                  "initial_budget": event.initial_budget, "stage": stage_of(event, counts, on_screen)},
        "on_screen": member_dict(on_screen, full=True) if on_screen else None,
        "teams": [team_dict(t, event, rosters.get(t.id, [])) for t in teams],
        "premium": [member_dict(m) for m in premium],
        "recent": [member_dict(m) for m in reversed(sold[-10:])],
        "counts": counts,
    }


def admin_state(event_id):
    data = public_state(event_id)
    members = Member.objects.filter(event_id=event_id).order_by("member_number", "member_code")
    data["members"] = [member_dict(m, full=True) for m in members]
    data["log"] = [{"id": a.id, "action": a.action, "message": a.message, "undone": a.undone,
                    "at": _ms(a.created_at), "user": a.user.username if a.user else ""}
                   for a in ActionLog.objects.filter(event_id=event_id).select_related("user")[:60]]
    data["can_undo"] = ActionLog.objects.filter(event_id=event_id, action__in=["assign", "premium", "shuffle"],
                                                undone=False).exists()
    return data
