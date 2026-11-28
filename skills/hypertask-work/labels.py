#!/usr/bin/env python3
"""Worker start limits and board-label classification, retained until VSTA-356."""
import subprocess
import sys

WORKING = ('Doing', 'Building', 'Checks', 'AI Review')
WORKING_LABEL = 'Doing+Checks+AI Review'
_WORKING = frozenset(name.casefold() for name in WORKING)
# The columns a chat starts work from. A card already in a working column is a resume.
NOT_STARTED = frozenset({'todo', 'backlog', 'verification backlog'})
# Labels that classify work, never name a chat, so no cap counts against them.
GENERIC = frozenset({'bug', 'infra', 'verification', 'needs-design', 'triage', 'ci',
                     'agent feedback'})
GENERIC_PREFIX = 'brain-'
# One table: open tickets one agent label may hold, keyed by casefolded label name.
# None covers every label with no row of its own, so moving the fleet's cap is this
# one number.
CAPS = {None: 5, 'ht bugs': 10, 'ht features': 10, 'ht verification': 10}
# A board's review-debt freeze: no new start while it holds more of these than its cap.
REVIEW_DEBT_CAPS = {13734: 10}
_REVIEWING = frozenset({'checks', 'ai review'})
# One table reads Hypertask priority: index 0 is No Priority, 1 Urgent, 2 High,
# 3 Medium, 4 Low. A smaller index is higher, so the rank below is urgent first and
# a card with no priority is last.
PRIORITY_RANKS = {'urgent': 0, 'high': 1, 'medium': 2, 'low': 3}
NONE_RANK = len(PRIORITY_RANKS)
ERRORS = (ValueError, KeyError, TypeError, OSError, RuntimeError, AttributeError,
          subprocess.SubprocessError)
_warned = set()


def name_of(label):
    """A label's name, whether the board sent a dict or a plain string."""
    if isinstance(label, dict):
        return str(label.get('name') or '').strip()
    return str(label or '').strip()


def section(task):
    return str(task.get('section') or '').strip().casefold()


def is_agent_label(name):
    """A label that names a chat, so the cap counts its cards."""
    folded = (name or '').strip().casefold()
    return bool(folded) and folded not in GENERIC and not folded.startswith(GENERIC_PREFIX)


def agent_labels(task):
    """The ticket's chat labels, one per label, in board order.

    A chat label only means "not one of GENERIC", so a product label lands here too. A cap reads `cap_labels` instead, which counts one chat's own label.
    """
    names, seen = [], set()
    for label in task.get('labels') or ():
        name = name_of(label)
        if not is_agent_label(name) or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        names.append(name)
    return names


def carries(task, label):
    """Trimmed and case-insensitive, the way every label on the board is read."""
    wanted = (label or '').strip().casefold()
    return any(name_of(item).casefold() == wanted for item in task.get('labels') or ())


def own_labels(task, own):
    """The card's own copies of this label, one per label, generic or not.

    A label a chat armed with names that chat on its own board even when GENERIC
    lists it: a chat may drain a classification label like Triage (VSTA-291).
    """
    folded = (own or '').strip().casefold()
    names, seen = [], set()
    if not folded:
        return names
    for label in task.get('labels') or ():
        name = name_of(label)
        if name.casefold() != folded or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        names.append(name)
    return names


def cap_labels(task, own='', known=None):
    """The labels a start counts against: the starting chat's own label only.

    The chat's recorded label always counts, even a GENERIC label or a brain-
    tier: it names that chat's board, so a card carrying it spends that chat's cap
    (VSTA-291). With `own` unreadable, a label counts only when a chat here drains
    it (`known`, casefolded), so a product label no chat drains never blocks a start.
    """
    if (own or '').strip():
        return own_labels(task, own)
    return [name for name in agent_labels(task) if name.casefold() in (known or frozenset())]


def cap_for(label):
    """The open tickets this agent label may hold."""
    return CAPS.get((label or '').strip().casefold(), CAPS[None])


def count(tasks, label):
    """The open tickets carrying this label: the working columns only."""
    return sum(1 for task in tasks or ()
               if section(task) in _WORKING and carries(task, label))


def at_cap(tasks, label):
    """(at_cap, count, cap): a start takes one more slot, so the cap itself is full."""
    cap = cap_for(label)
    cards = count(tasks, label)
    return cards >= cap, cards, cap


def rank(task):
    """Hypertask priority as a rank, urgent 0 and no priority last."""
    priority = task.get('priority')
    value, index = '', None
    if isinstance(priority, dict):
        value = str(priority.get('Priority_Value') or '')
        try:
            index = int(str(priority.get('priority_index') or '').strip())
        except (TypeError, ValueError):
            index = None
    elif priority is not None:
        value = str(priority)
    if index is not None:
        return index - 1 if 1 <= index <= 4 else NONE_RANK
    return PRIORITY_RANKS.get(value.strip().casefold(), NONE_RANK)


def urgent(task):
    """Hypertask priority urgent: the highest rank."""
    return rank(task) == 0


def starts_work(task):
    """True when the card waits in a not-started column, where a start takes a slot."""
    return section(task) in NOT_STARTED


def held_line(label, cards, cap):
    """The one sentence that names the full label and what to ship first."""
    return f'label {label} has {cards} open tickets in {WORKING_LABEL} (cap {cap}); ship one first'


def review_debt(board_tasks):
    """The board's review debt: its cards in Checks and AI Review, every label."""
    return sum(1 for task in board_tasks or () if section(task) in _REVIEWING)


def review_debt_cap(board_id):
    """This board's review-debt cap, or None when the board has no row."""
    try:
        return REVIEW_DEBT_CAPS.get(int(board_id))
    except (TypeError, ValueError):
        return None


def review_debt_over(board_id, board_tasks):
    """(cards, cap) while this board is over its review debt, else None."""
    cap = review_debt_cap(board_id)
    if cap is None:
        return None
    cards = review_debt(board_tasks)
    return (cards, cap) if cards > cap else None


def review_debt_held(board_id, board_tasks):
    """The one sentence the lease prints holding a start on this board, or None."""
    over = review_debt_over(board_id, board_tasks)
    if over is None:
        return None
    cards, cap = over
    return (f'board {board_id} review debt {cards} > {cap} (Checks + AI Review); '
            'ship or review first')


def warn_once(detail):
    """One line per run; a repeated failure in the same tick stays quiet."""
    if detail in _warned:
        return
    _warned.add(detail)
    print(f'wip-cap: {detail}; cap not enforced', file=sys.stderr, flush=True)


def read_held(board_id, labels, read):
    """The held line for the first of these labels at cap, or None.

    `read(board_id)` answers that board's cards. The lease passes the starting
    chat's own label through here (`cap_labels`). A read that fails answers None,
    so a board outage never stops a worker.
    """
    try:
        tasks = read(board_id)
        if tasks is None:
            raise ValueError('no board rows')
    except ERRORS as error:
        warn_once(f'board {board_id} read failed ({error})')
        return None
    for label in labels:
        over, cards, cap = at_cap(tasks, label)
        if over:
            return held_line(label, cards, cap)
    return None
