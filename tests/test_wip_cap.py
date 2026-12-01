"""Standalone label caps and review-debt policy (VSTA-206, VSTA-271)."""
import contextlib
from datetime import datetime, timezone
import importlib.machinery
import importlib.util
import io
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'skills/hypertask-work'
NOW = 1800000000
LABEL = 'Board Drain Loop'
OTHER = 'Responsive Mode'
PRODUCT = 'Multiprompt'
OWN = 'Multi Bot Verification'


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


wip = load('fleet_labels_test', SKILL / 'labels.py')


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def open_card(index, column='Checks', label=LABEL):
    """A card this label already owns, with a worker on it."""
    return {'ticketNumber': f'VSTA-{900 + index}', 'projectId': 13556, 'section': column,
            'labels': [{'name': label}],
            'assignees': [{'type': 'agent', 'displayName': f'{label} Agent'}],
            'updatedAt': iso(NOW - 600)}


def open_cards(cards, column='Checks', label=LABEL):
    return [open_card(index, column, label) for index in range(cards)]


DEBT_BOARD = 13734
DEBT_LABEL = 'Multiprompt Android'


def debt_card(index, column='Checks', board=DEBT_BOARD):
    return {'ticketNumber': f'MUBO-{900 + index}', 'projectId': board, 'section': column,
            'labels': [{'name': DEBT_LABEL}],
            'assignees': [{'type': 'agent', 'displayName': DEBT_LABEL + ' Agent'}],
            'updatedAt': iso(NOW - 600)}


def debt_cards(count, column='Checks', board=DEBT_BOARD):
    return [debt_card(index, column, board) for index in range(count)]


def card(key, section='Todo', priority=None, age=3 * 3600, labels=None):
    task = {'ticketNumber': key, 'projectId': 13556, 'section': section, 'status': 'Normal',
            'labels': [{'name': name} for name in (labels or [LABEL])],
            'waitingOnUserId': None, 'blockerCommentId': None,
            'updatedAt': iso(NOW - age)}
    if priority is not None:
        task['priority'] = priority
    return {'task': task, 'comments': []}


class CapRuleTest(unittest.TestCase):
    """The one function both call sites read."""

    def test_count_counts_the_working_columns_of_one_label(self):
        rows = (open_cards(2) + open_cards(2, 'AI Review') + open_cards(1, 'Doing')
                + open_cards(3, label=OTHER)
                + [card('VSTA-1')['task'], card('VSTA-2', 'Done')['task']])
        self.assertEqual(wip.count(rows, LABEL), 5)

    def test_four_open_is_not_full_and_five_is(self):
        self.assertEqual(wip.at_cap(open_cards(4), LABEL), (False, 4, 5))
        self.assertEqual(wip.at_cap(open_cards(5), LABEL), (True, 5, 5))

    def test_a_label_with_no_row_of_its_own_takes_the_one_cap(self):
        self.assertEqual(wip.cap_for(LABEL), 5)
        self.assertEqual(wip.cap_for('a chat nobody configured'), 5)

    def test_the_ht_lanes_may_each_run_ten_workers(self):
        self.assertEqual(wip.cap_for('HT Features'), 10)
        self.assertEqual(wip.cap_for('HT Verification'), 10)
        self.assertEqual(wip.cap_for('ht features'), 10, 'a label reads case-insensitively')
        self.assertEqual(wip.cap_for('HT Bugs'), 10)
        self.assertEqual(wip.cap_for('HT Support'), 5, 'an unlisted label keeps the fleet cap')

    def test_an_ht_lane_holds_its_eleventh_start_only(self):
        self.assertEqual(wip.at_cap(open_cards(10, label='HT Features'), 'HT Features'),
                         (True, 10, 10))
        self.assertEqual(wip.at_cap(open_cards(9, label='HT Verification'), 'HT Verification'),
                         (False, 9, 10))
        self.assertEqual(wip.at_cap(open_cards(5, label='HT Support'), 'HT Support'),
                         (True, 5, 5))

    def test_a_generic_label_is_never_counted(self):
        self.assertEqual(wip.agent_labels({'labels': [{'name': 'Bug'}, {'name': 'brain-light'},
                                                       {'name': LABEL}]}), [LABEL])

    def test_the_label_a_chat_armed_with_counts_even_when_generic(self):
        """Triage classifies work for other boards, yet a Triage loop still caps (VSTA-291)."""
        triage = {'labels': [{'name': 'Triage'}, {'name': 'brain-hard'}]}
        self.assertEqual(wip.agent_labels(triage), [], 'generic stays generic')
        self.assertEqual(wip.cap_labels(triage, 'Triage', frozenset()), ['Triage'])
        self.assertEqual(wip.cap_labels(triage, 'triage', frozenset()), ['Triage'],
                         'the armed label reads case-insensitively')

    def test_only_the_starting_chats_own_label_is_counted(self):
        shared = {'labels': [{'name': PRODUCT}, {'name': OWN}]}
        known = frozenset({PRODUCT.casefold(), OWN.casefold()})
        self.assertEqual(wip.cap_labels(shared, OWN, known), [OWN])

    def test_with_no_own_label_only_a_chat_label_counts(self):
        shared = {'labels': [{'name': PRODUCT}, {'name': OWN}]}
        self.assertEqual(wip.cap_labels(shared, '', frozenset({OWN.casefold()})), [OWN])
        self.assertEqual(wip.cap_labels({'labels': [{'name': PRODUCT}]}, '', frozenset()), [])
        self.assertEqual(wip.cap_labels({'labels': [{'name': PRODUCT}]}, '',
                                        frozenset({OWN.casefold()})), [])

    def test_a_failed_board_read_fails_open_with_one_warning(self):
        said = io.StringIO()
        wip._warned.clear()

        def broken(_board_id):
            raise OSError('board unreadable')

        with contextlib.redirect_stderr(said):
            self.assertIsNone(wip.read_held(13556, [LABEL], broken))
            self.assertIsNone(wip.read_held(13556, [LABEL], broken))
        self.assertEqual(len(said.getvalue().splitlines()), 1, said.getvalue())
        self.assertIn('cap not enforced', said.getvalue())


class ReviewDebtTest(unittest.TestCase):
    """A board over its review debt starts nothing new until someone ships (VSTA-271)."""

    def test_the_debt_is_every_card_in_the_two_review_columns(self):
        rows = (debt_cards(6, 'Checks') + debt_cards(6, 'AI Review')
                + debt_cards(2, 'Doing') + debt_cards(2, 'Done'))
        self.assertEqual(wip.review_debt(rows), 12)

    def test_an_empty_board_owes_nothing(self):
        self.assertEqual(wip.review_debt([]), 0)
        self.assertEqual(wip.review_debt(None), 0)

    def test_at_the_cap_is_not_over_and_one_card_past_it_is(self):
        self.assertIsNone(wip.review_debt_over(DEBT_BOARD, debt_cards(10)))
        self.assertEqual(wip.review_debt_over(DEBT_BOARD, debt_cards(11)), (11, 10))

    def test_a_board_with_no_row_is_never_held(self):
        self.assertIsNone(wip.review_debt_cap(13556))
        self.assertIsNone(wip.review_debt_held(13556, debt_cards(30)))

    def test_the_held_line_names_the_board_the_debt_and_the_cap(self):
        self.assertEqual(wip.review_debt_held(DEBT_BOARD, debt_cards(14)),
                         'board 13734 review debt 14 > 10 (Checks + AI Review); '
                         'ship or review first')


if __name__ == '__main__':
    unittest.main()
