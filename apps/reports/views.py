from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.text import slugify

from apps.accounts.permissions import admin_required
from apps.auctions.models import AuctionBid, AuctionEvent, Member, PremiumReservation, Team, TeamMember
from apps.auctions.services.audit import audit

from .services.exports import REPORTS, build_workbook, summary_data

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@admin_required
def index(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    data = summary_data(event)
    return render(request, "reports/index.html", {"event": event, "reports": REPORTS, "d": data,
                                                  "teams": Team.objects.filter(event=event)})


@admin_required
def export(request, event_id, kind):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    team = None
    if kind == "team":
        team = get_object_or_404(Team, pk=request.GET.get("team"), event=event)
    elif kind not in REPORTS:
        raise Http404()
    content = build_workbook(event, kind, team)
    audit(event, request.user, "report.export", {"kind": kind, "team": team.id if team else None})
    name = f"{slugify(event.name)}_{slugify(team.name) if team else kind}.xlsx"
    resp = HttpResponse(content, content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


@admin_required
def printable(request, event_id, kind):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    if kind not in REPORTS and kind != "team":
        raise Http404()
    ctx = {"event": event, "kind": kind, "title": REPORTS.get(kind, ("Team roster",))[0], "d": summary_data(event)}
    teams = Team.objects.filter(event=event).select_related("captain")
    if kind == "team":
        teams = teams.filter(pk=request.GET.get("team"))
    ctx["rosters"] = [{"team": t, "allocations": TeamMember.objects.filter(team=t).select_related("member")
                       .order_by("-is_premium", "-price")} for t in teams]
    ctx["members"] = Member.objects.filter(event=event).select_related("team").order_by("member_number")
    ctx["bids"] = AuctionBid.objects.filter(lot__event=event).select_related("team", "lot__member") \
        .order_by("created_at")
    ctx["reservations"] = PremiumReservation.objects.filter(event=event).select_related("team", "member")
    ctx["unsold"] = Member.objects.filter(event=event, status__in=Member.POOL_STATUSES).order_by("member_number")
    return render(request, "reports/print.html", ctx)
