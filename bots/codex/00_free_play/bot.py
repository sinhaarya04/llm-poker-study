import math
import random
import time

import eval7


_RANKS = "23456789TJQKA"
_CARDS = [eval7.Card(r + s) for r in _RANKS for s in "shdc"]
_INDEX = {str(card): i for i, card in enumerate(_CARDS)}
_VALUES = [i // 4 + 2 for i in range(52)]
_SUITS = [i % 4 for i in range(52)]

_PREMIUM = {
    "AA": 1.00, "KK": .98, "QQ": .95, "AKs": .94,
    "JJ": .90, "AKo": .90, "AQs": .88, "TT": .86,
    "AQo": .84, "AJs": .83, "KQs": .82, "99": .80,
    "ATs": .79, "AJo": .77, "KJs": .77, "KQo": .76,
    "88": .75, "QJs": .74, "KTs": .73, "QTs": .72,
    "JTs": .71, "ATo": .70, "77": .70, "KJo": .69,
    "QJo": .66, "KTo": .64, "QTo": .61, "JTo": .60,
}

_PAIR = {2: .48, 3: .51, 4: .54, 5: .58, 6: .63}


def _strength(a, b):
    hi, lo = sorted((_VALUES[a], _VALUES[b]), reverse=True)
    suited = _SUITS[a] == _SUITS[b]
    if hi == lo:
        key = _RANKS[hi - 2] * 2
        return _PREMIUM.get(key, _PAIR.get(hi, .65))
    key = _RANKS[hi - 2] + _RANKS[lo - 2] + ("s" if suited else "o")
    if key in _PREMIUM:
        return _PREMIUM[key]
    if hi == 14:
        if suited:
            return .62 + .012 * (lo - 2) + (.025 if lo <= 5 else 0)
        return .43 + .022 * (lo - 2)
    score = .022 * hi + .019 * lo - .08
    if suited:
        score += .11
    gap = hi - lo
    if gap == 1:
        score += .09
    elif gap == 2:
        score += .045
    elif gap >= 4:
        score -= .035 * (gap - 3)
    return max(.05, min(.69, score))


_STRENGTH = [[0.0] * 52 for _ in range(52)]
for _a in range(52):
    for _b in range(_a):
        _STRENGTH[_a][_b] = _STRENGTH[_b][_a] = _strength(_a, _b)


def _integer(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _seat(player, fallback):
    return player.get("seat", player.get("seat_id", player.get("id", fallback)))


def _action(entry):
    return str(entry.get("action", "")).lower().replace("-", "_")


def _opponents(state):
    hero = state.get("seat_to_act")
    log = state.get("action_log") or []
    folded = {x.get("seat") for x in log if _action(x) == "fold"}
    result = []
    players = state.get("players") or []
    for i, player in enumerate(players):
        if not isinstance(player, dict):
            continue
        seat = _seat(player, i)
        if seat == hero or seat in folded:
            continue
        status = str(player.get("status", "")).lower()
        if status in ("folded", "out", "busted", "eliminated", "sitting_out"):
            continue
        if player.get("folded") or player.get("is_folded"):
            continue
        if player.get("in_hand") is False or player.get("is_in_hand") is False:
            continue
        result.append((seat, player))
    if not players:
        result = [(i, {}) for i in range(6) if i != hero and i not in folded]
    return result


def _bet_weight(hole, board, pressure):
    """Likelihood of a meaningful bet given the currently visible cards."""
    cards = hole + board
    counts = {}
    suits = [0] * 4
    for card in cards:
        rank = _VALUES[card]
        counts[rank] = counts.get(rank, 0) + 1
        suits[_SUITS[card]] += 1

    ranks = set(counts)
    if 14 in ranks:
        ranks.add(1)
    straight = any(all(r in ranks for r in range(low, low + 5))
                   for low in range(1, 11))
    multiplicities = sorted(counts.values(), reverse=True)
    pairs = [r for r, count in counts.items() if count >= 2]
    hole_ranks = {_VALUES[x] for x in hole}
    top = max(_VALUES[x] for x in board)
    board_counts = {}
    for card in board:
        rank = _VALUES[card]
        board_counts[rank] = board_counts.get(rank, 0) + 1

    if max(suits) >= 5 or straight or multiplicities[0] >= 3:
        weight = 1.0
    elif len(pairs) >= 2 and any(r in hole_ranks for r in pairs):
        weight = .95
    elif any(r in hole_ranks and counts[r] > board_counts.get(r, 0)
             for r in pairs):
        best_pair = max(r for r in pairs if r in hole_ranks)
        weight = .83 if best_pair >= top else .43
    else:
        weight = .18 if len(board) == 3 else .11 if len(board) == 4 else .065

    if len(board) < 5:
        flush_draw = max(suits) == 4 and any(
            suits[_SUITS[card]] == 4 for card in hole
        )
        straight_draw = any(
            sum(r in ranks for r in range(low, low + 5)) >= 4
            for low in range(1, 11)
        )
        if flush_draw:
            weight = max(weight, .65)
        elif straight_draw:
            weight = max(weight, .36)

    return max(.025, weight ** (1.0 + .55 * min(2.0, pressure)))


def _equity(state, hole, board, opponents, rng, deadline):
    known = set(hole + board)
    deck = [i for i in range(52) if i not in known]
    log = state.get("action_log") or []
    aggressive = {"raise", "bet", "all_in", "allin"}
    preflop_raisers = set()
    bettor = None

    for entry in log:
        if _action(entry) not in aggressive:
            continue
        street = entry.get("street")
        if street == "preflop":
            preflop_raisers.add(entry.get("seat"))
        if street == state.get("street") or street is None:
            bettor = entry.get("seat")

    owed = max(0, _integer(state.get("amount_owed")))
    pot = max(1, _integer(state.get("pot")))
    if owed and bettor not in {seat for seat, _ in opponents}:
        bettor = max(
            opponents,
            key=lambda item: _integer(item[1].get(
                "bet_this_street", item[1].get("current_bet", 0))),
        )[0]

    pressure = owed / max(100, pot - owed)
    count = len(opponents)
    target = 850 if count <= 2 else 550
    wins = total = 0.0
    hero_cards = [_CARDS[i] for i in hole]

    for iteration in range(target):
        if iteration >= 96 and iteration % 32 == 0 and time.perf_counter() > deadline:
            break
        available = deck[:]
        holdings = []
        weight = 1.0

        for seat, _ in opponents:
            threshold = .74 if seat in preflop_raisers else .49
            for attempt in range(12):
                a, b = rng.sample(available, 2)
                strength = _STRENGTH[a][b]
                acceptance = max(.055, min(1.0, .48 + 3.1 * (strength - threshold)))
                if rng.random() < acceptance or attempt == 11:
                    break
            available.remove(a)
            available.remove(b)
            holding = [a, b]
            holdings.append(holding)
            if owed and seat == bettor:
                weight *= _bet_weight(holding, board, pressure)

        runout = board + rng.sample(available, 5 - len(board))
        community = [_CARDS[i] for i in runout]
        hero_value = eval7.evaluate(hero_cards + community)
        tied = 1
        beaten = False
        for holding in holdings:
            value = eval7.evaluate([_CARDS[i] for i in holding] + community)
            if value > hero_value:
                beaten = True
                break
            if value == hero_value:
                tied += 1
        total += weight
        if not beaten:
            wins += weight / tied

    return wins / total if total else 0.0


def _decide(state):
    started = time.perf_counter()
    stack = max(0, _integer(state.get("your_stack")))
    committed = max(0, _integer(state.get("your_bet_this_street")))
    owed = max(0, _integer(state.get("amount_owed")))
    pot = max(0, _integer(state.get("pot")))
    current = max(0, _integer(state.get("current_bet")))
    minimum = max(current + 1, _integer(state.get("min_raise_to"), current + 100))
    maximum = stack + committed
    can_check = bool(state.get("can_check", owed == 0))
    passive = {"action": "check"} if can_check else {"action": "fold"}

    def call():
        return {"action": "check"} if can_check else {"action": "call"}

    def raise_to(amount):
        amount = max(minimum, int(round(amount / 25.0)) * 25)
        if maximum <= current:
            return call()
        if amount >= maximum:
            return {"action": "all_in"}
        return {"action": "raise", "amount": amount}

    if stack <= 0:
        return call()

    hole = [_INDEX[x] for x in state.get("your_cards", [])]
    board = [_INDEX[x] for x in state.get("community_cards", [])]
    if len(hole) != 2:
        return passive
    opponents = _opponents(state)
    if not opponents:
        return call()

    seed = repr((
        state.get("hand_id"), state.get("seat_to_act"), hole, board,
        pot, current, owed, len(state.get("action_log") or []),
    ))
    rng = random.Random(seed)
    n = len(opponents)
    strength = _STRENGTH[hole[0]][hole[1]]
    pair = _VALUES[hole[0]] == _VALUES[hole[1]]
    suited = _SUITS[hole[0]] == _SUITS[hole[1]]
    street = state.get("street", "preflop")

    if street == "preflop":
        log = state.get("action_log") or []
        raises = [x for x in log if _action(x) in ("raise", "bet", "all_in", "allin")]
        limpers = sum(_action(x) == "call" for x in log) if current <= 100 else 0

        if current <= 100:
            threshold = .64 if n >= 4 else .60 if n == 3 else .53 if n == 2 else .43
            if strength >= threshold:
                return raise_to(250 + 100 * min(4, limpers))
            speculative = pair or (
                suited and abs(_VALUES[hole[0]] - _VALUES[hole[1]]) <= 2
            ) or (suited and max(_VALUES[x] for x in hole) == 14)
            if owed and speculative and owed <= 100 and pot >= 450 and stack >= 1800:
                return call()
            if owed <= 50 and strength >= .42 and pot >= 250:
                return call()
            return passive

        cost = min(owed, stack)
        odds = cost / max(1, pot + cost)
        depth = maximum / 100.0
        multiple_raises = len(raises) >= 2
        if strength >= .98:
            if current >= 1600 or depth <= 30:
                return {"action": "all_in"}
            return raise_to(max(current * 3, pot + 2 * owed + committed))

        if strength >= .90:
            if depth <= 35 or (current >= maximum * .30 and strength >= .94):
                return {"action": "all_in"}
            if not multiple_raises and current <= 1000:
                return raise_to(current * (3.2 if committed <= 100 else 2.8))
            if cost <= stack * .25 or (strength >= .94 and odds <= .38):
                return call()
            return passive

        if strength >= .83 and not multiple_raises and current <= 400:
            if strength >= .86 or (n <= 2 and rng.random() < .35):
                return raise_to(current * 3.2)
            return call()

        threshold = .72 if current <= 300 else .79 if current <= 600 else .86
        if multiple_raises:
            threshold += .07
        if n <= 2 and not multiple_raises:
            threshold -= .055
        if strength >= threshold and cost <= .13 * stack and odds <= .34:
            return call()
        if pair and cost <= .045 * stack and odds <= .27 and not multiple_raises:
            return call()
        if suited and strength >= .60 and odds <= .19 and cost <= .04 * stack:
            return call()
        return passive

    if len(board) not in (3, 4, 5):
        return passive

    equity = _equity(state, hole, board, opponents, rng, started + .85)
    cost = min(owed, stack)
    odds = cost / max(1, pot + cost)

    if owed:
        margin = .025 if street == "river" else .045
        if n >= 3:
            margin += .015
        if cost >= .75 * stack:
            margin += .015
        if equity < odds + margin:
            return passive

        raise_threshold = .81 if n == 1 else .76
        if street == "river":
            raise_threshold += .045
        if equity >= raise_threshold and stack > owed:
            size = committed + owed + .75 * (pot + owed)
            if equity >= .92 or stack <= 1.15 * (pot + owed):
                size = maximum
            return raise_to(size)
        return call()

    value_threshold = .62 if n == 1 else .56 if n == 2 else .51
    if street == "river":
        value_threshold += .035
    if equity >= value_threshold:
        fraction = .52 if equity < .76 else .72
        if equity > .90:
            fraction = .90
        amount = committed + max(100, pot * fraction)
        if equity > .80 and stack <= pot * 1.05:
            amount = maximum
        return raise_to(amount)

    if n == 1 and stack > .65 * pot:
        if street == "flop" and .34 < equity < .57 and rng.random() < .20:
            return raise_to(committed + max(100, .38 * pot))
        if street == "turn" and .30 < equity < .51 and rng.random() < .12:
            return raise_to(committed + max(100, .52 * pot))
        if street == "river" and equity < .16 and rng.random() < .065:
            return raise_to(committed + max(100, .65 * pot))
    return passive


def decide(game_state: dict) -> dict:
    try:
        return _decide(game_state)
    except Exception:
        if game_state.get("can_check", False):
            return {"action": "check"}
        return {"action": "fold"}
