import json
import hashlib
import secrets
import string
import random
import uuid
from datetime import timedelta
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from .models import *


def get_player(request):
    token = request.headers.get('X-Player-Token')
    if not token:
        return None
    return Player.objects.filter(session_hash=hashlib.sha256(token.encode()).hexdigest()).first()


def line_cell_indexes(line_type, identifier):
    if line_type == 'row':
        return [identifier * 5 + column for column in range(5)]
    if line_type == 'column':
        return [row * 5 + identifier for row in range(5)]
    if line_type == 'diagonal' and identifier == 0:
        return [index * 5 + index for index in range(5)]
    if line_type == 'diagonal' and identifier == 1:
        return [index * 5 + (4 - index) for index in range(5)]
    return []


def room_snapshot(room, player=None):
    round_obj = room.rounds.select_related('active_player').order_by('-round_number', '-started_at').first()
    memberships = list(room.memberships.select_related('player').filter(left_at=None))
    players = [{
        'id': str(m.player_id), 'name': m.player.name, 'host': room.host_id == m.player_id,
        'connected': m.connected,
    } for m in memberships]
    data = {
        'room': {'id': str(room.id), 'name': room.name, 'key': room.key, 'game': room.game.game_type,
                 'status': room.status, 'maxPlayers': room.max_players, 'hostId': str(room.host_id) if room.host_id else None},
        'players': players,
    }
    if round_obj:
        announcements = list(round_obj.announcements.order_by('order').values_list('number', flat=True))
        winner_line = None
        winner_name = None
        winner_points = 0
        if round_obj.winner_id:
            winner_name = round_obj.winner.name
            winner_points = CompletedWinningLine.objects.filter(
                round=round_obj, player_id=round_obj.winner_id
            ).count()
            completed_line = CompletedWinningLine.objects.filter(
                round=round_obj, player_id=round_obj.winner_id
            ).order_by('id').first()
            winner_card = BingoCard.objects.filter(
                round=round_obj, player_id=round_obj.winner_id
            ).first()
            if completed_line and winner_card:
                cells = line_cell_indexes(completed_line.line_type, completed_line.line_identifier)
                flat_card = [value for row in winner_card.arrangement for value in row]
                winner_line = {
                    'line_type': completed_line.line_type,
                    'line_identifier': completed_line.line_identifier,
                    'numbers': [flat_card[index] for index in cells],
                }
        data['round'] = {
            'id': str(round_obj.id),
            'number': round_obj.round_number,
            'status': round_obj.status,
            'winnerId': str(round_obj.winner_id) if round_obj.winner_id else None,
            'winnerName': winner_name,
            'winnerLineCount': winner_points,
            'winnerPoints': winner_points,
            'winningLine': winner_line,
            'currentNumber': announcements[-1] if announcements else None,
            'history': announcements,
            'activePlayerId': str(round_obj.active_player_id) if round_obj.active_player_id else None,
            'activePlayerName': round_obj.active_player.name if round_obj.active_player_id else None,
            'turnPosition': round_obj.turn_position,
            'countdownEndsAt': int(round_obj.countdown_ends_at.timestamp() * 1000)
                if round_obj.countdown_ends_at else None,
            'serverNow': int(timezone.now().timestamp() * 1000)
                if round_obj.status == 'countdown' else None,
        }
        if player:
            card = BingoCard.objects.filter(round=round_obj, player=player).first()
            selections = set(BingoSelection.objects.filter(round=round_obj, player=player).values_list('number', flat=True))
            lines = list(CompletedWinningLine.objects.filter(round=round_obj, player=player).values('line_type', 'line_identifier'))
            data['self'] = {'id': str(player.id), 'card': card.arrangement if card else None, 'selections': list(selections),
                            'lines': lines, 'lineCount': len(lines), 'points': len(lines)}
        standings = []
        for m in memberships:
            count = CompletedWinningLine.objects.filter(round=round_obj, player=m.player).count()
            standings.append({
                'id': str(m.player_id),
                'name': m.player.name,
                'lineCount': count,
                'points': count,
            })
        data['standings'] = standings
    return data


def broadcast(room, event):
    async_to_sync(get_channel_layer().group_send)(f'room_{room.key}', {'type': 'room_event', 'event': event})


@require_http_methods(['GET'])
def health(request):
    return JsonResponse({'status': 'ok', 'database': 'connected'})


@csrf_exempt
@require_http_methods(['POST'])
def create_session(request):
    body = json.loads(request.body or '{}')
    name = str(body.get('name', 'Guest')).strip()[:40] or 'Guest'
    token = secrets.token_urlsafe(32)
    player = Player.objects.create(name=name, session_hash=hashlib.sha256(token.encode()).hexdigest())
    return JsonResponse({'token': token, 'player': {'id': str(player.id), 'name': player.name}})


def room_key():
    return ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def rooms(request):
    if request.method == 'GET':
        search = request.GET.get('search', '').strip()
        qs = Room.objects.select_related('game', 'host').filter(status='waiting')
        if search:
            qs = qs.filter(name__icontains=search)
        return JsonResponse({'rooms': [{'name': r.name, 'key': r.key, 'game': r.game.game_type,
                                        'players': r.memberships.filter(left_at=None).count(), 'maxPlayers': r.max_players} for r in qs[:20]]})
    player = get_player(request)
    if not player:
        return JsonResponse({'error': 'Invalid or missing player session'}, status=401)
    body = json.loads(request.body or '{}')
    name = str(body.get('name', '')).strip()[:60]
    max_players = int(body.get('maxPlayers', 10))
    host_name = str(body.get('hostName', '')).strip()[:40]
    if host_name:
        player.name = host_name
        player.save(update_fields=['name', 'last_active'])
    if not name or not 2 <= max_players <= 10:
        return JsonResponse({'error': 'Room name and player count (2-10) are required'}, status=400)
    game, _ = Game.objects.get_or_create(game_type='bingo', defaults={'name': 'BINGO', 'active': True})
    room = Room.objects.create(name=name, key=room_key(), game=game, host=player, max_players=max_players)
    RoomMembership.objects.create(room=room, player=player)
    broadcast(room, {'type': 'player_joined', 'player': {'id': str(player.id), 'name': player.name}})
    return JsonResponse({'room': room_snapshot(room, player), 'token': request.headers.get('X-Player-Token')})


@csrf_exempt
@require_http_methods(['GET'])
def room_detail(request, key):
    room = Room.objects.select_related('game', 'host').filter(key=key.upper()).first()
    if not room:
        return JsonResponse({'error': 'Room not found'}, status=404)
    player = get_player(request)
    return JsonResponse(room_snapshot(room, player))


@csrf_exempt
@require_http_methods(['POST'])
def join_room(request, key):
    player = get_player(request)
    if not player:
        return JsonResponse({'error': 'Invalid or missing player session'}, status=401)
    room = Room.objects.select_related('game', 'host').filter(key=key.upper()).first()
    if not room:
        return JsonResponse({'error': 'Room not found'}, status=404)
    if room.status == 'closed':
        return JsonResponse({'error': 'Room is closed'}, status=400)
    membership = RoomMembership.objects.filter(room=room, player=player).first()
    if room.status != 'waiting' and not membership:
        return JsonResponse({'error': 'The game has already started'}, status=400)
    body = json.loads(request.body or '{}')
    player_name = str(body.get('name', '')).strip()[:40]
    if player_name:
        player.name = player_name
        player.save(update_fields=['name', 'last_active'])
    if not membership:
        active_count = room.memberships.filter(left_at=None).count()
        if active_count >= room.max_players:
            return JsonResponse({'error': 'Room is full'}, status=400)
        membership = RoomMembership.objects.create(room=room, player=player)
    membership.connected = True
    membership.left_at = None
    membership.save()
    broadcast(room, {'type': 'player_reconnected' if membership.joined_at else 'player_joined', 'player': {'id': str(player.id), 'name': player.name}})
    return JsonResponse(room_snapshot(room, player))


def generate_card(used_arrangements=None):
    used_arrangements = used_arrangements if used_arrangements is not None else set()
    while True:
        numbers = list(range(1, 26))
        random.shuffle(numbers)
        arrangement = tuple(numbers)
        if arrangement not in used_arrangements:
            used_arrangements.add(arrangement)
            return [numbers[index:index + 5] for index in range(0, 25, 5)]


def _connected_turn_members(room):
    return {
        str(membership.player_id): membership
        for membership in room.memberships.filter(left_at=None, connected=True).select_related('player')
    }


def _choose_next_connected_player(round_obj, room):
    turn_order = round_obj.turn_order
    update_fields = ['active_player']
    if not turn_order:
        turn_order = [
            str(player_id)
            for player_id in room.memberships.filter(left_at=None)
            .order_by('joined_at', 'player_id')
            .values_list('player_id', flat=True)
        ]
        round_obj.turn_order = turn_order
        update_fields.append('turn_order')
    connected = _connected_turn_members(room)
    if not turn_order or not connected:
        round_obj.active_player = None
        round_obj.save(update_fields=update_fields)
        return None

    if round_obj.turn_position is None:
        eligible_positions = [
            index for index, player_id in enumerate(turn_order)
            if player_id in connected
        ]
        if not eligible_positions:
            round_obj.active_player = None
            round_obj.save(update_fields=update_fields)
            return None
        next_position = random.choice(eligible_positions)
    else:
        next_position = next(
            (
                (round_obj.turn_position + offset) % len(turn_order)
                for offset in range(1, len(turn_order) + 1)
                if turn_order[(round_obj.turn_position + offset) % len(turn_order)] in connected
            ),
            None,
        )
    if next_position is None:
        round_obj.active_player = None
        round_obj.save(update_fields=update_fields)
        return None

    membership = connected[turn_order[next_position]]
    round_obj.active_player = membership.player
    round_obj.turn_position = next_position
    round_obj.save(update_fields=update_fields + ['turn_position'])
    return membership.player


def _turn_payload(round_obj, event_type):
    return {
        'type': event_type,
        'roundId': str(round_obj.id),
        'roundStatus': round_obj.status,
        'activePlayerId': str(round_obj.active_player_id) if round_obj.active_player_id else None,
        'activePlayerName': round_obj.active_player.name if round_obj.active_player_id else None,
        'turnPosition': round_obj.turn_position,
    }


def _countdown_payload(round_obj):
    return {
        'type': 'countdown_started',
        'roundId': str(round_obj.id),
        'countdownEndsAt': int(round_obj.countdown_ends_at.timestamp() * 1000),
        'serverNow': int(timezone.now().timestamp() * 1000),
    }


def create_round(room):
    number = room.rounds.count() + 1
    round_obj = GameRound.objects.create(
        room=room,
        round_number=number,
        status='countdown',
        countdown_ends_at=timezone.now() + timedelta(seconds=3),
    )
    room.status = 'playing'
    room.save(update_fields=['status'])
    memberships = room.memberships.filter(left_at=None).order_by('joined_at', 'player_id')
    round_obj.turn_order = [str(membership.player_id) for membership in memberships]
    round_obj.save(update_fields=['turn_order'])
    used_arrangements = set()
    for membership in memberships:
        BingoCard.objects.create(
            round=round_obj,
            player=membership.player,
            arrangement=generate_card(used_arrangements),
        )
    return round_obj


@csrf_exempt
@require_http_methods(['POST'])
def start_game(request, key):
    player = get_player(request)
    room = Room.objects.filter(key=key.upper()).first()
    if not player or not room:
        return JsonResponse({'error': 'Unauthorized or room not found'}, status=404)
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room.pk)
        if room.host_id != player.id:
            return JsonResponse({'error': 'Only the host can start the game'}, status=403)
        if room.status != 'waiting':
            return JsonResponse({'error': 'Game already started'}, status=400)
        connected = room.memberships.filter(left_at=None, connected=True).count()
        if connected < 2:
            return JsonResponse({'error': 'At least two connected players are required'}, status=400)
        round_obj = create_round(room)
    broadcast(room, _countdown_payload(round_obj))
    return JsonResponse(room_snapshot(room, player))


@csrf_exempt
@require_http_methods(['POST'])
def begin_game(request, key):
    player = get_player(request)
    if not player:
        return JsonResponse({'error': 'Invalid or missing player session'}, status=401)
    try:
        body = json.loads(request.body or '{}')
        round_id = uuid.UUID(str(body.get('roundId')))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError, AttributeError):
        return JsonResponse({'error': 'Invalid round'}, status=400)
    if not RoomMembership.objects.filter(
        room__key=key.upper(), player=player, left_at=None
    ).exists():
        return JsonResponse({'error': 'Player is not a member of this room'}, status=403)
    event = advance_countdown(key, round_id)
    if event is None:
        return JsonResponse({'error': 'There is no round to start'}, status=400)
    return JsonResponse(event)


def advance_countdown(room_key_value, round_id):
    with transaction.atomic():
        room = Room.objects.select_for_update().filter(key=room_key_value.upper()).first()
        if not room:
            return None
        round_obj = GameRound.objects.select_for_update().filter(
            room=room, id=round_id
        ).first()
        if not round_obj:
            return None
        if round_obj.status == 'countdown':
            if not round_obj.countdown_ends_at or timezone.now() < round_obj.countdown_ends_at:
                return {'type': 'countdown_wait'}
            round_obj.status = 'active'
            round_obj.save(update_fields=['status'])
            _choose_next_connected_player(round_obj, room)
            event = _turn_payload(round_obj, 'countdown_completed')
            should_broadcast = True
        elif round_obj.status == 'active':
            return _turn_payload(round_obj, 'turn_changed')
        else:
            return None
    if should_broadcast:
        broadcast(room, event)
    return event


def completed_lines(card, selections):
    lines = {}
    for row in range(5):
        values = [card[row][col] for col in range(5)]
        if all(v == 'FREE' or v in selections for v in values):
            lines[(row, 'row')] = [row*5+c for c in range(5)]
    for col in range(5):
        values = [card[row][col] for row in range(5)]
        if all(v == 'FREE' or v in selections for v in values):
            lines[(col, 'column')] = [r*5+col for r in range(5)]
    if all(card[i][i] == 'FREE' or card[i][i] in selections for i in range(5)):
        lines[(0, 'diagonal')] = [i*5+i for i in range(5)]
    if all(card[i][4-i] == 'FREE' or card[i][4-i] in selections for i in range(5)):
        lines[(1, 'diagonal')] = [i*5+(4-i) for i in range(5)]
    return lines


@csrf_exempt
@require_http_methods(['POST'])
def select_number(request, key):
    player = get_player(request)
    room = Room.objects.filter(key=key.upper()).first()
    if not player or not room:
        return JsonResponse({'error': 'Unauthorized or room not found'}, status=404)
    membership = RoomMembership.objects.filter(room=room, player=player, left_at=None).first()
    if not membership:
        return JsonResponse({'error': 'Player is not a member of this room'}, status=403)
    try:
        body = json.loads(request.body or '{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Request body must be valid JSON'}, status=400)
    number = body.get('number')
    if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= 25:
        return JsonResponse({'error': 'Choose a number from 1 to 25'}, status=400)
    expected_order = body.get('expectedOrder')
    if isinstance(expected_order, bool) or not isinstance(expected_order, int) or expected_order < 0:
        return JsonResponse({'error': 'Invalid announcement order'}, status=400)
    try:
        round_id = uuid.UUID(str(body.get('roundId')))
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({'error': 'Invalid round'}, status=400)

    winner_event = None
    try:
        with transaction.atomic():
            room = Room.objects.select_for_update().filter(pk=room.pk).first()
            if not room or room.status != 'playing':
                return JsonResponse({'error': 'This game is not accepting numbers'}, status=400)
            memberships = list(
                room.memberships.filter(left_at=None)
                .select_related('player')
                .order_by('joined_at', 'player_id')
            )
            if not any(member.player_id == player.id for member in memberships):
                return JsonResponse({'error': 'Player is not a member of this room'}, status=403)
            connected_member = next(member for member in memberships if member.player_id == player.id)
            if not connected_member.connected:
                return JsonResponse({'error': 'Reconnect before calling a number'}, status=403)
            round_obj = GameRound.objects.select_for_update().filter(
                id=round_id, room=room, status='active'
            ).first()
            if not round_obj or round_obj.winner_id:
                return JsonResponse({'error': 'This round is no longer active'}, status=400)
            if round_obj.active_player_id != player.id:
                return JsonResponse({'error': 'It is not your turn to call a number'}, status=403)

            cards = {
                card.player_id: card
                for card in BingoCard.objects.filter(round=round_obj, player_id__in=[
                    member.player_id for member in memberships
                ])
            }
            if len(cards) != len(memberships) or player.id not in cards:
                return JsonResponse({'error': 'A player board is missing'}, status=409)
            player_numbers = {
                value for row in cards[player.id].arrangement for value in row
            }
            if number not in player_numbers:
                return JsonResponse({'error': 'That number is not on your board'}, status=400)

            announced = list(round_obj.announcements.order_by('order').values_list('number', flat=True))
            if number in announced:
                return JsonResponse({'error': 'That number has already been announced'}, status=409)
            if expected_order != len(announced):
                return JsonResponse(
                    {'error': 'Another player called a number. The board has been updated; try again.'},
                    status=409,
                )
            announcement = BingoAnnouncement.objects.create(
                round=round_obj,
                number=number,
                order=len(announced),
            )
            announced.append(announcement.number)
            round_obj.announcement_position = len(announced)
            round_obj.save(update_fields=['announcement_position'])

            BingoSelection.objects.bulk_create(
                [
                    BingoSelection(round=round_obj, player=member.player, number=number)
                    for member in memberships
                ],
                ignore_conflicts=True,
            )

            announced_set = set(announced)
            winner_candidate = None
            line_records = []
            player_progress = []
            for member in memberships:
                card = cards[member.player_id]
                completed = completed_lines(card.arrangement, announced_set)
                line_records.extend(
                    CompletedWinningLine(
                        round=round_obj,
                        player=member.player,
                        line_type=line_type,
                        line_identifier=identifier,
                    )
                    for identifier, line_type in completed
                )
                player_progress.append({
                    'id': str(member.player_id),
                    'lineCount': len(completed),
                    'points': len(completed),
                    'lines': [
                        {'line_type': line_type, 'line_identifier': identifier}
                        for identifier, line_type in completed
                    ],
                })
                if winner_candidate is None and len(completed) >= 5:
                    (identifier, line_type), cells = next(iter(completed.items()))
                    winner_candidate = (member, line_type, identifier, cells, len(completed))

            CompletedWinningLine.objects.bulk_create(line_records, ignore_conflicts=True)

            if winner_candidate:
                winning_member, line_type, identifier, cells, line_count = winner_candidate
                round_obj.winner = winning_member.player
                round_obj.status = 'ended'
                round_obj.ended_at = timezone.now()
                round_obj.save(update_fields=['winner', 'status', 'ended_at'])
                room.status = 'ended'
                room.save(update_fields=['status'])
                flat_card = [
                    value for row in cards[winning_member.player_id].arrangement for value in row
                ]
                winner_event = {
                    'winnerId': str(winning_member.player_id),
                    'winnerName': winning_member.player.name,
                    'winnerLineCount': line_count,
                    'winnerPoints': line_count,
                    'winningLine': {
                        'line_type': line_type,
                        'line_identifier': identifier,
                        'numbers': [flat_card[index] for index in cells],
                    },
                }
                round_obj.active_player = None
                round_obj.save(update_fields=['active_player'])
            else:
                _choose_next_connected_player(round_obj, room)
    except IntegrityError:
        return JsonResponse(
            {'error': 'Another player called a number at the same time. Refresh and try again.'},
            status=409,
        )

    event = {
        'type': 'number_announced',
        'roundId': str(round_obj.id),
        'number': number,
        'history': announced,
        'players': player_progress,
        'roundStatus': round_obj.status,
        'activePlayerId': str(round_obj.active_player_id) if round_obj.active_player_id else None,
        'activePlayerName': round_obj.active_player.name if round_obj.active_player_id else None,
        'turnPosition': round_obj.turn_position,
    }
    if winner_event:
        event.update(winner_event)
    broadcast(room, event)
    return JsonResponse(event)


def handle_player_disconnect(room_key_value, player_id):
    event = None
    with transaction.atomic():
        room = Room.objects.select_for_update().filter(key=room_key_value.upper()).first()
        if not room:
            return
        round_obj = GameRound.objects.select_for_update().filter(
            room=room, status='active'
        ).order_by('-round_number', '-started_at').first()
        if not round_obj or round_obj.active_player_id != player_id:
            return
        active_player = _choose_next_connected_player(round_obj, room)
        event = _turn_payload(
            round_obj,
            'turn_changed' if active_player else 'waiting_for_players',
        )
    broadcast(room, event)


def handle_player_reconnect(room_key_value):
    event = None
    with transaction.atomic():
        room = Room.objects.select_for_update().filter(key=room_key_value.upper()).first()
        if not room:
            return
        round_obj = GameRound.objects.select_for_update().filter(
            room=room, status='active'
        ).order_by('-round_number', '-started_at').first()
        if not round_obj or round_obj.active_player_id:
            return
        active_player = _choose_next_connected_player(round_obj, room)
        if active_player:
            event = _turn_payload(round_obj, 'turn_changed')
    if event:
        broadcast(room, event)


@csrf_exempt
@require_http_methods(['POST'])
def leave_room(request, key):
    player = get_player(request)
    room = Room.objects.filter(key=key.upper()).first()
    if not player or not room:
        return JsonResponse({'error': 'Unauthorized or room not found'}, status=404)
    membership = RoomMembership.objects.filter(room=room, player=player).first()
    if membership:
        membership.connected = False
        membership.left_at = timezone.now()
        membership.save(update_fields=['connected', 'left_at'])
    if room.host_id == player.id:
        replacement = room.memberships.filter(left_at=None, connected=True).exclude(player=player).select_related('player').first()
        room.host = replacement.player if replacement else None
        if not room.host_id:
            room.status = 'closed'
        room.save(update_fields=['host', 'status'])
    handle_player_disconnect(room.key, player.id)
    broadcast(room, {'type': 'player_left', 'playerId': str(player.id), 'hostId': str(room.host_id) if room.host_id else None})
    return JsonResponse({'status': 'left'})


@csrf_exempt
@require_http_methods(['POST'])
def rematch(request, key):
    player = get_player(request)
    room = Room.objects.filter(key=key.upper()).first()
    if not player or not room:
        return JsonResponse({'error': 'Only the host can start a rematch'}, status=403)
    with transaction.atomic():
        room = Room.objects.select_for_update().get(pk=room.pk)
        if room.host_id != player.id:
            return JsonResponse({'error': 'Only the host can start a rematch'}, status=403)
        room.status = 'waiting'
        room.save(update_fields=['status'])
        round_obj = create_round(room)
    broadcast(room, _countdown_payload(round_obj))
    return JsonResponse(room_snapshot(room, player))
