import uuid
from django.db import models


class Player(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=40)
    session_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_active = models.DateTimeField(auto_now=True)


class Game(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=40)
    game_type = models.CharField(max_length=40, unique=True)
    active = models.BooleanField(default=True)


class Room(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=60)
    key = models.CharField(max_length=12, unique=True)
    game = models.ForeignKey(Game, on_delete=models.PROTECT)
    host = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL, related_name='hosted_rooms')
    max_players = models.PositiveSmallIntegerField(default=10)
    status = models.CharField(max_length=20, default='waiting')
    created_at = models.DateTimeField(auto_now_add=True)


class RoomMembership(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='memberships')
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name='memberships')
    connected = models.BooleanField(default=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('room', 'player')


class GameRound(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='rounds')
    round_number = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, default='active')
    winner = models.ForeignKey(Player, null=True, blank=True, on_delete=models.SET_NULL, related_name='won_rounds')
    announcement_position = models.PositiveSmallIntegerField(default=0)
    announcement_sequence = models.JSONField(default=list)
    countdown_ends_at = models.DateTimeField(null=True, blank=True)
    turn_order = models.JSONField(default=list)
    turn_position = models.PositiveSmallIntegerField(null=True, blank=True)
    active_player = models.ForeignKey(
        Player, null=True, blank=True, on_delete=models.SET_NULL, related_name='active_rounds'
    )
    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)


class BingoCard(models.Model):
    round = models.ForeignKey(GameRound, on_delete=models.CASCADE, related_name='cards')
    player = models.ForeignKey(Player, on_delete=models.CASCADE)
    arrangement = models.JSONField()

    class Meta:
        unique_together = ('round', 'player')


class BingoAnnouncement(models.Model):
    round = models.ForeignKey(GameRound, on_delete=models.CASCADE, related_name='announcements')
    number = models.PositiveSmallIntegerField()
    order = models.PositiveSmallIntegerField()
    announced_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('order',)
        constraints = [
            models.UniqueConstraint(fields=('round', 'number'), name='uniq_round_call_number'),
            models.UniqueConstraint(fields=('round', 'order'), name='uniq_round_call_order'),
        ]


class BingoSelection(models.Model):
    round = models.ForeignKey(GameRound, on_delete=models.CASCADE, related_name='selections')
    player = models.ForeignKey(Player, on_delete=models.CASCADE)
    number = models.PositiveSmallIntegerField()
    selected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('round', 'player', 'number')


class CompletedWinningLine(models.Model):
    round = models.ForeignKey(GameRound, on_delete=models.CASCADE, related_name='completed_lines')
    player = models.ForeignKey(Player, on_delete=models.CASCADE)
    line_type = models.CharField(max_length=20)
    line_identifier = models.PositiveSmallIntegerField()
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('round', 'player', 'line_type', 'line_identifier')
