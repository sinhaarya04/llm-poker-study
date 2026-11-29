import itertools
import math
import random
import time
from collections import Counter

import eval7


# Conservative heuristic policy; positive returns cannot be guaranteed.
# State is used only to track chips committed since this hand's first decision.
_TRACK = {}
_RANKS = "23456789TJQKA"
_DECK_TEXT = [r + s for r in _RANKS for s in "shdc"]
_DECK = {c: eval7.Card(c) for c in _DECK_TEXT}


def _integer(value, default=0):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _rank(card):
    return _RANKS.index(card[0]) + 2


def _preflop_score(cards):
    a, b = sorted((_rank(c) for c in cards), reverse=True)
    suited = cards[0][1] == cards[1][1]
    if a == b:
        return {
            14: 1.00, 13: .96, 12: .90, 11: .83, 10: .77,
            9: .69, 8: .63, 7: .57, 6: .52, 5: .48,
            4: .45, 3: .42, 2: .40,
        }[a]
    if a == 14:
        score = {13: .86, 12: .77, 11: .70, 10: .64}.get(
            b, .40 + .016 * b
        )
    elif a == 13:
        score = {12: .70, 11: .63, 10: .58}.get(b, .30 + .015 * b)
    elif a == 12:
        score = {11: .59, 10: .55}.get(b, .25 + .015 * b)
    else:
        score = .13 + .018 * (a + b)
        score += .045 if a - b == 1 else 0
        score -= .04 * max(0, a - b - 2)
    return min(.95, max(.05, score + (.055 if suited else 0)))


def _straight_high(ranks):
    ranks = set(ranks)
    if 14 in ranks:
        ranks.add(1)
    for high in range(14, 4, -1):
        if all(r in ranks for r in range(high - 4, high + 1)):
            return high
    return 0


def _category(cards):
    """Standard hand category, from high card (0) to straight flush (8)."""
    ranks = [_rank(c) for c in cards]
    counts = Counter(ranks)
    suits = Counter(c[1] for c in cards)
    flush_suit = next((s for s, n in suits.items() if n >= 5), None)
    if flush_suit:
        if _straight_high(_rank(c) for c in cards if c[1] == flush_suit):
            return 8
    groups = sorted(counts.values(), reverse=True)
    if groups and groups[0] == 4:
        return 7
    if groups and groups[0] >= 3 and len(groups) > 1 and groups[1] >= 2:
        return 6
    if flush_suit:
        return 5
    if _straight_high(ranks):
        return 4
    if groups and groups[0] == 3:
        return 3
    if sum(n >= 2 for n in groups) >= 2:
        return 2
    if groups and groups[0] == 2:
        return 1
    return 0


def _public_context(state):
    hero = state.get("seat_to_act")
    players = state.get("players") or []
    log = state.get("action_log") or []
    folded = {
        a.get("seat") for a in log
        if isinstance(a, dict) and str(a.get("action", "")).lower() == "fold"
    }
    active = []
    hero_info = {}
    for p in players:
        if not isinstance(p, dict):
            continue
        seat = p.get("seat", p.get("seat_id"))
        if seat == hero:
            hero_info = p
            continue
        status = str(p.get("status", "")).lower()
        if (seat in folded or p.get("folded") or p.get("is_folded")
                or status in {"folded", "out", "eliminated", "sitting_out"}):
            continue
        active.append(p)

    opponents = max(1, len(active)) if players else max(1, 5 - len(folded))
    position = str(hero_info.get("position", "")).lower()
    in_position = (
        bool(hero_info.get("is_button"))
        or position in {"btn", "button", "dealer"}
    )
    late_position = in_position or position in {"co", "cutoff"}
    if position in {"sb", "small blind", "bb", "big blind", "utg"}:
        in_position = False
        late_position = False

    raises = sum(
        1 for a in log
        if isinstance(a, dict)
        and a.get("seat") != hero
        and str(a.get("action", "")).lower() in {"raise", "all_in", "all-in"}
    )
    return min(5, opponents), in_position, late_position, raises


def _made_quality(hole, board):
    category = _category(hole + board)
    counts = Counter(_rank(c) for c in board)
    paired_board = any(n >= 2 for n in counts.values())
    board_suits = Counter(c[1] for c in board)
    wet = max(board_suits.values(), default=0) >= 3

    pocket = _rank(hole[0]) == _rank(hole[1])
    set_hand = (
        pocket and counts.get(_rank(hole[0]), 0) == 1 and category == 3
    )
    top_set = set_hand and _rank(hole[0]) == max(counts)

    # On completed boards, a full house or better must be close to the nuts
    # before it gets the premium-hand exemption.
    premium = category == 8
    if category >= 6 and len(board) == 5:
        hero_value = eval7.evaluate([_DECK[c] for c in hole + board])
        available = [c for c in _DECK_TEXT if c not in hole + board]
        better = 0
        for a, b in itertools.combinations(available, 2):
            value = eval7.evaluate([_DECK[c] for c in board] + [_DECK[a], _DECK[b]])
            if value > hero_value:
                better += 1
                if better > 2:
                    break
        premium = better <= 2 and hero_value > eval7.evaluate(
            [_DECK[c] for c in board]
        )
    elif category >= 6:
        premium = (
            not paired_board
            or (pocket and counts.get(_rank(hole[0]), 0) >= 2)
        )

    if category == 5 and not paired_board:
        suit = next(
            s for s in "shdc"
            if sum(c[1] == s for c in hole + board) >= 5
        )
        highest_missing = max(
            (_rank(c) for c in _DECK_TEXT
             if c[1] == suit and c not in board),
            default=0,
        )
        premium = any(c[1] == suit and _rank(c) == highest_missing for c in hole)

    if top_set and len(board) == 3 and not wet:
        premium = True

    strong = category >= 4 or set_hand
    if paired_board and category in {3, 4, 5}:
        strong = False
    if wet and category in {3, 4}:
        strong = False

    # Hands made entirely by the board do not justify investment.
    if len(board) == 5:
        hero_value = eval7.evaluate([_DECK[c] for c in hole + board])
        if hero_value == eval7.evaluate([_DECK[c] for c in board]):
            premium = False
            strong = False
    return premium, strong


def _equity(hole, board, opponents, pressure, rng, deadline):
    """Range-biased Monte Carlo; conservative, not an exact opponent model."""
    unseen = [c for c in _DECK_TEXT if c not in hole + board]
    board_eval = [_DECK[c] for c in board]
    hero_eval = [_DECK[c] for c in hole]
    missing = 5 - len(board)
    total = 0.0
    squared = 0.0
    trials = 0

    while trials < 420:
        if trials % 8 == 0 and time.monotonic() >= deadline:
            break
        remaining = unseen[:]
        villains = []
        for i in range(opponents):
            # The first opponent represents the bettor. Others retain
            # broader ranges. Every holding keeps some probability.
            for attempt in range(8):
                pair = rng.sample(remaining, 2)
                score = _preflop_score(pair)
                weight = .20 + .80 * score * score
                if pressure and i == 0:
                    category = _category(pair + board)
                    weight *= (.30 if category == 0 else
                               .65 if category == 1 else 1.0)
                if rng.random() <= weight or attempt == 7:
                    break
            villains.append([_DECK[c] for c in pair])
            for c in pair:
                remaining.remove(c)

        runout = [_DECK[c] for c in rng.sample(remaining, missing)]
        final_board = board_eval + runout
        hero_value = eval7.evaluate(hero_eval + final_board)
        values = [eval7.evaluate(v + final_board) for v in villains]
        best = max(values)
        share = (
            1.0 if hero_value > best else
            1.0 / (1 + values.count(hero_value)) if hero_value == best else
            0.0
        )
        total += share
        squared += share * share
        trials += 1

    if trials < 32:
        return 0.0
    mean = total / trials
    variance = max(0.0, squared / trials - mean * mean)
    uncertainty = 1.65 * math.sqrt(variance / trials)
    # Additional discount covers range-model error.
    return max(0.0, mean - uncertainty - (.035 if pressure else .02))


def _decide(state):
    started = time.monotonic()
    stack = _integer(state.get("your_stack"))
    own_bet = _integer(state.get("your_bet_this_street"))
    owed = _integer(state.get("amount_owed"))
    pot = _integer(state.get("pot"))
    current = _integer(state.get("current_bet"))
    minimum = _integer(state.get("min_raise_to"))
    can_check = bool(state.get("can_check"))
    passive = {"action": "check"} if can_check else {"action": "fold"}
    if stack == 0:
        return passive

    hole = list(state.get("your_cards") or [])
    board = list(state.get("community_cards") or [])
    if (len(hole) != 2 or len(board) not in {0, 3, 4, 5}
            or any(c not in _DECK for c in hole + board)
            or len(set(hole + board)) != len(hole + board)):
        return passive

    key = (str(state.get("hand_id", "")), state.get("seat_to_act"))
    if _TRACK.get("key") != key:
        _TRACK.clear()
        _TRACK.update(key=key, baseline=stack + own_bet)
    baseline = max(_TRACK["baseline"], stack + own_bet)
    _TRACK["baseline"] = baseline
    invested = max(0, baseline - stack)
    budget = int(.15 * baseline)
    room = max(0, budget - invested)

    opponents, in_position, late, raises = _public_context(state)
    call_cost = min(owed, stack)
    street = state.get("street", "preflop")

    def call(premium=False):
        if can_check:
            return {"action": "check"}
        if call_cost and (premium or call_cost <= room):
            return {"action": "call"}
        return passive

    def raise_to(target, premium=False):
        available = stack if premium else min(stack, room)
        limit = own_bet + available
        target = max(minimum, int(target))
        if (minimum <= current or target <= current or target > limit
                or available <= owed):
            return None
        if target == own_bet + stack:
            return {"action": "all_in"} if premium else None
        return {"action": "raise", "amount": target}

    if street == "preflop" and not board:
        score = _preflop_score(hole)
        ranks = sorted((_rank(c) for c in hole), reverse=True)
        premium = ranks[0] == ranks[1] and ranks[0] >= 13
        unopened = current <= 100 and raises == 0

        if unopened:
            threshold = .73 if late else .82
            if premium or score >= threshold:
                target = max(250, current + int(.55 * max(pot, 200)))
                action = raise_to(min(target, 450), premium=False)
                if action:
                    return action
                return call(premium)
            # Speculative calls require known position and a very small price.
            if late and score >= .58 and call_cost <= min(100, int(.012 * baseline)):
                return call()
            return passive

        if premium:
            # Avoid a preflop raising war; ordinary value raises stay small.
            if raises <= 1 and current <= 400:
                action = raise_to(max(minimum, int(2.4 * current)), premium=False)
                if action:
                    return action
            if ranks[0] == 14:
                return call(True)
            # Kings can decline an exceptionally large multiway confrontation.
            if call_cost <= .35 * baseline or (opponents <= 2 and raises <= 2):
                return call(True)
            return passive

        if call_cost > room:
            return passive
        threshold = .77 if in_position else .86
        if raises >= 2 or call_cost > .065 * baseline:
            threshold = .90
        if score >= threshold and call_cost <= .10 * baseline:
            return call()
        return passive

    if street not in {"flop", "turn", "river"} or not board:
        return passive

    premium, strong = _made_quality(hole, board)
    if owed and not premium and call_cost > room:
        return passive

    pressure = owed > 0
    seed = str(key) + "|" + street + "|" + str(pot) + "|" + str(owed)
    equity = _equity(
        hole, board, opponents, pressure, random.Random(seed), started + .85
    )

    if owed:
        # An overbet or a call that leaves little room demands more confidence.
        odds = call_cost / max(1, pot + call_cost)
        sizing = owed / max(100, pot)
        margin = .075
        margin += .035 if not in_position and street != "river" else 0
        margin += .025 if opponents >= 3 else 0
        margin += .035 if sizing > .65 else 0
        margin += .025 if not premium and call_cost > .5 * max(1, room) else 0

        if equity < odds + margin:
            return passive
        if not premium:
            floor = .43 if opponents == 1 else .30
            if not strong and equity < floor:
                return passive

        # Large stack exposure requires both a premium made hand and
        # substantial conservative equity.
        if call_cost > room:
            required = .72 if call_cost <= .4 * baseline else .82
            if equity < required:
                return passive

        if premium and equity >= .88 and owed <= .25 * max(100, pot):
            target = current + int(.33 * (pot + owed))
            action = raise_to(target, premium=False)
            if action:
                return action
        return call(premium)

    # Medium hands always take the free card/showdown.
    if can_check and strong and equity >= (.78 if premium else .84):
        fraction = .30 if street == "river" else .25
        target = own_bet + max(100, int(fraction * pot))
        action = raise_to(target, premium=False)
        if action:
            return action
    return passive


def decide(game_state: dict) -> dict:
    try:
        return _decide(game_state)
    except Exception:
        if isinstance(game_state, dict) and game_state.get("can_check"):
            return {"action": "check"}
        return {"action": "fold"}
