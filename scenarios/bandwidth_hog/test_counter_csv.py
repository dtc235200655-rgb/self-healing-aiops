import unittest
from counter_csv import counter_row


class CounterTests(unittest.TestCase):
    def test_rate(self):
        row = counter_row("t", "s", "eth", 300, 500, (100, 200), 2)
        self.assertEqual(row[-4:], [200, 300, 800.0, 1200.0])

    def test_first_sample(self):
        self.assertEqual(counter_row("t", "s", "eth", 1, 2, None, 0)[-4:], [""] * 4)

    def test_reset(self):
        self.assertEqual(counter_row("t", "s", "eth", 1, 2, (9, 9), 2)[-4:], [""] * 4)


if __name__ == "__main__":
    unittest.main()
