"""Excel report builders (OpenPyXL) and shared report data."""
import io

from django.db.models import Avg, Count, Max, Min, Sum
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from apps.auctions.models import (AuctionBid, BudgetTransaction, Member, PremiumNomination, PremiumReservation, Team,
                                  TeamMember)

HEAD = PatternFill("solid", fgColor="0F172A")
THIN = Side(style="thin", color="CBD5E1")


def _local(dt):
    return timezone.localtime(dt).strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def _sheet(wb, title, headers, rows, widths=None, color=None):
    ws = wb.create_sheet(title[:31])
    ws.append(headers)
    fill = PatternFill("solid", fgColor=(color or "0F172A").lstrip("#"))
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = fill
        c.alignment = Alignment(horizontal="center", vertical="center")
    for r in rows:
        ws.append(list(r))
    for i, h in enumerate(headers, start=1):
        width = (widths or {}).get(h) or max(12, min(45, max([len(str(h))] + [len(str(r[i - 1])) for r in rows
                                                                           if i - 1 < len(r)]) + 2))
        ws.column_dimensions[get_column_letter(i)].width = width
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
        for c in row:
            c.border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    return ws


def summary_data(event):
    allocs = TeamMember.objects.filter(event=event)
    stats = allocs.aggregate(total=Sum("price"), avg=Avg("price"), max=Max("price"), min=Min("price"), n=Count("id"))
    teams = []
    for t in Team.objects.filter(event=event).select_related("captain"):
        a = TeamMember.objects.filter(team=t)
        prem = a.filter(is_premium=True).select_related("member").first()
        teams.append({"team": t, "members": a.count(), "size": a.count() + 1, "spent": t.spent_points,
                      "remaining": t.available_points, "reserved": t.reserved_points,
                      "utilisation": round(100 * t.spent_points / t.initial_budget, 1) if t.initial_budget else 0,
                      "avg": round(a.aggregate(v=Avg("price"))["v"] or 0, 2),
                      "premium": prem.member.full_name if prem else ""})
    top = allocs.select_related("member", "team").order_by("-price", "created_at").first()
    low = allocs.select_related("member", "team").order_by("price", "created_at").first()
    return {"stats": stats, "teams": teams, "top": top, "low": low,
            "unsold": Member.objects.filter(event=event, status__in=Member.POOL_STATUSES).count(),
            "total_members": Member.objects.filter(event=event).count()}


# ------------------------------------------------------------------ sheet builders
def sh_summary(wb, event):
    d = summary_data(event)
    ws = wb.create_sheet("Summary")
    ws["A1"] = event.name
    ws["A1"].font = Font(bold=True, size=16)
    ws["A2"] = f"Status: {event.get_status_display()}  ·  Generated {timezone.localtime():%d %b %Y %H:%M}"
    s = d["stats"]
    rows = [("Members allocated", f"{s['n']} / {d['total_members']}"), ("Unallocated members", d["unsold"]),
            ("Total points spent", s["total"] or 0), ("Average member price", round(s["avg"] or 0, 2)),
            ("Most expensive member", f"{d['top'].member.full_name} – {d['top'].price} ({d['top'].team.name})"
             if d["top"] else "—"),
            ("Lowest-priced member", f"{d['low'].member.full_name} – {d['low'].price} ({d['low'].team.name})"
             if d["low"] else "—")]
    for i, (k, v) in enumerate(rows, start=4):
        ws.cell(i, 1, k).font = Font(bold=True)
        ws.cell(i, 2, v)
    start = 12
    headers = ["Team", "Captain", "Team size", "Spent", "Reserved", "Remaining", "Utilisation %", "Avg price",
               "Premium member"]
    for j, h in enumerate(headers, start=1):
        c = ws.cell(start, j, h)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEAD
    for i, t in enumerate(d["teams"], start=start + 1):
        team = t["team"]
        vals = [team.name, getattr(getattr(team, "captain", None), "name", ""), t["size"], t["spent"], t["reserved"],
                t["remaining"], t["utilisation"], t["avg"], t["premium"]]
        for j, v in enumerate(vals, start=1):
            ws.cell(i, j, v)
        ws.cell(i, 1).font = Font(bold=True, color=team.color.lstrip("#"))
    for col, w in zip("ABCDEFGHI", (26, 22, 11, 10, 10, 11, 13, 10, 26)):
        ws.column_dimensions[col].width = w
    if d["teams"]:
        chart = BarChart()
        chart.type = "col"
        chart.title = "Budget utilisation"
        chart.y_axis.title = "Points"
        data = Reference(ws, min_col=4, max_col=6, min_row=start, max_row=start + len(d["teams"]))
        cats = Reference(ws, min_col=1, min_row=start + 1, max_row=start + len(d["teams"]))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.height, chart.width = 8, 18
        ws.add_chart(chart, f"A{start + len(d['teams']) + 3}")


def sh_final(wb, event):
    rows = []
    for a in TeamMember.objects.filter(event=event).select_related("team", "member").order_by("team__sort_order",
                                                                                              "-is_premium", "-price"):
        rows.append([a.team.name, a.member.member_code, a.member.full_name, a.member.category, a.member.skill, a.price,
                     "Yes" if a.is_premium else "", a.get_via_display(), _local(a.created_at)])
    for t in Team.objects.filter(event=event).select_related("captain"):
        cap = getattr(t, "captain", None)
        rows.append([t.name, "CAPTAIN", cap.name if cap else "", "", "Captain", 0, "", "Captain", ""])
    rows.sort(key=lambda r: (r[0], r[1] != "CAPTAIN"))
    _sheet(wb, "Final allocation", ["Team", "Member ID", "Name", "Category", "Skill", "Price", "Premium", "Via",
                                    "Allocated at"], rows)


def sh_team(wb, team):
    cap = getattr(team, "captain", None)
    rows = [["—", cap.name if cap else "", "Captain", "", "", ""]]
    for a in TeamMember.objects.filter(team=team).select_related("member").order_by("-is_premium", "-price"):
        rows.append([a.member.member_code, a.member.full_name, a.member.category, a.member.skill, a.price,
                     "Premium" if a.is_premium else ""])
    ws = _sheet(wb, team.name, ["Member ID", "Name", "Category", "Skill", "Price", "Premium"], rows, color=team.color)
    ws.append([])
    ws.append(["Spent", team.spent_points, "Remaining", team.available_points, "Reserved", team.reserved_points])


def sh_members(wb, event):
    rows = [[m.member_code, m.full_name, m.category, m.skill, m.base_price, m.get_status_display(),
             m.team.name if m.team else "", m.final_price if m.final_price is not None else "",
             "Yes" if m.is_premium else "", m.times_auctioned]
            for m in Member.objects.filter(event=event).select_related("team").order_by("member_number")]
    _sheet(wb, "Member prices", ["Member ID", "Name", "Category", "Skill", "Base price", "Status", "Team",
                                 "Final price", "Premium", "Times auctioned"], rows)


def sh_bids(wb, event):
    rows = [[_local(b.created_at), b.lot.member.member_code, b.lot.member.full_name, b.team.name, b.amount,
             "Premium trigger" if b.is_premium_trigger else "", b.placed_by.username if b.placed_by else "", b.lot_id]
            for b in AuctionBid.objects.filter(lot__event=event).select_related("team", "lot__member", "placed_by")
            .order_by("created_at")]
    _sheet(wb, "Bidding history", ["Time", "Member ID", "Member", "Team", "Amount", "Note", "Placed by", "Lot"], rows)


def sh_premium(wb, event):
    rows = [[r.team.name, r.member.member_code, r.member.full_name, r.amount, r.get_status_display(),
             _local(r.created_at), _local(r.resolved_at), r.resolved_by.username if r.resolved_by else ""]
            for r in PremiumReservation.objects.filter(event=event).select_related("team", "member", "resolved_by")]
    _sheet(wb, "Premium members", ["Team", "Member ID", "Member", "Points", "Status", "Reserved at", "Resolved at",
                                   "Resolved by"], rows)
    noms = [[n.team.name, n.member.full_name, n.get_status_display(), _local(n.created_at), n.note]
            for n in PremiumNomination.objects.filter(event=event).select_related("team", "member")]
    _sheet(wb, "Premium nominations", ["Team", "Member", "Status", "Nominated at", "Note"], noms)


def sh_unsold(wb, event):
    rows = [[m.member_code, m.full_name, m.category, m.skill, m.get_status_display(), m.times_auctioned]
            for m in Member.objects.filter(event=event, status__in=Member.POOL_STATUSES).order_by("member_number")]
    _sheet(wb, "Unsold members", ["Member ID", "Name", "Category", "Skill", "Status", "Times auctioned"], rows)


def sh_budget(wb, event):
    d = summary_data(event)
    rows = [[t["team"].name, t["team"].initial_budget, t["spent"], t["reserved"], t["remaining"], t["utilisation"],
             t["members"], t["team"].member_capacity] for t in d["teams"]]
    _sheet(wb, "Budget utilisation", ["Team", "Initial", "Spent", "Reserved", "Available", "Utilisation %",
                                      "Members bought", "Capacity"], rows)
    led = [[_local(x.created_at), x.team.name, x.get_kind_display(), x.delta_available, x.delta_reserved, x.delta_spent,
            x.available_after, x.reserved_after, x.spent_after, x.member.full_name if x.member else "", x.note]
           for x in BudgetTransaction.objects.filter(event=event).select_related("team", "member")]
    _sheet(wb, "Budget ledger", ["Time", "Team", "Type", "Δ Available", "Δ Reserved", "Δ Spent", "Available",
                                 "Reserved", "Spent", "Member", "Note"], led)


REPORTS = {
    "full": ("Complete auction report", ["summary", "final", "teams", "members", "bids", "premium", "unsold",
                                         "budget"]),
    "summary": ("Auction summary", ["summary"]),
    "final": ("Final team allocation", ["final", "teams"]),
    "members": ("Member auction prices", ["members"]),
    "bids": ("Complete bidding history", ["bids"]),
    "premium": ("Premium member details", ["premium"]),
    "unsold": ("Unsold members", ["unsold"]),
    "budget": ("Team budget utilisation", ["budget"]),
}


def build_workbook(event, kind, team=None):
    wb = Workbook()
    wb.remove(wb.active)
    if kind == "team" and team is not None:
        sh_team(wb, team)
    else:
        for part in REPORTS[kind][1]:
            if part == "teams":
                for t in Team.objects.filter(event=event).select_related("captain"):
                    sh_team(wb, t)
            else:
                {"summary": sh_summary, "final": sh_final, "members": sh_members, "bids": sh_bids,
                 "premium": sh_premium, "unsold": sh_unsold, "budget": sh_budget}[part](wb, event)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
