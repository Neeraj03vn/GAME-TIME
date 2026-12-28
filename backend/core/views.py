import hashlib
import secrets
import string
import random
from django.db import transaction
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


def room_snapshot(room, player=None):
    round_obj = room.rounds.order_by('-started_at').first()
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
        announcements = list(round_obj.announcements.values_list('number', flat=True))
        data['round'] = {'id': str(round_obj.id), 'number': round_obj.round_number, 'status': round_obj.status,
                         'winnerId': str(round_obj.winner_id) if round_obj.winner_id else None,
                         'currentNumber': announcements[-1] if announcements else None, 'history': announcements}
        if player:
            card = BingoCard.objects.filter(round=round_obj, player=player).first()
            selections = set(BingoSelection.objects.filter(round=round_obj, player=player).values_list('number', flat=True))
            lines = list(CompletedWinningLine.objects.filter(round=round_obj, player=player).values('line_type', 'line_identifier'))
            data['self'] = {'card': card.arrangement if card else None, 'selections': list(selections),
                            'lines': lines, 'lineCount': len(lines)}
        standings = []
        for m in memberships:
            count = CompletedWinningLine.objects.filter(round=round_obj, player=m.player).count()
            standings.append({'id': str(m.player_id), 'name': m.player.name, 'lineCount': count})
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
    import json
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
    import json
    import json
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
    import json
    player = get_player(request)
    if not player:
        return JsonResponse({'error': 'Invalid or missing player session'}, status=401)
    room = Room.objects.select_related('game', 'host').filter(key=key.upper()).first()
    if not room:
        return JsonResponse({'error': 'Room not found'}, status=404)
    if room.status == 'closed':
        return JsonResponse({'error': 'Room is closed'}, status=400)
    body = json.loads(request.body or '{}')
    player_name = str(body.get('name', '')).strip()[:40]
    if player_name:
        player.name = player_name
        player.save(update_fields=['name', 'last_active'])
    membership = RoomMembership.objects.filter(room=room, player=player).first()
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


def generate_card():
    card = []
    ranges = [(1,15),(16,30),(31,45),(46,60),(61,75)]
    for col, (lo, hi) in enumerate(ranges):
        card.append(random.sample(range(lo, hi+1), 5))
    result = [[None]*5 for _ in range(5)]
    for row in range(5):
        for col in range(5):
            result[row][col] = 'FREE' if row == 2 and col == 2 else card[col][row]
    return result


def create_round(room):
    number = room.rounds.count() + 1
    round_obj = GameRound.objects.create(room=room, round_number=number, status='active')
    sequence = list(range(1,76))
    random.shuffle(sequence)
    round_obj.announcement_sequence = sequence
    round_obj.save(update_fields=['announcement_sequence'])
    room.status = 'playing'
    room.save(update_fields=['status'])
    memberships = room.memberships.filter(left_at=None)
    for membership in memberships:
        BingoCard.objects.create(round=round_obj, player=membership.player, arrangement=generate_card())
    return round_obj, sequence


@csrf_exempt
@require_http_methods(['POST'])
def start_game(request, key):
    player = get_player(request)
    room = Room.objects.filter(key=key.upper()).first()
    if not player or not room:
        return JsonResponse({'error': 'Unauthorized or room not found'}, status=404)
    if room.host_id != player.id:
        return JsonResponse({'error': 'Only the host can start the game'}, status=403)
    connected = room.memberships.filter(left_at=None, connected=True).count()
    if connected < 2:
        return JsonResponse({'error': 'At least two connected players are required'}, status=400)
    if room.status == 'playing':
        return JsonResponse({'error': 'Game already started'}, status=400)
    round_obj, sequence = create_round(room)
    round_obj.announcement_sequence = sequence
    broadcast(room, {'type': 'game_started', 'roundId': str(round_obj.id), 'countdown': 3})
    return JsonResponse(room_snapshot(room, player))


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
    import json
    player = get_player(request)
    room = Room.objects.filter(key=key.upper()).first()
    if not player or not room:
        return JsonResponse({'error': 'Unauthorized or room not found'}, status=404)
    membership = RoomMembership.objects.filter(room=room, player=player, left_at=None).first()
    if not membership:
        return JsonResponse({'error': 'Player is not a member of this room'}, status=403)
    body = json.loads(request.body or '{}')
    round_id = body.get('roundId')
    number = int(body.get('number', 0))
    round_obj = GameRound.objects.filter(id=round_id, room=room, status='active').first()
    if not round_obj:
        return JsonResponse({'error': 'Invalid or inactive round'}, status=400)
    announced = set(BingoAnnouncement.objects.filter(round=round_obj).values_list('number', flat=True))
    card_obj = BingoCard.objects.filter(round=round_obj, player=player).first()
    if number not in announced or not card_obj or number not in [v for row in card_obj.arrangement for v in row if v != 'FREE']:
        return JsonResponse({'error': 'Number is not announced or is not on your card'}, status=400)
    with transaction.atomic():
        existing = BingoSelection.objects.filter(round=round_obj, player=player, number=number).exists()
        if existing:
            return JsonResponse({'error': 'Number already selected'}, status=400)
        BingoSelection.objects.create(round=round_obj, player=player, number=number)
        selections = set(BingoSelection.objects.filter(round=round_obj, player=player).values_list('number', flat=True))
        lines = completed_lines(card_obj.arrangement, selections)
        for (identifier, line_type), cells in lines.items():
            CompletedWinningLine.objects.get_or_create(round=round_obj, player=player,
                                                       line_type=line_type, line_identifier=identifier)
        line_count = CompletedWinningLine.objects.filter(round=round_obj, player=player).count()
        if line_count >= 5 and not round_obj.winner_id:
            round_obj.winner = player
            round_obj.status = 'ended'
            round_obj.ended_at = timezone.now()
            round_obj.save(update_fields=['winner', 'status', 'ended_at'])
            room.status = 'ended'
            room.save(update_fields=['status'])
    broadcast(room, {'type': 'number_selected', 'roundId': str(round_obj.id), 'playerId': str(player.id), 'number': number})
    if round_obj.status == 'ended':
        broadcast(room, {'type': 'winner_declared', 'roundId': str(round_obj.id), 'winnerId': str(player.id), 'winnerName': player.name})
    return JsonResponse(room_snapshot(room, player))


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
    broadcast(room, {'type': 'player_left', 'playerId': str(player.id), 'hostId': str(room.host_id) if room.host_id else None})
    return JsonResponse({'status': 'left'})


@csrf_exempt
@require_http_methods(['POST'])
def rematch(request, key):
    player = get_player(request)
    room = Room.objects.select_related('host').filter(key=key.upper()).first()
    if not player or not room or room.host_id != player.id:
        return JsonResponse({'error': 'Only the host can start a rematch'}, status=403)
    room.status = 'waiting'
    room.save(update_fields=['status'])
    round_obj, sequence = create_round(room)
    broadcast(room, {'type': 'rematch_started', 'roundId': str(round_obj.id), 'countdown': 3})
    return JsonResponse(room_snapshot(room, player))


@csrf_exempt
@require_http_methods(['POST'])
def announce_number(request, key):
    player = get_player(request)
    room = Room.objects.filter(key=key.upper()).first()
    if not player or not room or room.host_id != player.id:
        return JsonResponse({'error': 'Only the host can announce numbers'}, status=403)
    round_obj = room.rounds.filter(status='active').order_by('-started_at').first()
    if not round_obj:
        return JsonResponse({'error': 'There is no active round'}, status=400)
    existing_count = round_obj.announcements.count()
    sequence = round_obj.announcement_sequence or list(range(1, 76))
    if existing_count >= len(sequence):
        return JsonResponse(room_snapshot(room, player))
    number = sequence[existing_count]
    with transaction.atomic():
        announcement, created = BingoAnnouncement.objects.get_or_create(
            round=round_obj, number=number, order=existing_count,
            defaults={'announced_at': timezone.now()}
        )
        if created:
            round_obj.announcement_position = existing_count
            round_obj.save(update_fields=['announcement_position'])
    broadcast(room, {'type': 'number_announced', 'roundId': str(round_obj.id),
                     'number': number, 'history': list(round_obj.announcements.values_list('number', flat=True))})
    return JsonResponse(room_snapshot(room, player))
