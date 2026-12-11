"""Two pages – the admin portal and the live screen – plus the JSON API they use."""
import json
import logging

from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import admin_required, is_auction_admin
from apps.members.models import ImportBatch
from apps.members.services import importer
from apps.members.services.images import ImageRejected, save_uploaded

from .forms import CreateEventForm, MemberForm, SettingsForm, TeamForm, errors_text
from .models import AuctionEvent, Member, Team
from .services import broadcast, engine, state
from .services.audit import log
from .services.errors import AuctionError
from .services.setup import create_event

logger = logging.getLogger("teambid")


def _data(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body or b"{}")
        except ValueError:
            return {}
    return request.POST


def ok(**extra):
    return JsonResponse({"ok": True, **extra})


def fail(message, status=400, **extra):
    return JsonResponse({"ok": False, "error": message, **extra}, status=status)


def api(view):
    """Admin-only JSON endpoint; AuctionError → JSON error."""
    @admin_required
    def wrapper(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except AuctionError as exc:
            return JsonResponse(exc.as_dict(), status=exc.status)
        except ImageRejected as exc:
            return fail(str(exc))
    wrapper.__name__ = view.__name__
    return wrapper


def _changed(event, kind="updated"):
    """Non-auction edits (members, teams, settings) still refresh every open screen."""
    with transaction.atomic():
        broadcast.emit(event, kind)


# ======================================================================== pages
def home(request):
    if is_auction_admin(request.user):
        return redirect("auctions:portal")
    return redirect("auctions:live_latest")


def live_latest(request):
    event = AuctionEvent.objects.order_by("-updated_at").first()
    if not event:
        return render(request, "live/empty.html")
    return redirect("auctions:live", slug=event.slug)


def live(request, slug):
    event = get_object_or_404(AuctionEvent, slug=slug)
    return render(request, "live/screen.html", {"event": event})


@admin_required
def portal(request, event_id=None):
    events = list(AuctionEvent.objects.all())
    event = None
    if event_id:
        event = get_object_or_404(AuctionEvent, pk=event_id)
    elif request.session.get("event_id"):
        event = next((e for e in events if e.id == request.session["event_id"]), None)
    event = event or (events[0] if events else None)
    if event:
        request.session["event_id"] = event.id
    return render(request, "portal/portal.html", {"event": event, "events": events})


# ======================================================================== read APIs
@require_GET
def api_live_state(request, event_id):
    get_object_or_404(AuctionEvent, pk=event_id)
    return JsonResponse({"ok": True, "state": state.public_state(event_id)})


@require_GET
@api
def api_admin_state(request, event_id):
    get_object_or_404(AuctionEvent, pk=event_id)
    return JsonResponse({"ok": True, "state": state.admin_state(event_id)})


# ======================================================================== auction actions
@require_POST
@api
def api_show(request, event_id):
    d = _data(request)
    engine.show_member(event_id, request.user, member_id=d.get("member_id") or None,
                       randomize=bool(d.get("random")), premium_round=bool(d.get("premium")))
    return ok()


@require_POST
@api
def api_clear(request, event_id):
    engine.clear_screen(event_id, request.user)
    return ok()


@require_POST
@api
def api_assign(request, event_id):
    d = _data(request)
    result, member = engine.assign(event_id, request.user, d.get("member_id"), d.get("team_id"), d.get("price"))
    return ok(result=result, member=member.full_name)


@require_POST
@api
def api_shuffle(request, event_id):
    d = _data(request)
    spread = str(d.get("spread_premium", "1")).lower() in ("1", "true", "yes", "on")
    placed, left = engine.shuffle_teams(event_id, request.user, d.get("scope", "remaining"), spread)
    return ok(placed=placed, left=left)


@require_POST
@api
def api_undo(request, event_id):
    return ok(message=engine.undo_last(event_id, request.user))


@require_POST
@api
def api_unassign(request, event_id):
    return ok(message=engine.unassign(event_id, request.user, _data(request).get("member_id")))


@require_POST
@api
def api_publish(request, event_id):
    on = str(_data(request).get("on", "1")).lower() in ("1", "true", "yes")
    waiting = engine.publish(event_id, request.user, on)
    return ok(unassigned=waiting)


@require_POST
@api
def api_reset(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    d = _data(request)
    if d.get("confirm_name", "").strip() != event.name:
        return fail("Type the auction name exactly to confirm.")
    if not request.user.check_password(d.get("password", "")):
        log(event, request.user, "reset.denied", "Reset refused – wrong password", request=request)
        return fail("Incorrect password.")
    return ok(summary=engine.reset(event_id, request.user, request=request))


# ======================================================================== members
@require_POST
@api
def api_member_save(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    member = get_object_or_404(Member, pk=request.POST["id"], event=event) if request.POST.get("id") else None
    form = MemberForm(request.POST, request.FILES, instance=member, event=event)
    if not form.is_valid():
        return fail(errors_text(form))
    m = form.save(commit=False)
    m.event = event
    if form.cleaned_data.get("remove_photo") and m.photo:
        m.photo.delete(save=False)
    if form.cleaned_data.get("photo_upload"):
        save_uploaded(m.photo, form.cleaned_data["photo_upload"], m.member_code)
    if m.member_number is None:
        last = Member.objects.filter(event=event).exclude(member_number=None).order_by("-member_number").first()
        m.member_number = (last.member_number + 1) if last else 1
    m.save()
    log(event, request.user, "member.save", f"Member saved: {m.full_name}", member=m)
    _changed(event)
    return ok(id=m.id)


@require_POST
@api
def api_member_delete(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    ids = _data(request).get("ids") or []
    ids = [int(i) for i in ids if str(i).isdigit()]
    deleted, kept = 0, 0
    for m in Member.objects.filter(event=event, pk__in=ids):
        if m.status != Member.Status.POOL or event.on_screen_id == m.id:
            kept += 1
            continue
        if m.photo:
            m.photo.delete(save=False)
        m.delete()
        deleted += 1
    log(event, request.user, "member.delete", f"Deleted {deleted} member(s)", details={"ids": ids})
    _changed(event)
    return ok(deleted=deleted, kept=kept)


@require_GET
@admin_required
def api_import_template(request, event_id):
    resp = HttpResponse(importer.build_template(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = 'attachment; filename="teambid_members_template.xlsx"'
    return resp


def _batch_json(b):
    return {"id": b.id, "status": b.status, "total": b.total_rows, "valid": b.valid_rows, "invalid": b.invalid_rows,
            "photos_matched": b.photos_matched,
            "rows": [{"row": r["row"], "code": r["code"], "name": r["name"], "category": r["category"],
                      "skill": r["skill"], "photo": r["photo_key"] or "", "errors": [e[1] for e in r["errors"]],
                      "warnings": [w[1] for w in r["warnings"]]} for r in b.rows],
            "notes": list(b.errors.filter(row_number__isnull=True).values_list("message", flat=True))}


@require_POST
@api
def api_import_preview(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    if "excel" not in request.FILES:
        return fail("Choose the members Excel file.")
    try:
        batch = importer.parse_excel(event, request.FILES["excel"], request.user, request.FILES.get("photos_zip"))
    except ValueError as exc:
        return fail(str(exc))
    return ok(batch=_batch_json(batch))


@require_POST
@api
def api_import_commit(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    batch = get_object_or_404(ImportBatch, pk=_data(request).get("batch_id"), event=event)
    if _data(request).get("discard"):
        importer.discard(batch, request.user)
        return ok()
    try:
        created, skipped = importer.commit(batch, request.user)
    except ValueError as exc:
        return fail(str(exc))
    _changed(event)
    return ok(created=created, skipped=skipped)


@require_POST
@api
def api_photos(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    files, zip_upload = request.FILES.getlist("photos"), request.FILES.get("photos_zip")
    if not files and not zip_upload:
        return fail("Choose image files or a ZIP.")
    batch = importer.bulk_photos(event, request.user, files=files, zip_upload=zip_upload,
                                 overwrite=request.POST.get("overwrite", "1") == "1")
    _changed(event)
    return ok(matched=batch.photos_matched, unmatched=batch.summary.get("unmatched", []),
              problems=batch.summary.get("problems", []))


# ======================================================================== teams & settings
@require_POST
@api
def api_team_save(request, event_id, team_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    team = get_object_or_404(Team, pk=team_id, event=event)
    sold = Member.objects.filter(team=team, status=Member.Status.SOLD).count()
    form = TeamForm(request.POST, request.FILES, instance=team)
    if not form.is_valid():
        return fail(errors_text(form))
    t = form.save(commit=False)
    if t.capacity < sold:
        return fail(f"{team.name} already has {sold} members – capacity cannot be lower.")
    if form.cleaned_data.get("logo_upload"):
        save_uploaded(t.logo, form.cleaned_data["logo_upload"], f"logo_{t.pk}", max_size=400, fmt="PNG")
    if form.cleaned_data.get("captain_photo_upload"):
        save_uploaded(t.captain_photo, form.cleaned_data["captain_photo_upload"], f"captain_{t.pk}")
    t.save()
    log(event, request.user, "team.save", f"Team saved: {t.name}", team=t)
    _changed(event)
    return ok()


@require_POST
@api
def api_team_balance(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    teams = list(Team.objects.filter(event=event).annotate(n=Count("members", filter=Q(members__status="sold"))))
    total = Member.objects.filter(event=event).count()
    smaller = str(_data(request).get("smaller_team", ""))
    idx = next((i for i, t in enumerate(teams) if str(t.id) == smaller), None)
    caps = engine.distribute_capacity(total, len(teams), idx)
    for t, c in zip(teams, caps):
        if c < t.n:
            return fail(f"{t.name} already has {t.n} members.")
    for t, c in zip(teams, caps):
        Team.objects.filter(pk=t.pk).update(capacity=c)
    log(event, request.user, "team.balance", "Capacities: " + ", ".join(f"{t.name} {c}" for t, c in zip(teams, caps)))
    _changed(event)
    return ok(capacities=caps)


@require_POST
@api
def api_settings(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    spent = any(t.spent_points for t in event.teams.all())
    old_budget = event.initial_budget
    form = SettingsForm(_data(request), instance=event)
    if not form.is_valid():
        return fail(errors_text(form))
    if spent and form.cleaned_data["initial_budget"] != old_budget:
        return fail("The budget can't change after members have been assigned. Reset the auction first.")
    with transaction.atomic():
        form.save()
        if not spent:
            Team.objects.filter(event=event).update(initial_budget=event.initial_budget)
        log(event, request.user, "settings", "Settings updated", details={"changed": form.changed_data})
        broadcast.emit(event, "updated")
    return ok()


@require_POST
@admin_required
def api_event_create(request):
    form = CreateEventForm(_data(request))
    if not form.is_valid():
        return fail(errors_text(form))
    d = form.cleaned_data
    event = create_event(d["name"], request.user, d["team_count"], d["expected_members"], d["initial_budget"],
                         d["premium_threshold"])
    request.session["event_id"] = event.id
    return ok(id=event.id)


@require_POST
@admin_required
def api_event_delete(request, event_id):
    event = get_object_or_404(AuctionEvent, pk=event_id)
    if _data(request).get("confirm_name", "").strip() != event.name:
        return fail("Type the auction name exactly to delete it.")
    log(event, request.user, "event.delete", f"Deleted auction {event.name}")
    event.delete()
    request.session.pop("event_id", None)
    return ok()


@require_GET
@admin_required
def export_teams(request, event_id):
    from .services.export import build_workbook

    event = get_object_or_404(AuctionEvent, pk=event_id)
    resp = HttpResponse(build_workbook(event),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{event.slug}_final_teams.xlsx"'
    return resp


def not_found(*a, **k):
    raise Http404
