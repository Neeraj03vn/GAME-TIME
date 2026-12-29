import random
from django.test import TestCase
from .models import *
from .views import completed_lines, generate_card


class HealthCheckTests(TestCase):
    def test_root_path_returns_healthy_status(self):
        response = self.client.get('/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')


class BingoEngineTests(TestCase):
    def test_card_free_center_and_ranges(self):
        card = generate_card()
        self.assertEqual(card[2][2], 'FREE')
        ranges = ((1,15),(16,30),(31,45),(46,60),(61,75))
        for col, (low, high) in enumerate(ranges):
            values = [card[row][col] for row in range(5)]
            values = [value for value in values if isinstance(value, int)]
            self.assertTrue(all(low <= value <= high for value in values))
            self.assertEqual(len(set(values)), 4 if col == 2 else 5)

    def test_free_space_completes_fully_marked_row(self):
        card = generate_card()
        selections = set(card[2][0:2] + card[2][3:5])
        lines = completed_lines(card, selections)
        self.assertIn((2, 'row'), lines)

    def test_first_five_unique_lines_are_counted(self):
        card = [['FREE' for _ in range(5)] for _ in range(5)]
        lines = completed_lines(card, set())
        self.assertEqual(len(lines), 12)
