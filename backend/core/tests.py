import hashlib
import json
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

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
from .views import (
    completed_lines,
    generate_card,
    handle_player_disconnect,
    handle_player_reconnect,
)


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
        membership_a = RoomMembership.objects.create(room=self.room, player=self.player_a, connected=True)
        RoomMembership.objects.create(room=self.room, player=self.player_b, connected=True)
        membership_a.joined_at = timezone.now() - timedelta(seconds=10)
        membership_a.save(update_fields=['joined_at'])

    @staticmethod
    def create_player(name, token):
        return Player.objects.create(
            name=name,
            session_hash=hashlib.sha256(token.encode()).hexdigest(),
        )

    def create_active_round(self):
        self.room.status = 'playing'
        self.room.save(update_fields=['status'])
        round_obj = GameRound.objects.create(
            room=self.room,
            round_number=1,
            status='active',
            turn_order=[str(self.player_a.id), str(self.player_b.id)],
            turn_position=0,
            active_player=self.player_a,
        )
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

    def test_start_countdown_is_authoritative_and_selects_one_random_first_player(self):
        with patch('core.views.broadcast'):
            response = self.client.post(
                f'/api/rooms/{self.room.key}/start/',
                HTTP_X_PLAYER_TOKEN=self.token_a,
            )

        self.assertEqual(response.status_code, 200)
        round_obj = GameRound.objects.get(room=self.room)
        self.assertEqual(round_obj.status, 'countdown')
        self.assertIsNotNone(round_obj.countdown_ends_at)
        self.assertIsNone(round_obj.active_player_id)
        self.assertEqual(self.call_number(self.token_a, round_obj, 1, 0).status_code, 400)

        begin_url = f'/api/rooms/{self.room.key}/begin/'
        begin_payload = json.dumps({'roundId': str(round_obj.id)})
        early = self.client.post(
            begin_url,
            data=begin_payload,
            content_type='application/json',
            HTTP_X_PLAYER_TOKEN=self.token_a,
        )
        self.assertEqual(early.status_code, 200)
        self.assertEqual(early.json()['type'], 'countdown_wait')

        round_obj.countdown_ends_at = timezone.now() - timedelta(seconds=1)
        round_obj.save(update_fields=['countdown_ends_at'])
        with patch('core.views.random.choice', return_value=1), patch('core.views.broadcast') as broadcast_mock:
            completed = self.client.post(
                begin_url,
                data=begin_payload,
                content_type='application/json',
                HTTP_X_PLAYER_TOKEN=self.token_a,
            )
            duplicate_begin = self.client.post(
                begin_url,
                data=begin_payload,
                content_type='application/json',
                HTTP_X_PLAYER_TOKEN=self.token_b,
            )

        self.assertEqual(completed.status_code, 200)
        self.assertEqual(completed.json()['type'], 'countdown_completed')
        self.assertEqual(completed.json()['activePlayerId'], str(self.player_b.id))
        self.assertEqual(duplicate_begin.json()['activePlayerId'], str(self.player_b.id))
        self.assertEqual(round_obj.__class__.objects.get(pk=round_obj.pk).active_player_id, self.player_b.id)
        self.assertEqual(broadcast_mock.call_count, 1)

    def test_turns_are_circular_skip_disconnected_players_and_restore_reconnected_boards(self):
        round_obj = self.create_active_round()
        player_c = self.create_player('Player C', 'player-c-session')
        membership_c = RoomMembership.objects.create(
            room=self.room, player=player_c, connected=True
        )
        round_obj.turn_order = [
            str(self.player_a.id), str(self.player_b.id), str(player_c.id),
        ]
        round_obj.save(update_fields=['turn_order'])
        card_c = generate_card()
        BingoCard.objects.create(round=round_obj, player=player_c, arrangement=card_c)

        membership_b = RoomMembership.objects.get(room=self.room, player=self.player_b)
        membership_b.connected = False
        membership_b.save(update_fields=['connected'])
        first = self.call_number(self.token_a, round_obj, 1, 0)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['activePlayerId'], str(player_c.id))

        second = self.call_number('player-c-session', round_obj, 2, 1)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()['activePlayerId'], str(self.player_a.id))

        membership_a = RoomMembership.objects.get(room=self.room, player=self.player_a)
        membership_a.connected = False
        membership_a.save(update_fields=['connected'])
        handle_player_disconnect(self.room.key, self.player_a.id)
        round_obj.refresh_from_db()
        self.assertEqual(round_obj.active_player_id, player_c.id)

        saved_card_b = BingoCard.objects.get(round=round_obj, player=self.player_b).arrangement
        membership_b.connected = True
        membership_b.save(update_fields=['connected'])
        handle_player_reconnect(self.room.key)
        round_obj.refresh_from_db()
        self.assertEqual(round_obj.active_player_id, player_c.id)
        reconnected_snapshot = self.client.get(
            f'/api/rooms/{self.room.key}/',
            HTTP_X_PLAYER_TOKEN=self.token_b,
        ).json()
        self.assertEqual(reconnected_snapshot['self']['card'], saved_card_b)

        third = self.call_number('player-c-session', round_obj, 3, 2)
        self.assertEqual(third.status_code, 200)
        self.assertEqual(third.json()['activePlayerId'], str(self.player_b.id))
        self.assertEqual(membership_c.connected, True)

    def test_existing_active_round_recovers_turn_order_without_resetting_boards(self):
        round_obj = self.create_active_round()
        saved_cards = {
            str(card.player_id): card.arrangement
            for card in BingoCard.objects.filter(round=round_obj)
        }
        round_obj.turn_order = []
        round_obj.turn_position = None
        round_obj.active_player = None
        round_obj.save(update_fields=['turn_order', 'turn_position', 'active_player'])

        with patch('core.views.random.choice', return_value=1), patch('core.views.broadcast'):
            handle_player_reconnect(self.room.key)

        round_obj.refresh_from_db()
        self.assertEqual(
            round_obj.turn_order,
            [str(self.player_a.id), str(self.player_b.id)],
        )
        self.assertEqual(round_obj.active_player_id, self.player_b.id)
        self.assertEqual({
            str(card.player_id): card.arrangement
            for card in BingoCard.objects.filter(round=round_obj)
        }, saved_cards)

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

        wrong_turn = self.call_number(self.token_b, round_obj, 12, 0)
        self.assertEqual(wrong_turn.status_code, 403)

        first = self.call_number(self.token_a, round_obj, 12, 0)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['activePlayerId'], str(self.player_b.id))
        stale_call = self.call_number(self.token_b, round_obj, 7, 0)
        self.assertEqual(stale_call.status_code, 409)
        duplicate = self.call_number(self.token_b, round_obj, 12, 1)
        self.assertEqual(duplicate.status_code, 409)

        second = self.call_number(self.token_b, round_obj, 7, 1)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()['activePlayerId'], str(self.player_a.id))
        self.assertEqual(list(round_obj.announcements.values_list('number', flat=True)), [12, 7])
        for player in (self.player_a, self.player_b):
            marked = set(BingoSelection.objects.filter(
                round=round_obj, player=player
            ).values_list('number', flat=True))
            self.assertEqual(marked, {12, 7})

    def test_completed_line_awards_one_point_and_syncs_scores(self):
        round_obj = self.create_active_round()
        for expected_order, number in enumerate(range(1, 6)):
            token = self.token_a if expected_order % 2 == 0 else self.token_b
            response = self.call_number(token, round_obj, number, expected_order)
            self.assertEqual(response.status_code, 200)

        payload = response.json()
        self.assertNotIn('winnerId', payload)
        player_a_progress = next(
            progress for progress in payload['players']
            if progress['id'] == str(self.player_a.id)
        )
        player_b_progress = next(
            progress for progress in payload['players']
            if progress['id'] == str(self.player_b.id)
        )
        self.assertEqual(player_a_progress['lineCount'], 1)
        self.assertEqual(player_a_progress['points'], 1)
        self.assertEqual(player_b_progress['points'], 0)

        snapshot = self.client.get(
            f'/api/rooms/{self.room.key}/',
            HTTP_X_PLAYER_TOKEN=self.token_a,
        ).json()
        player_a_standing = next(
            standing for standing in snapshot['standings']
            if standing['id'] == str(self.player_a.id)
        )
        self.assertEqual(snapshot['self']['points'], 1)
        self.assertEqual(player_a_standing['points'], 1)

        duplicate = self.call_number(self.token_b, round_obj, 5, 5)
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(
            round_obj.completed_lines.filter(player=self.player_a).count(),
            1,
        )

    def test_five_completed_lines_end_game_and_broadcast_progress_for_every_player(self):
        round_obj = self.create_active_round()
        for expected_order, number in enumerate(range(1, 21)):
            token = self.token_a if expected_order % 2 == 0 else self.token_b
            response = self.call_number(token, round_obj, number, expected_order)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('winnerId', response.json())

        with patch('core.views.broadcast') as broadcast_mock:
            response = self.call_number(self.token_a, round_obj, 21, 20)

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['winnerId'], str(self.player_a.id))
        self.assertEqual(payload['winnerName'], 'Player A')
        self.assertGreaterEqual(payload['winnerLineCount'], 5)
        self.assertGreaterEqual(payload['winnerPoints'], 5)
        self.assertEqual(payload['winningLine'], {
            'line_type': 'row',
            'line_identifier': 0,
            'numbers': [1, 2, 3, 4, 5],
        })
        self.assertEqual(round_obj.__class__.objects.get(pk=round_obj.pk).winner_id, self.player_a.id)

        events = [call.args[1] for call in broadcast_mock.call_args_list]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['type'], 'number_announced')
        self.assertEqual(events[0]['history'], list(range(1, 22)))
        self.assertEqual(events[0]['winnerName'], 'Player A')
        self.assertEqual({progress['id'] for progress in events[0]['players']}, {
            str(self.player_a.id), str(self.player_b.id),
        })
        self.assertTrue(all(progress['lineCount'] >= 5 for progress in events[0]['players']))
        self.assertTrue(all(progress['points'] >= 5 for progress in events[0]['players']))

        player_b_view = self.client.get(
            f'/api/rooms/{self.room.key}/',
            HTTP_X_PLAYER_TOKEN=self.token_b,
        ).json()
        self.assertEqual(player_b_view['round']['winningLine'], payload['winningLine'])
        self.assertEqual(set(player_b_view['self']['selections']), set(range(1, 22)))
        player_b_standing = next(
            standing for standing in player_b_view['standings']
            if standing['id'] == str(self.player_b.id)
        )
        self.assertGreaterEqual(player_b_standing['lineCount'], 5)

        after_win = self.call_number(self.token_a, round_obj, 22, 21)
        self.assertEqual(after_win.status_code, 400)
        self.assertEqual(BingoAnnouncement.objects.filter(round=round_obj).count(), 21)
