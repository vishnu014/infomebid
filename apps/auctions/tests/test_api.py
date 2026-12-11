"""Portal API, permissions, uploads, export and the live WebSocket feed."""
import io
import json
import shutil
import tempfile
import zipfile

from asgiref.sync import async_to_sync
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, TransactionTestCase, override_settings
from openpyxl import Workbook, load_workbook
from PIL import Image

from apps.auctions.models import AuctionEvent, Member
from apps.auctions.routing import websocket_urlpatterns
from apps.auctions.services import engine

from .helpers import PASSWORD, m, make_auction

TMP_MEDIA, TMP_STAGE = tempfile.mkdtemp(), tempfile.mkdtemp()


def jpeg(color="red"):
    out = io.BytesIO()
    Image.new("RGB", (300, 200), color).save(out, "JPEG")
    return out.getvalue()


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "Members"
    ws.append(["Member ID", "Full Name", "Photo Filename", "Category", "Skill", "Description", "Base Price"])
    for r in rows:
        ws.append(list(r))
    out = io.BytesIO()
    wb.save(out)
    return SimpleUploadedFile("members.xlsx", out.getvalue())


@override_settings(MEDIA_ROOT=TMP_MEDIA, IMPORT_STAGING_DIR=TMP_STAGE)
class PortalApiTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP_MEDIA, ignore_errors=True)
        shutil.rmtree(TMP_STAGE, ignore_errors=True)

    def setUp(self):
        self.event, self.admin, self.teams = make_auction(members=6)
        self.c = Client()
        self.c.login(username=self.admin.username, password=PASSWORD)
        self.base = f"/api/portal/{self.event.id}/"

    def post(self, path, data=None, client=None):
        return (client or self.c).post(self.base + path, json.dumps(data or {}), content_type="application/json")

    def test_pages(self):
        self.assertEqual(self.c.get("/portal/").status_code, 200)
        self.assertEqual(self.c.get(f"/portal/{self.event.id}/").status_code, 200)
        self.assertEqual(Client().get(f"/live/{self.event.slug}/").status_code, 200)  # public
        self.assertEqual(Client().get("/live/").status_code, 302)
        self.assertEqual(Client().get("/portal/").status_code, 302)  # login required

    def test_permissions(self):
        anon = Client()
        self.assertEqual(self.post("assign/", {}, anon).status_code, 401)
        User = get_user_model()
        User.objects.create_user("viewer", password=PASSWORD)
        viewer = Client()
        viewer.login(username="viewer", password=PASSWORD)
        self.assertEqual(self.post("show/", {"random": 1}, viewer).status_code, 403)
        self.assertEqual(viewer.get("/portal/").status_code, 403)
        self.assertEqual(anon.get(f"/api/live/{self.event.id}/state/").status_code, 200)

    def test_csrf_enforced(self):
        c = Client(enforce_csrf_checks=True)
        c.login(username=self.admin.username, password=PASSWORD)
        self.assertEqual(self.post("show/", {"random": 1}, c).status_code, 403)

    def test_full_flow_over_api(self):
        self.assertTrue(self.post("show/", {"random": 1}).json()["ok"])
        on = self.c.get(self.base + "state/").json()["state"]["on_screen"]
        r = self.post("assign/", {"member_id": on["id"], "team_id": self.teams[0].id, "price": 7}).json()
        self.assertEqual(r["result"], "assigned")
        prem_id = m(self.event, 2).id if on["code"] != "M002" else m(self.event, 3).id
        r = self.post("assign/", {"member_id": prem_id, "price": 15}).json()
        self.assertEqual(r["result"], "premium")
        bad = self.post("assign/", {"member_id": prem_id, "team_id": self.teams[0].id, "price": 9999})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("error", bad.json())
        st = self.c.get(self.base + "state/").json()["state"]
        self.assertEqual(st["counts"]["sold"], 1)
        self.assertEqual(st["counts"]["premium"], 1)
        self.assertTrue(st["can_undo"])
        self.assertTrue(self.post("undo/").json()["ok"])
        self.assertTrue(self.post("publish/", {"on": 1}).json()["ok"])
        self.assertTrue(AuctionEvent.objects.get(pk=self.event.pk).published)

    def test_reset_requires_name_and_password(self):
        self.assertFalse(self.post("reset/", {"confirm_name": "nope", "password": PASSWORD}).json()["ok"])
        self.assertFalse(self.post("reset/", {"confirm_name": self.event.name, "password": "x"}).json()["ok"])
        self.assertTrue(self.post("reset/", {"confirm_name": self.event.name, "password": PASSWORD}).json()["ok"])

    def test_member_save_validation_and_photo(self):
        r = self.c.post(self.base + "members/save/", {"member_code": "M001", "full_name": "Dup"})
        self.assertIn("already", r.json()["error"])
        r = self.c.post(self.base + "members/save/", {"member_code": "NEW1", "full_name": "New Person",
                                                      "photo_upload": SimpleUploadedFile("a.jpg", jpeg())})
        self.assertTrue(r.json()["ok"])
        self.assertTrue(Member.objects.get(member_code="NEW1").photo)
        r = self.c.post(self.base + "members/save/", {"member_code": "NEW2", "full_name": "Bad",
                                                      "photo_upload": SimpleUploadedFile("a.jpg", b"not image")})
        self.assertFalse(r.json()["ok"])

    def test_delete_only_waiting_members(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.teams[0].id, 2)
        r = self.post("members/delete/", {"ids": [m(self.event, 1).id, m(self.event, 2).id]}).json()
        self.assertEqual((r["deleted"], r["kept"]), (1, 1))

    def test_excel_import_with_zip(self):
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as z:
            z.writestr("X01.jpg", jpeg())
            z.writestr("../evil/X02.png", jpeg("blue"))
            z.writestr("bad.jpg", b"nope")
        r = self.c.post(self.base + "import/preview/", {
            "excel": xlsx([("X01", "One", "", "", "", "", 1), ("X02", "Two", "", "", "", "", 1),
                           ("M001", "Dup", "", "", "", "", 1), ("", "No id", "", "", "", "", 1)]),
            "photos_zip": SimpleUploadedFile("p.zip", zbuf.getvalue())}).json()
        self.assertTrue(r["ok"])
        b = r["batch"]
        self.assertEqual((b["valid"], b["invalid"], b["photos_matched"]), (2, 2, 2))
        c = self.post("import/commit/", {"batch_id": b["id"]}).json()
        self.assertEqual(c["created"], 2)
        self.assertTrue(Member.objects.get(member_code="X02").photo)
        self.assertFalse(self.post("import/commit/", {"batch_id": b["id"]}).json()["ok"])  # no double import

    def test_bulk_photos(self):
        r = self.c.post(self.base + "photos/", {"photos": [SimpleUploadedFile("M003.png", jpeg()),
                                                           SimpleUploadedFile("zzz.jpg", jpeg())]}).json()
        self.assertEqual((r["matched"], r["unmatched"]), (1, ["zzz.jpg"]))

    def test_team_save_and_balance(self):
        t = self.teams[0]
        r = self.c.post(self.base + f"teams/{t.id}/save/", {"name": "Thunder", "short_name": "THU", "color": "#123abc",
                                                            "captain_name": "Asha", "capacity": 2,
                                                            "logo_upload": SimpleUploadedFile("l.png", jpeg())})
        self.assertTrue(r.json()["ok"], r.json())
        t.refresh_from_db()
        self.assertEqual((t.name, t.color, t.captain_name), ("Thunder", "#123ABC", "Asha"))
        self.assertTrue(t.logo)
        r = self.post("teams/balance/", {"smaller_team": self.teams[0].id}).json()
        self.assertEqual(r["capacities"], [2, 2, 2])

    def test_budget_locked_after_assignment(self):
        ok = self.post("settings/", {"name": "Renamed", "initial_budget": 300, "min_price": 1,
                                     "premium_threshold": 15}).json()
        self.assertTrue(ok["ok"])
        self.assertEqual(self.event.teams.first().initial_budget, 300)
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.teams[0].id, 2)
        r = self.post("settings/", {"name": "Renamed", "initial_budget": 250, "min_price": 1,
                                    "premium_threshold": 15}).json()
        self.assertFalse(r["ok"])

    def test_create_and_delete_event(self):
        r = self.c.post("/api/portal/events/create/", json.dumps({"name": "Second", "team_count": 4,
                                                                  "expected_members": 10, "initial_budget": 100,
                                                                  "premium_threshold": 12}),
                        content_type="application/json").json()
        ev = AuctionEvent.objects.get(pk=r["id"])
        self.assertEqual(ev.teams.count(), 4)
        self.assertFalse(self.c.post(f"/api/portal/{ev.id}/delete/", json.dumps({"confirm_name": "x"}),
                                     content_type="application/json").json()["ok"])
        self.assertTrue(self.c.post(f"/api/portal/{ev.id}/delete/", json.dumps({"confirm_name": "Second"}),
                                    content_type="application/json").json()["ok"])

    def test_export_and_template(self):
        engine.assign(self.event.id, self.admin, m(self.event, 1).id, self.teams[0].id, 3)
        r = self.c.get(self.base + "export.xlsx")
        wb = load_workbook(io.BytesIO(r.content))
        self.assertIn(self.teams[0].name, wb.sheetnames)
        self.assertEqual(self.c.get(self.base + "import/template.xlsx").status_code, 200)


class LiveSocketTests(TransactionTestCase):
    def test_live_feed_receives_assignment_and_resyncs(self):
        event, admin, teams = make_auction(members=6)
        app = URLRouter(websocket_urlpatterns)

        async def go():
            ws = WebsocketCommunicator(app, f"/ws/auction/{event.id}/")
            ok, _ = await ws.connect()
            self.assertTrue(ok)
            hello = await ws.receive_json_from(timeout=5)
            self.assertEqual(hello["state"]["counts"]["sold"], 0)
            from channels.db import database_sync_to_async

            await database_sync_to_async(engine.assign)(event.id, admin, (await database_sync_to_async(m)(event, 1)).id,
                                                        teams[0].id, 4)
            msg = await ws.receive_json_from(timeout=5)
            self.assertEqual(msg["type"], "assigned")
            self.assertEqual(msg["data"]["price"], 4)
            self.assertEqual(msg["state"]["teams"][0]["available"], 196)
            await ws.send_json_to({"type": "ping", "t": 1})
            self.assertEqual((await ws.receive_json_from(timeout=5))["type"], "pong")
            await ws.disconnect()
            again = WebsocketCommunicator(app, f"/ws/auction/{event.id}/")
            await again.connect()
            snap = await again.receive_json_from(timeout=5)
            self.assertEqual(snap["state"]["counts"]["sold"], 1)
            await again.disconnect()
            bad = WebsocketCommunicator(app, "/ws/auction/999999/")
            ok, _ = await bad.connect()
            self.assertFalse(ok)
        async_to_sync(go)()


class ShuffleApiTests(TestCase):
    def test_shuffle_endpoint(self):
        event, admin, teams = make_auction(members=9)
        c = Client()
        c.login(username=admin.username, password=PASSWORD)
        r = c.post(f"/api/portal/{event.id}/shuffle/", json.dumps({"scope": "remaining"}),
                   content_type="application/json").json()
        self.assertEqual((r["placed"], r["left"]), (9, 0))
        r = c.post(f"/api/portal/{event.id}/shuffle/", json.dumps({}), content_type="application/json").json()
        self.assertFalse(r["ok"])  # nobody left
        self.assertEqual(Client().post(f"/api/portal/{event.id}/shuffle/").status_code, 401)
