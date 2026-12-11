"""Excel export of the final teams (one sheet per team + a summary)."""
import io

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from ..models import Member, PointTransaction, Team

THIN = Side(style="thin", color="CBD5E1")
F = "Arial"


def _table(ws, headers, rows, color="0F172A", widths=None, start=1):
    for j, h in enumerate(headers, start=1):
        c = ws.cell(start, j, h)
        c.font = Font(name=F, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=color.lstrip("#"))
        c.alignment = Alignment(horizontal="center")
    for i, r in enumerate(rows, start=start + 1):
        for j, v in enumerate(r, start=1):
            c = ws.cell(i, j, v)
            c.font = Font(name=F)
            c.border = Border(top=THIN, bottom=THIN, left=THIN, right=THIN)
    for j, w in enumerate(widths or [], start=1):
        ws.column_dimensions[chr(64 + j)].width = w


def build_workbook(event):
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = event.name
    ws["A1"].font = Font(name=F, bold=True, size=16)
    ws["A2"] = f"Generated {timezone.localtime():%d %b %Y %H:%M}"
    ws["A2"].font = Font(name=F, color="64748B")
    teams = list(Team.objects.filter(event=event))
    rows = []
    for t in teams:
        sold = Member.objects.filter(team=t, status="sold")
        rows.append([t.name, t.captain_name, sold.count() + 1, t.initial_budget, t.spent_points, t.available_points,
                     sold.filter(is_premium=True).count()])
    _table(ws, ["Team", "Captain", "Team size", "Budget", "Spent", "Remaining", "Premium members"], rows,
           widths=[22, 22, 11, 10, 10, 12, 17], start=4)
    left = Member.objects.filter(event=event).exclude(status="sold").order_by("member_number")
    if left:
        r0 = 6 + len(rows)
        ws.cell(r0, 1, "Not yet assigned").font = Font(name=F, bold=True)
        _table(ws, ["Member ID", "Name", "Status"], [[m.member_code, m.full_name, m.get_status_display()]
                                                     for m in left], start=r0 + 1)
    for t in teams:
        sh = wb.create_sheet(t.name[:31])
        data = [["Captain", t.captain_name, "", ""]]
        for m in Member.objects.filter(team=t, status="sold").order_by("assigned_at"):
            data.append([m.member_code, m.full_name, m.price,
                         ", ".join(x for x in ("Premium" if m.is_premium else "", "Shuffled" if m.shuffled else "") if x)])
        _table(sh, ["Member ID", "Name", "Points", "Note"], data, color=t.color, widths=[14, 28, 10, 12])
        n = len(data) + 3
        sh.cell(n, 1, "Spent").font = Font(name=F, bold=True)
        sh.cell(n, 3, f"=SUM(C3:C{len(data) + 1})")
        sh.cell(n + 1, 1, "Remaining").font = Font(name=F, bold=True)
        sh.cell(n + 1, 3, f"={t.initial_budget}-C{n}")
    led = wb.create_sheet("Points ledger")
    _table(led, ["Time", "Team", "Type", "Points", "Spent after", "Remaining after", "Note"],
           [[timezone.localtime(x.created_at).strftime("%Y-%m-%d %H:%M:%S"), x.team.name, x.get_kind_display(),
             x.amount, x.spent_after, x.available_after, x.note]
            for x in PointTransaction.objects.filter(event=event).select_related("team")],
           widths=[20, 18, 18, 9, 12, 15, 30])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
