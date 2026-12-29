import hashlib
import json
from unittest.mock import patch

from django.test import TestCase

from .models import (
    BingoAnnouncement,
    BingoCard,
    BingoSelection,
    Game,
    GameRound,
    Player,
    Room,
    RoomMembership,
)
from .views import completed_lines, generate_card


class HealthCheckTests(TestCase):
    def test_root_path_returns_healthy_status(self):
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')


class BingoEngineTests(TestCase):
    def test_each_board_contains_all_numbers_once_and_arrangements_differ(self):
        used_arrangements = set()
        cards = [generate_card(used_arrangements) for _ in range(2)]

        for card in cards:
            self.assertEqual(len(card), 5)
            numbers = [number for row in card for number in row]
            self.assertEqual(len(numbers), 25)
            self.assertEqual(sorted(numbers), list(range(1, 26)))
        self.assertNotEqual(cards[0], cards[1])

    def test_completed_lines_finds_rows_columns_and_both_diagonals(self):
        card = [list(range(start, start + 5)) for start in range(1, 26, 5)]

        self.assertIn((0, 'row'), completed_lines(card, set(range(1, 6))))
        self.assertIn((0, 'column'), completed_lines(card, {1, 6, 11, 16, 21}))
        self.assertIn((0, 'diagonal'), completed_lines(card, {1, 7, 13, 19, 25}))
        self.assertIn((1, 'diagonal'), completed_lines(card, {5, 9, 13, 17, 21}))


class ManualNumberCallingTests(TestCase):
    def setUp(self):
        self.token_a = 'player-a-session'
        self.token_b = 'player-b-session'
        self.player_a = self.create_player('Player A', self.token_a)
        self.player_b = self.create_player('Player B', self.token_b)
        game = Game.objects.create(name='BINGO', game_type='bingo')
        self.room = Room.objects.create(
            name='Manual Bingo',
            key='TESTBINGO',
            game=game,
            host=self.player_a,
            max_players=4,
        )
        RoomMembership.objects.create(room=self.room, player=self.player_a, connected=True)
        RoomMembership.objects.create(room=self.room, player=self.player_b, connected=True)

    @staticmethod
    def create_player(name, token):
        return Player.objects.create(
            name=name,
            session_hash=hashlib.sha256(token.encode()).hexdigest(),
        )

    def create_active_round(self):
        self.room.status = 'playing'
        self.room.save(update_fields=['status'])
        round_obj = GameRound.objects.create(room=self.room, round_number=1, status='active')
        card_a = [list(range(start, start + 5)) for start in range(1, 26, 5)]
        card_b = [
            [1, 6, 7, 8, 9],
            [10, 2, 11, 12, 13],
            [14, 15, 16, 3, 17],
            [18, 19, 4, 20, 21],
            [22, 23, 24, 25, 5],
        ]
        BingoCard.objects.create(round=round_obj, player=self.player_a, arrangement=card_a)
        BingoCard.objects.create(round=round_obj, player=self.player_b, arrangement=card_b)
        return round_obj

    def call_number(self, token, round_obj, number, expected_order):
        return self.client.post(
            f'/api/rooms/{self.room.key}/select/',
            data=json.dumps({
                'roundId': str(round_obj.id),
                'number': number,
                'expectedOrder': expected_order,
            }),
            content_type='application/json',
            HTTP_X_PLAYER_TOKEN=token,
        )

    def test_start_creates_distinct_complete_boards_without_auto_calls(self):
        response = self.client.post(
            f'/api/rooms/{self.room.key}/start/',
            HTTP_X_PLAYER_TOKEN=self.token_a,
        )

        self.assertEqual(response.status_code, 200)
        round_obj = GameRound.objects.get(room=self.room)
        cards = list(BingoCard.objects.filter(round=round_obj))
        arrangements = [card.arrangement for card in cards]
        self.assertEqual(len(cards), 2)
        for card in arrangements:
            numbers = [number for row in card for number in row]
            self.assertEqual(sorted(numbers), list(range(1, 26)))
        self.assertNotEqual(arrangements[0], arrangements[1])
        self.assertEqual(list(round_obj.announcements.all()), [])
        self.assertEqual(round_obj.announcement_sequence, [])
        self.assertEqual(response.json()['round']['history'], [])

    def test_calls_are_global_ordered_and_reject_duplicates_or_stale_orders(self):
        round_obj = self.create_active_round()

        self.assertEqual(self.call_number(self.token_a, round_obj, 0, 0).status_code, 400)
        self.assertEqual(self.call_number(self.token_a, round_obj, 26, 0).status_code, 400)
        self.assertEqual(self.call_number(self.token_a, round_obj, '12', 0).status_code, 400)
        self.assertEqual(BingoAnnouncement.objects.filter(round=round_obj).count(), 0)

        first = self.call_number(self.token_b, round_obj, 12, 0)
        self.assertEqual(first.status_code, 200)
        stale_call = self.call_number(self.token_a, round_obj, 7, 0)
        self.assertEqual(stale_call.status_code, 409)
        duplicate = self.call_number(self.token_a, round_obj, 12, 1)
        self.assertEqual(duplicate.status_code, 409)

        second = self.call_number(self.token_a, round_obj, 7, 1)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(list(round_obj.announcements.values_list('number', flat=True)), [12, 7])
        for player in (self.player_a, self.player_b):
            marked = set(BingoSelection.objects.filter(
                round=round_obj, player=player
            ).values_list('number', flat=True))
            self.assertEqual(marked, {12, 7})

    def test_first_completed_line_ends_game_and_is_broadcast_for_every_player(self):
        round_obj = self.create_active_round()
        for expected_order, number in enumerate(range(1, 5)):
            token = self.token_a if expected_order % 2 == 0 else self.token_b
            response = self.call_number(token, round_obj, number, expected_order)
            self.assertEqual(response.status_code, 200)

        with patch('core.views.broadcast') as broadcast_mock:
            response = self.call_number(self.token_b, round_obj, 5, 4)

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['round']['status'], 'ended')
        self.assertEqual(payload['round']['winnerId'], str(self.player_a.id))
        self.assertEqual(payload['round']['winnerName'], 'Player A')
        self.assertEqual(payload['round']['winningLine'], {
            'line_type': 'row',
            'line_identifier': 0,
            'numbers': [1, 2, 3, 4, 5],
        })
        self.assertEqual(round_obj.__class__.objects.get(pk=round_obj.pk).winner_id, self.player_a.id)

        events = [call.args[1] for call in broadcast_mock.call_args_list]
        self.assertEqual(events[0]['type'], 'number_announced')
        self.assertEqual(events[0]['history'], [1, 2, 3, 4, 5])
        self.assertEqual(events[1]['type'], 'winner_declared')
        self.assertEqual(events[1]['winnerName'], 'Player A')

        player_b_view = self.client.get(
            f'/api/rooms/{self.room.key}/',
            HTTP_X_PLAYER_TOKEN=self.token_b,
        ).json()
        self.assertEqual(player_b_view['round']['winningLine'], payload['round']['winningLine'])
        self.assertEqual(set(player_b_view['self']['selections']), {1, 2, 3, 4, 5})

        after_win = self.call_number(self.token_a, round_obj, 6, 5)
        self.assertEqual(after_win.status_code, 400)
        self.assertEqual(BingoAnnouncement.objects.filter(round=round_obj).count(), 5)
