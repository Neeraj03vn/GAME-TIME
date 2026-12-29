import asyncio
import hashlib
import math

from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.db import database_sync_to_async
from django.utils import timezone

from .models import Player, Room, RoomMembership
from .views import (
    advance_countdown,
    handle_player_disconnect,
    handle_player_reconnect,
    room_snapshot,
)


class RoomConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        route = self.scope['url_route']
        route_args = route.get('args', ())
        route_kwargs = route.get('kwargs', {})
        room_key = route_kwargs.get('room_key') if route_kwargs else (route_args[0] if route_args else '')
        self.room_key = room_key.upper()
        token = dict(self.scope['query_string'].decode().split('=') if '=' in s else (s, '') for s in self.scope['query_string'].decode().split('&') if s).get('token')
        self.player = await self.authenticate(token)
        if not self.player:
            await self.close(code=4401)
            return
        self.room = await self.get_room()
        if not self.room:
            await self.close(code=4404)
            return
        membership = await self.get_membership()
        if not membership:
            await self.close(code=4403)
            return
        await database_sync_to_async(membership.__class__.objects.filter(pk=membership.pk).update)(
            connected=True, left_at=None
        )
        self.group_name = f'room_{self.room_key}'
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        snapshot = await database_sync_to_async(room_snapshot)(self.room, self.player)
        await self.send_json({'type': 'state_snapshot', 'payload': snapshot})
        await database_sync_to_async(handle_player_reconnect)(self.room_key)
        await self.channel_layer.group_send(self.group_name, {
            'type': 'room_event',
            'event': {'type': 'player_reconnected', 'playerId': str(self.player.id), 'playerName': self.player.name},
        })

    @database_sync_to_async
    def authenticate(self, token):
        if not token:
            return None
        return Player.objects.filter(session_hash=hashlib.sha256(token.encode()).hexdigest()).first()

    @database_sync_to_async
    def get_room(self):
        return Room.objects.select_related('game', 'host').filter(key=self.room_key).first()

    @database_sync_to_async
    def get_membership(self):
        return RoomMembership.objects.filter(room=self.room, player=self.player, left_at=None).first()

    async def disconnect(self, code):
        if hasattr(self, 'group_name') and hasattr(self, 'player'):
            await database_sync_to_async(RoomMembership.objects.filter(room=self.room, player=self.player).update)(
                connected=False
            )
            await database_sync_to_async(handle_player_disconnect)(self.room_key, self.player.id)
            await self.channel_layer.group_send(self.group_name, {
                'type': 'room_event',
                'event': {'type': 'player_disconnected', 'playerId': str(self.player.id), 'playerName': self.player.name},
            })
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if content.get('type') == 'ping':
            await self.send_json({'type': 'pong'})
        elif content.get('type') == 'sync':
            snapshot = await database_sync_to_async(room_snapshot)(self.room, self.player)
            await self.send_json({'type': 'state_snapshot', 'payload': snapshot})

    async def room_event(self, event):
        await self.send_json(event)
        game_event = event.get('event', {})
        if (
            game_event.get('type') == 'countdown_started'
            and self.room.host_id == self.player.id
        ):
            current_task = getattr(self, 'countdown_task', None)
            if current_task and not current_task.done():
                current_task.cancel()
            self.countdown_task = asyncio.create_task(
                self._broadcast_countdown_updates(
                    game_event['roundId'],
                    game_event['countdownEndsAt'],
                )
            )

    async def _broadcast_countdown_updates(self, round_id, countdown_ends_at):
        remaining = math.ceil((countdown_ends_at - timezone.now().timestamp() * 1000) / 1000)
        while remaining > 0:
            await asyncio.sleep(0.1)
            next_remaining = max(
                0,
                math.ceil((countdown_ends_at - timezone.now().timestamp() * 1000) / 1000),
            )
            if next_remaining != remaining:
                await self.channel_layer.group_send(self.group_name, {
                    'type': 'room_event',
                    'event': {
                        'type': 'countdown_updated',
                        'roundId': round_id,
                        'secondsRemaining': next_remaining,
                    },
                })
                remaining = next_remaining
        await database_sync_to_async(advance_countdown)(
            self.room_key,
            round_id,
        )
