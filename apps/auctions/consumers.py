"""Read-only WebSocket feed for the live screen and the admin portal."""
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .models import AuctionEvent
from .services import state
from .services.broadcast import group_name


class AuctionConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.event_id = int(self.scope["url_route"]["kwargs"]["event_id"])
        if not await database_sync_to_async(AuctionEvent.objects.filter(pk=self.event_id).exists)():
            await self.close(code=4404)
            return
        self.group = group_name(self.event_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        await self._send("hello")

    async def disconnect(self, code):
        if hasattr(self, "group"):
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def _send(self, event_type, data=None, snapshot=None):
        if snapshot is None:
            snapshot = await database_sync_to_async(state.public_state)(self.event_id)
        await self.send_json({"type": event_type, "data": data or {}, "state": snapshot})

    async def receive_json(self, content, **kwargs):
        kind = content.get("type") if isinstance(content, dict) else None
        if kind == "ping":
            await self.send_json({"type": "pong", "server_time": state.now_ms(), "t": content.get("t")})
        elif kind == "sync":
            await self._send("sync")

    async def auction_message(self, message):
        await self._send(message["event_type"], message.get("data"), message.get("state"))
