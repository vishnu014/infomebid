"""HTTP API, permissions, CSRF, WebSocket authorisation / broadcast / state recovery."""
import json

from asgiref.sync import async_to_sync
from channels.auth import AuthMiddlewareStack
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.test import Client, TransactionTestCase

from apps.auctions.models import AuctionEvent, AuctionLot
from apps.auctions.routing import websocket_urlpatterns
from apps.auctions.services import bidding

from .helpers import PASSWORD, make_auction, open_lot

ws_app = AuthMiddlewareStack(URLRouter(websocket_urlpatterns))


def session_cookie(user):
    s = SessionStore()
    s[SESSION_KEY] = str(user.pk)
    s[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
    s[HASH_SESSION_KEY] = user.get_session_auth_hash()
    s.save()
    return f"{settings.SESSION_COOKIE_NAME}={s.session_key}".encode()


class ApiPermissionTests(TransactionTestCase):
    def setUp(self):
        self.event, self.admin, self.teams, self.caps = make_auction()

    def client_for(self, user, csrf=False):
        c = Client(enforce_csrf_checks=csrf)
        c.login(username=user.username, password=PASSWORD)
        return c

    def post(self, c, url, data):
        return c.post(url, json.dumps(data), content_type="application/json")

    def test_captain_login_redirects_to_dashboard(self):
        c = Client()
        r = c.post("/accounts/login/", {"username": self.caps[0].username, "password": PASSWORD}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.teams[0].name)

    def test_wrong_password_rejected(self):
        c = Client()
        self.assertFalse(c.login(username=self.caps[0].username, password="nope"))

    def test_captain_cannot_control_auction(self):
        c = self.client_for(self.caps[0])
        r = self.post(c, f"/api/events/{self.event.id}/control/pause/", {})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(c.get("/manage/").status_code, 403)

    def test_anonymous_cannot_bid_or_control(self):
        c = Client()
        self.assertEqual(self.post(c, f"/api/events/{self.event.id}/bid/", {"amount": 1}).status_code, 401)
        self.assertEqual(self.post(c, f"/api/events/{self.event.id}/control/start/", {}).status_code, 401)

    def test_admin_cannot_bid(self):
        open_lot(self.event, self.admin)
        r = self.post(self.client_for(self.admin), f"/api/events/{self.event.id}/bid/", {"amount": 1})
        self.assertEqual(r.status_code, 403)

    def test_bid_via_http_and_state(self):
        open_lot(self.event, self.admin)
        c = self.client_for(self.caps[1])
        r = self.post(c, f"/api/events/{self.event.id}/bid/", {"amount": 3, "nonce": "n1"})
        self.assertEqual(r.json(), {"ok": True, "amount": 3, "bid_id": r.json()["bid_id"], "duplicate": False,
                                    "premium_hold": False})
        state = c.get(f"/api/events/{self.event.id}/state/").json()
        self.assertEqual(state["state"]["lot"]["current_bid"], 3)
        self.assertTrue(state["captain"]["leading"])
        self.assertNotIn("admin", state)
        bad = self.post(self.client_for(self.caps[2]), f"/api/events/{self.event.id}/bid/", {"amount": 2})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["code"], "too_low")

    def test_csrf_enforced_on_bid(self):
        open_lot(self.event, self.admin)
        c = self.client_for(self.caps[0], csrf=True)
        r = self.post(c, f"/api/events/{self.event.id}/bid/", {"amount": 1})
        self.assertEqual(r.status_code, 403)

    def test_destructive_actions_require_confirmation(self):
        c = self.client_for(self.admin)
        r = self.post(c, f"/api/events/{self.event.id}/control/undo/", {})
        self.assertEqual(r.json()["code"], "confirm_required")

    def test_admin_control_flow_over_http(self):
        c = self.client_for(self.admin)
        self.assertTrue(self.post(c, f"/api/events/{self.event.id}/control/select/", {"random": 1}).json()["ok"])
        self.assertTrue(self.post(c, f"/api/events/{self.event.id}/control/open/", {}).json()["ok"])
        bidding.place_bid(self.event.id, self.caps[0], 4)
        self.assertTrue(self.post(c, f"/api/events/{self.event.id}/control/close/", {}).json()["ok"])
        self.assertTrue(self.post(c, f"/api/events/{self.event.id}/control/sell/", {}).json()["ok"])
        self.assertTrue(self.post(c, f"/api/events/{self.event.id}/control/undo/", {"confirm": 1}).json()["ok"])

    def test_restricted_spectator_access(self):
        AuctionEvent.objects.filter(pk=self.event.pk).update(spectator_access="login")
        self.assertEqual(Client().get(f"/api/events/{self.event.id}/state/").status_code, 401)
        self.assertEqual(Client().get(f"/live/{self.event.slug}/").status_code, 302)


class WebSocketTests(TransactionTestCase):
    def setUp(self):
        self.event, self.admin, self.teams, self.caps = make_auction()

    async def connect(self, user=None):
        headers = [(b"origin", b"http://testserver"), (b"host", b"testserver")]
        if user:
            headers.append((b"cookie", await self._cookie(user)))
        comm = WebsocketCommunicator(ws_app, f"/ws/auction/{self.event.id}/", headers=headers)
        connected, code = await comm.connect()
        return comm, connected, code

    async def _cookie(self, user):
        from channels.db import database_sync_to_async

        return await database_sync_to_async(session_cookie)(user)

    def test_spectator_connects_and_gets_snapshot(self):
        async def go():
            comm, ok, _ = await self.connect()
            self.assertTrue(ok)
            hello = await comm.receive_json_from(timeout=5)
            self.assertEqual(hello["type"], "hello")
            self.assertEqual(hello["role"], "spectator")
            self.assertEqual(len(hello["state"]["teams"]), 3)
            self.assertNotIn("captain", hello)
            await comm.send_json_to({"type": "ping", "t": 1})
            pong = await comm.receive_json_from(timeout=5)
            self.assertEqual(pong["type"], "pong")
            # spectators cannot bid
            await comm.send_json_to({"type": "bid", "amount": 1, "ref": "x"})
            res = await comm.receive_json_from(timeout=5)
            self.assertFalse(res["ok"])
            await comm.disconnect()
        async_to_sync(go)()

    def test_login_required_event_rejects_anonymous_socket(self):
        AuctionEvent.objects.filter(pk=self.event.pk).update(spectator_access="login")

        async def go():
            comm, ok, code = await self.connect()
            self.assertFalse(ok)
            self.assertEqual(code, 4403)
        async_to_sync(go)()

    def test_captain_bids_over_socket_and_broadcast_reaches_spectators(self):
        open_lot(self.event, self.admin)

        async def go():
            spec, ok, _ = await self.connect()
            await spec.receive_json_from(timeout=5)
            cap, ok, _ = await self.connect(self.caps[0])
            hello = await cap.receive_json_from(timeout=5)
            self.assertEqual(hello["role"], "captain")
            self.assertTrue(hello["captain"]["can_bid"])
            await cap.send_json_to({"type": "bid", "amount": 2, "nonce": "ws1", "ref": "r1"})
            got_result = got_broadcast = False
            for _ in range(4):
                m = await cap.receive_json_from(timeout=5)
                if m.get("ref") == "r1":
                    self.assertTrue(m["ok"])
                    got_result = True
                elif m.get("type") == "bid":
                    self.assertTrue(m["captain"]["leading"])
                    got_broadcast = True
                if got_result and got_broadcast:
                    break
            self.assertTrue(got_result and got_broadcast)
            m = await spec.receive_json_from(timeout=5)
            self.assertEqual(m["type"], "bid")
            self.assertEqual(m["state"]["lot"]["current_bid"], 2)
            # reconnection: a new socket receives the authoritative state immediately
            await spec.disconnect()
            again, ok, _ = await self.connect()
            snap = await again.receive_json_from(timeout=5)
            self.assertEqual(snap["state"]["lot"]["current_bid"], 2)
            self.assertGreater(snap["state"]["lot"]["remaining_ms"], 0)
            await again.disconnect()
            await cap.disconnect()
        async_to_sync(go)()

    def test_timer_not_restarted_by_reconnect(self):
        lot = open_lot(self.event, self.admin)
        closes_at = AuctionLot.objects.get(pk=lot.pk).closes_at

        async def go():
            for _ in range(2):
                comm, ok, _ = await self.connect()
                snap = await comm.receive_json_from(timeout=5)
                self.assertEqual(snap["state"]["lot"]["closes_at"], int(closes_at.timestamp() * 1000))
                await comm.disconnect()
        async_to_sync(go)()
