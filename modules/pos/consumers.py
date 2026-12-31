from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .access import scope_pos_queryset
from .models import POSSession


class POSRealtimeConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        access = await self._session_access()
        if not access:
            await self.close(code=4403)
            return
        self.profile_id = access["profile_id"]
        self.group_name = f"pos_profile_{self.profile_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        await self.send_json({"type": "pos.connected", "session_id": int(self.session_id)})

    async def disconnect(self, close_code):
        if getattr(self, "group_name", None):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if content.get("type") == "pos.ping":
            await self.send_json({"type": "pos.pong"})

    async def pos_change(self, event):
        await self.send_json({
            "type": "pos.change",
            "sequence": event["sequence"],
            "model_name": event["model_name"],
            "record_identifier": event["record_identifier"],
            "operation": event["operation"],
            "payload": event.get("payload", {}),
        })

    @database_sync_to_async
    def _session_access(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            return None
        sessions = scope_pos_queryset(
            user,
            "pos-sessions",
            POSSession.objects.filter(status=POSSession.Status.OPEN),
        ).select_related("register__profile")
        session = sessions.filter(pk=self.session_id).first()
        if not session or not session.register.profile_id:
            return None
        return {"profile_id": session.register.profile_id}
