"""Administration portal: dashboard, events, settings, teams, members, imports, history, allocation."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.accounts.permissions import admin_required
from apps.auctions.models import (AuctionActivity, AuctionAuditLog, AuctionBid, AuctionEvent, BudgetTransaction,
                                  Captain, Member, Team, TeamMember)
from apps.auctions.services import engine
from apps.auctions.services.audit import audit
from apps.auctions.services.errors import AuctionError
from apps.auctions.services.setup import assign_captain, create_event

from .forms import (CaptainForm, EventCreateForm, EventForm, ExcelImportForm, MemberForm, PhotoUploadForm,
                    SettingsForm, TeamForm)
from .models import ImportBatch
from .services import importer
from .services.images import ImageRejected, save_uploaded


def _event(event_id):
    return get_object_or_404(AuctionEvent.objects.select_related("settings"), pk=event_id)


# ------------------------------------------------------------------ dashboard & events
@admin_required
def dashboard(request):
    events = AuctionEvent.objects.all()
    event = None
    if request.GET.get("event"):
        event = events.filter(pk=request.GET["event"]).first()
    event = event or events.exclude(status="completed").first() or events.first()
    ctx = {"events": events, "event": event}
    if event:
        members = Member.objects.filter(event=event)
        ctx["stats"] = members.aggregate(
            total=Count("id"), sold=Count("id", filter=Q(status="sold")), unsold=Count("id", filter=Q(status="unsold")),
            available=Count("id", filter=Q(status__in=["available", "upcoming"])),
            premium=Count("id", filter=Q(is_premium=True) | Q(status="premium_hold")))
        ctx["teams"] = list(Team.objects.filter(event=event).select_related("captain")
                            .annotate(n=Count("allocations")))
        ctx["spent"] = Team.objects.filter(event=event).aggregate(s=Sum("spent_points"))["s"] or 0
        total = ctx["stats"]["total"]
        ctx["progress"] = round(100 * ctx["stats"]["sold"] / total) if total else 0
        ctx["captains"] = Captain.objects.filter(team__event=event).count()
        ctx["recent"] = AuctionActivity.objects.filter(event=event)[:8]
        ctx["problems"], ctx["warnings"] = engine.readiness(event) if event.status == "draft" else ([], [])
    return render(request, "manage/dashboard.html", ctx)


@admin_required
def event_create(request):
    form = EventCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        smaller = (d["smaller_team"] - 1) if d.get("smaller_team") else None
        event = create_event(d["name"], request.user, team_count=d["team_count"],
                             expected_members=d["expected_members"], smaller_team_index=smaller,
                             initial_budget=d["initial_budget"])
        messages.success(request, f"Auction “{event.name}” created with {d['team_count']} teams. Next: assign captains.")
        return redirect("members:teams", event_id=event.id)
    return render(request, "manage/event_create.html", {"form": form})


@admin_required
def event_settings(request, event_id):
    event = _event(event_id)
    locked = event.status != AuctionEvent.Status.DRAFT
    eform = EventForm(request.POST or None, instance=event, prefix="ev")
    sform = SettingsForm(request.POST or None, instance=event.settings, prefix="st", locked=locked)
    if request.method == "POST" and eform.is_valid() and sform.is_valid():
        with transaction.atomic():
            eform.save()
            sform.save()
            if not locked:
                try:
                    engine.sync_budgets(event, request.user)
                except AuctionError as exc:
                    messages.error(request, exc.message)
            audit(event, request.user, "settings.update", {"changed": sform.changed_data + eform.changed_data})
        messages.success(request, "Settings saved.")
        return redirect("members:settings", event_id=event.id)
    return render(request, "manage/settings.html", {"event": event, "eform": eform, "sform": sform, "locked": locked})


@admin_required
@require_POST
def event_delete(request, event_id):
    event = _event(event_id)
    if event.status in (AuctionEvent.Status.LIVE, AuctionEvent.Status.PAUSED):
        messages.error(request, "A running auction cannot be deleted. Pause and reset it first.")
        return redirect("members:settings", event_id=event.id)
    if request.POST.get("confirm_name", "").strip() != event.name:
        messages.error(request, "Type the auction name exactly to delete it.")
        return redirect("members:settings", event_id=event.id)
    audit(event, request.user, "event.delete", {"name": event.name})
    event.delete()
    messages.success(request, "Auction deleted.")
    return redirect("members:dashboard")


# ------------------------------------------------------------------ teams
@admin_required
def teams(request, event_id):
    event = _event(event_id)
    team_list = list(Team.objects.filter(event=event).select_related("captain").annotate(n=Count("allocations")))
    members = Member.objects.filter(event=event).count()
    return render(request, "manage/teams.html", {"event": event, "teams": team_list, "member_count": members,
                                                 "capacity_total": sum(t.member_capacity for t in team_list),
                                                 "suggested": engine.distribute_capacity(members, len(team_list))})


@admin_required
def team_edit(request, event_id, team_id):
    event = _event(event_id)
    team = get_object_or_404(Team, pk=team_id, event=event)
    captain = Captain.objects.filter(team=team).select_related("user").first()
    locked = event.status != AuctionEvent.Status.DRAFT
    tform = TeamForm(request.POST or None, request.FILES or None, instance=team, prefix="team", locked=locked)
    initial = {"name": captain.name, "username": captain.user.username} if captain else {}
    cform = CaptainForm(request.POST or None, request.FILES or None, prefix="cap", initial=initial, existing=captain)
    if request.method == "POST" and tform.is_valid() and cform.is_valid():
        try:
            with transaction.atomic():
                team = tform.save(commit=False)
                if tform.cleaned_data.get("remove_logo") and team.logo:
                    team.logo.delete(save=False)
                if tform.cleaned_data.get("logo_upload"):
                    save_uploaded(team.logo, tform.cleaned_data["logo_upload"], f"logo_{team.pk}", max_size=400,
                                  square=True, fmt="PNG")
                team.save()
                cd = cform.cleaned_data
                cap = assign_captain(team, cd["name"], cd["username"], cd.get("password") or None, request.user)
                if cd.get("photo_upload"):
                    save_uploaded(cap.photo, cd["photo_upload"], f"captain_{team.pk}")
                    cap.save()
                audit(event, request.user, "team.update", {"team": team.id, "changed": tform.changed_data})
        except (ValueError, ImageRejected) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"{team.name} saved.")
            return redirect("members:teams", event_id=event.id)
    return render(request, "manage/team_edit.html", {"event": event, "team": team, "tform": tform, "cform": cform,
                                                     "captain": captain, "locked": locked})


@admin_required
@require_POST
def team_capacity(request, event_id):
    """Auto-distribute capacities, letting the admin choose which team is smaller."""
    event = _event(event_id)
    if event.status != AuctionEvent.Status.DRAFT:
        messages.error(request, "Capacities are locked once the auction has started.")
        return redirect("members:teams", event_id=event.id)
    team_list = list(Team.objects.filter(event=event))
    members = Member.objects.filter(event=event).count() or event.settings.expected_members
    smaller = request.POST.get("smaller_team")
    idx = next((i for i, t in enumerate(team_list) if str(t.id) == smaller), None)
    caps = engine.distribute_capacity(members, len(team_list), idx)
    for t, c in zip(team_list, caps):
        t.member_capacity = c
        t.save(update_fields=["member_capacity"])
    audit(event, request.user, "teams.capacity", {"capacities": caps})
    messages.success(request, "Capacities: " + ", ".join(f"{t.name} {c}+1" for t, c in zip(team_list, caps)))
    return redirect("members:teams", event_id=event.id)


# ------------------------------------------------------------------ members
SORTS = {"number": ("member_number", "member_code"), "name": ("full_name",), "code": ("member_code",),
         "status": ("status", "member_number"), "price": ("-final_price", "member_number"),
         "recent": ("-created_at",)}


@admin_required
def member_list(request, event_id):
    event = _event(event_id)
    qs = Member.objects.filter(event=event).select_related("team")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(full_name__icontains=q) | Q(member_code__icontains=q) | Q(category__icontains=q)
                       | Q(skill__icontains=q))
    for field in ("status", "category"):
        if request.GET.get(field):
            qs = qs.filter(**{field: request.GET[field]})
    if request.GET.get("team"):
        qs = qs.filter(team_id=request.GET["team"])
    if request.GET.get("photo") == "missing":
        qs = qs.filter(photo="")
    sort = request.GET.get("sort", "number")
    qs = qs.order_by(*SORTS.get(sort, SORTS["number"]))
    view = request.GET.get("view") or request.session.get("member_view", "grid")
    request.session["member_view"] = view
    page = Paginator(qs, 48 if view == "grid" else 100).get_page(request.GET.get("page"))
    categories = Member.objects.filter(event=event).exclude(category="").values_list("category", flat=True) \
        .distinct().order_by("category")
    counts = Member.objects.filter(event=event).aggregate(total=Count("id"), no_photo=Count("id", filter=Q(photo="")))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "manage/members.html", {
        "event": event, "page": page, "view": view, "q": q, "sort": sort, "categories": categories,
        "teams": Team.objects.filter(event=event), "statuses": Member.Status.choices, "counts": counts,
        "querystring": params.urlencode()})


@admin_required
def member_edit(request, event_id, member_id=None):
    event = _event(event_id)
    member = get_object_or_404(Member, pk=member_id, event=event) if member_id else None
    form = MemberForm(request.POST or None, request.FILES or None, instance=member, event=event)
    if request.method == "POST" and form.is_valid():
        m = form.save(commit=False)
        m.event = event
        if member is None and not m.base_price:
            m.base_price = event.settings.starting_bid
        try:
            if form.cleaned_data.get("remove_photo") and m.photo:
                m.photo.delete(save=False)
            if form.cleaned_data.get("photo_upload"):
                save_uploaded(m.photo, form.cleaned_data["photo_upload"], m.member_code)
        except ImageRejected as exc:
            form.add_error("photo_upload", str(exc))
        else:
            if m.member_number is None:
                last = Member.objects.filter(event=event).order_by("-member_number").first()
                m.member_number = (last.member_number or 0) + 1 if last else 1
            m.save()
            audit(event, request.user, "member.update" if member else "member.create", {"member": m.id})
            messages.success(request, f"{m.full_name} saved.")
            if "save_add" in request.POST:
                return redirect("members:member_add", event_id=event.id)
            return redirect("members:members", event_id=event.id)
    return render(request, "manage/member_form.html", {"event": event, "form": form, "member": member})


def _deletable(member):
    return member.status in (Member.Status.AVAILABLE, Member.Status.UPCOMING, Member.Status.UNSOLD) \
        and not TeamMember.objects.filter(member=member).exists() and not member.lots.exists()


@admin_required
@require_POST
def member_delete(request, event_id, member_id):
    event = _event(event_id)
    member = get_object_or_404(Member, pk=member_id, event=event)
    if not _deletable(member):
        messages.error(request, f"{member.full_name} has auction history and cannot be deleted.")
    else:
        audit(event, request.user, "member.delete", {"code": member.member_code, "name": member.full_name})
        if member.photo:
            member.photo.delete(save=False)
        member.delete()
        messages.success(request, "Member deleted.")
    return redirect("members:members", event_id=event.id)


@admin_required
@require_POST
def member_bulk(request, event_id):
    event = _event(event_id)
    ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
    action = request.POST.get("action")
    qs = Member.objects.filter(event=event, pk__in=ids)
    if not ids:
        messages.warning(request, "Select at least one member.")
    elif action == "delete":
        deleted = 0
        for m in qs:
            if _deletable(m):
                if m.photo:
                    m.photo.delete(save=False)
                m.delete()
                deleted += 1
        audit(event, request.user, "member.bulk_delete", {"ids": ids, "deleted": deleted})
        messages.success(request, f"Deleted {deleted} member(s). Members with auction history were kept.")
    elif action == "base_price":
        try:
            price = int(request.POST.get("value", ""))
            assert price >= 1
        except (ValueError, AssertionError):
            messages.error(request, "Enter a base price of at least 1.")
        else:
            n = qs.filter(status__in=Member.POOL_STATUSES).update(base_price=price)
            audit(event, request.user, "member.bulk_price", {"ids": ids, "price": price})
            messages.success(request, f"Base price set to {price} for {n} member(s).")
    elif action == "category":
        n = qs.update(category=request.POST.get("value", "")[:80])
        messages.success(request, f"Category updated for {n} member(s).")
    elif action in ("queue", "unqueue"):
        try:
            if action == "queue":
                engine.queue_members(event.id, request.user, ids)
            else:
                Member.objects.filter(event=event, pk__in=ids, status=Member.Status.UPCOMING) \
                    .update(status=Member.Status.AVAILABLE, queue_position=None)
        except AuctionError as exc:
            messages.error(request, exc.message)
        else:
            messages.success(request, "Upcoming queue updated.")
    else:
        messages.error(request, "Unknown action.")
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("members:members", event_id=event.id)


# ------------------------------------------------------------------ imports
@admin_required
def import_template(request, event_id):
    _event(event_id)
    resp = HttpResponse(importer.build_template(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="teambid_members_template.xlsx"'
    return resp


@admin_required
def import_upload(request, event_id):
    event = _event(event_id)
    form = ExcelImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            batch = importer.parse_excel(event, form.cleaned_data["excel"], request.user,
                                         form.cleaned_data.get("photos_zip"))
        except ValueError as exc:
            form.add_error("excel", str(exc))
        else:
            return redirect("members:import_preview", event_id=event.id, batch_id=batch.id)
    batches = ImportBatch.objects.filter(event=event)[:10]
    return render(request, "manage/import.html", {"event": event, "form": form, "batches": batches})


@admin_required
def import_preview(request, event_id, batch_id):
    event = _event(event_id)
    batch = get_object_or_404(ImportBatch, pk=batch_id, event=event)
    if request.method == "POST":
        if request.POST.get("action") == "discard":
            importer.discard(batch, request.user)
            messages.info(request, "Import discarded.")
            return redirect("members:import", event_id=event.id)
        try:
            created, skipped = importer.commit(batch, request.user)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"Imported {created} member(s)."
                             + (f" Skipped {len(skipped)} that already existed." if skipped else ""))
            return redirect("members:import_preview", event_id=event.id, batch_id=batch.id)
    general = batch.errors.filter(row_number__isnull=True)
    return render(request, "manage/import_preview.html", {"event": event, "batch": batch, "general": general})


@admin_required
def photos_upload(request, event_id):
    event = _event(event_id)
    form = PhotoUploadForm(request.POST or None, request.FILES or None)
    result = None
    if request.method == "POST" and form.is_valid():
        result = importer.bulk_photos(event, request.user, files=form.cleaned_data.get("photos"),
                                      zip_upload=form.cleaned_data.get("photos_zip"),
                                      overwrite=form.cleaned_data.get("overwrite"))
        messages.success(request, f"Matched {result.photos_matched} photo(s).")
    missing = Member.objects.filter(event=event, photo="").order_by("member_number")[:200]
    return render(request, "manage/photos.html", {"event": event, "form": form, "result": result,
                                                  "missing": missing})


# ------------------------------------------------------------------ history & allocation
@admin_required
def history(request, event_id):
    event = _event(event_id)
    tab = request.GET.get("tab", "bids")
    data = {
        "bids": AuctionBid.objects.filter(lot__event=event).select_related("team", "lot__member", "placed_by")
        .order_by("-created_at"),
        "ledger": BudgetTransaction.objects.filter(event=event).select_related("team", "member", "created_by")
        .order_by("-created_at", "-id"),
        "audit": AuctionAuditLog.objects.filter(event=event).select_related("user"),
        "activity": AuctionActivity.objects.filter(event=event).select_related("team"),
        "sales": TeamMember.objects.filter(event=event).select_related("team", "member").order_by("-created_at"),
    }
    page = Paginator(data.get(tab, data["bids"]), 100).get_page(request.GET.get("page"))
    return render(request, "manage/history.html", {"event": event, "tab": tab, "page": page})


@admin_required
def allocation(request, event_id):
    event = _event(event_id)
    if request.method == "POST":
        if request.POST.get("confirm") != "1":
            messages.error(request, "Please confirm the allocation.")
            return redirect("members:allocation", event_id=event.id)
        try:
            if request.POST.get("action") == "apply_plan":
                done = 0
                for item in engine.suggest_final_allocation(event):
                    if item["team"]:
                        engine.allocate_directly(event.id, request.user, item["member"].id, item["team"].id,
                                                 item["price"])
                        done += 1
                messages.success(request, f"Allocated {done} member(s).")
            else:
                engine.allocate_directly(event.id, request.user, int(request.POST["member_id"]),
                                         int(request.POST["team_id"]), request.POST.get("price") or None)
                messages.success(request, "Member allocated.")
        except AuctionError as exc:
            messages.error(request, exc.message)
        except (KeyError, ValueError):
            messages.error(request, "Choose a member and a team.")
        return redirect("members:allocation", event_id=event.id)
    from apps.auctions.services import budget

    team_rows = [{"team": t, "usage": budget.usage(t), "max_bid": budget.max_bid(t, event.settings)}
                 for t in Team.objects.filter(event=event)]
    return render(request, "manage/allocation.html", {
        "event": event, "plan": engine.suggest_final_allocation(event), "team_rows": team_rows,
        "pool": Member.objects.filter(event=event, status__in=Member.POOL_STATUSES).order_by("member_number")})
