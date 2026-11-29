import bisect
import itertools
import random
import time

import eval7


_RANKS = "23456789TJQKA"
_DECK = tuple(r + s for r in _RANKS for s in "shdc")
_CARDS = {c: eval7.Card(c) for c in _DECK}


def _preflop_score(cards):
    a, b = sorted((_RANKS.index(c[0]) + 2 for c in cards), reverse=True)
    if a == b:
        return 15.0 + 1.7 * a
    gap = a - b - 1
    score = a + b + (2.2 if cards[0][1] == cards[1][1] else 0.0)
    score -= min(5.0, 0.85 * gap)
    if a == 14:
        score += 2.0
        if b <= 5 and cards[0][1] == cards[1][1]:
            score += 1.5
    if b >= 10:
        score += 1.0
    return score


_SCORES = sorted(_preflop_score(c) for c in itertools.combinations(_DECK, 2))


def _quality(cards):
    score = _preflop_score(cards)
    lo = bisect.bisect_left(_SCORES, score)
    hi = bisect.bisect_right(_SCORES, score)
    return (lo + hi) / (2.0 * len(_SCORES))


def _number(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _seat(player, fallback):
    return _number(player.get("seat", player.get("seat_id", fallback)), fallback)


def _folded(player):
    status = str(player.get("status", "")).lower()
    return (
        player.get("folded", False)
        or player.get("has_folded", False)
        or player.get("is_folded", False)
        or status in ("folded", "out", "eliminated", "sitting_out")
        or player.get("in_hand") is False
        or player.get("is_active") is False
    )


def _equity(hole, board, opponents, rng, range_floor, deadline):
    known = set(hole + board)
    remaining = [c for c in _DECK if c not in known]
    hero = [_CARDS[c] for c in hole]
    public = [_CARDS[c] for c in board]
    missing = 5 - len(board)
    opponents = max(1, min(5, opponents))
    wins = 0.0
    trials = 0
    target = 330 if opponents <= 2 else 220

    while trials < target:
        if trials >= 40 and trials % 10 == 0 and time.perf_counter() >= deadline:
            break

        # Rejection sampling gives opponents plausible continuing ranges.
        # Each accepted hand and runout use a single collision-free deal.
        sample = None
        for attempt in range(9):
            sample = rng.sample(remaining, missing + 2 * opponents)
            accepted = True
            for j in range(opponents):
                start = missing + 2 * j
                q = _quality(sample[start:start + 2])
                floor = max(0.12, range_floor - 0.07 * j)
                weight = 1.0 if q >= floor else 0.16 + 0.60 * q / floor
                if rng.random() > weight:
                    accepted = False
                    break
            if accepted:
                break

        full_board = public + [_CARDS[c] for c in sample[:missing]]
        our_value = eval7.evaluate(hero + full_board)
        tied = 1
        beaten = False
        for j in range(opponents):
            start = missing + 2 * j
            other = [_CARDS[sample[start]], _CARDS[sample[start + 1]]]
            value = eval7.evaluate(other + full_board)
            if value > our_value:
                beaten = True
                break
            if value == our_value:
                tied += 1
        if not beaten:
            wins += 1.0 / tied
        trials += 1

    return wins / max(1, trials)


def _draws(hole, board):
    if len(board) >= 5:
        return False, False
    cards = hole + board
    flush_draw = any(
        sum(c[1] == suit for c in cards) == 4
        and any(c[1] == suit for c in hole)
        for suit in "shdc"
    )
    ranks = {_RANKS.index(c[0]) + 2 for c in cards}
    own = {_RANKS.index(c[0]) + 2 for c in hole}
    if 14 in ranks:
        ranks.add(1)
    if 14 in own:
        own.add(1)
    straight_draw = any(
        len(ranks & set(range(low, low + 5))) == 4
        and bool(own & set(range(low, low + 5)))
        for low in range(1, 11)
    )
    return flush_draw, straight_draw


def _decide(state):
    started = time.perf_counter()
    hole = list(state.get("your_cards", []))
    board = list(state.get("community_cards", []))
    street = state.get("street", "preflop")
    seat = _number(state.get("seat_to_act"))
    stack = max(0, _number(state.get("your_stack")))
    invested = max(0, _number(state.get("your_bet_this_street")))
    owed = max(0, _number(state.get("amount_owed")))
    current = max(invested, _number(state.get("current_bet")))
    minimum = max(current + 1, _number(state.get("min_raise_to"), current + 100))
    pot = max(100, _number(state.get("pot")))
    free = bool(state.get("can_check", owed == 0))
    log = [a for a in state.get("action_log", []) if isinstance(a, dict)]
    players = [p for p in state.get("players", []) if isinstance(p, dict)]
    rng = random.Random(
        str(state.get("hand_id", ""))
        + ":" + street + ":" + str(seat)
        + ":" + str(len(log)) + ":" + str(pot)
    )

    def passive():
        return {"action": "check"} if free else {"action": "fold"}

    def call():
        return {"action": "check"} if free else {"action": "call"}

    def raise_to(total, commit=False):
        maximum = invested + stack
        if stack <= owed or minimum > maximum:
            return call() if commit else passive()
        total = max(minimum, int(total))
        total = min(total, maximum)
        cost = total - invested
        # Weak hands never turn an ordinary bet into a stack commitment.
        if not commit and cost > 0.32 * stack:
            return None
        if total == maximum:
            return {"action": "all_in"} if commit else None
        return {"action": "raise", "amount": total}

    if len(hole) != 2 or any(c not in _CARDS for c in hole + board):
        return passive()
    if stack == 0:
        return call()

    folded_seats = {
        _number(a.get("seat"), -1)
        for a in log if str(a.get("action", "")).lower() == "fold"
    }
    live = [
        p for i, p in enumerate(players)
        if _seat(p, i) != seat
        and not _folded(p)
        and _seat(p, i) not in folded_seats
    ]
    opponents = len(live) if players else max(1, 5 - len(folded_seats))
    opponents = max(1, min(5, opponents))
    me = next(
        (p for i, p in enumerate(players) if _seat(p, i) == seat), {}
    )
    position = str(me.get("position", state.get("position", ""))).lower()
    late = position in ("btn", "button", "dealer", "co", "cutoff")
    late = late or bool(me.get("is_dealer", me.get("is_button", False)))
    if not position and street == "preflop":
        acted = {
            _number(a.get("seat"), -1)
            for a in log
            if str(a.get("action", "")).lower()
            in ("fold", "call", "raise", "all_in", "check")
        }
        late = len(acted - {seat}) >= 3

    q = _quality(hole)
    ranks = sorted((_RANKS.index(c[0]) + 2 for c in hole), reverse=True)
    pair = ranks[0] == ranks[1]
    suited = hole[0][1] == hole[1][1]
    premium = (pair and ranks[0] >= 12) or ranks == [14, 13]
    monster = pair and ranks[0] >= 13
    raises = [
        a for a in log
        if str(a.get("action", "")).lower() in ("raise", "all_in", "bet")
    ]

    if street == "preflop":
        unopened = current <= 100
        if unopened:
            threshold = 0.55 if late else 0.64
            if opponents <= 2:
                threshold -= 0.08
            if q >= threshold:
                limpers = sum(
                    str(a.get("action", "")).lower() == "call" for a in log
                )
                target = 250 + 100 * min(limpers, 4)
                action = raise_to(target, commit=premium)
                if action:
                    return action
                if q >= 0.82 and owed <= 0.10 * stack:
                    return call()
            if free:
                return call()
            if invested >= 50 and q >= 0.48 and owed <= 50 and stack >= 1500:
                return call()
            return passive()

        price = min(owed, stack) / float(pot + min(owed, stack))
        own_raises = sum(_number(a.get("seat"), -1) == seat for a in raises)
        deep_commit = premium and (
            monster or stack + invested <= 3500 or current <= 1200
        )
        value_reraise = q >= (0.976 if current > 1000 else 0.955)
        bluff_reraise = (
            suited and ranks[0] == 14 and ranks[1] <= 5
            and current <= 350 and stack >= 5000
            and own_raises == 0 and rng.random() < 0.22
        )
        if value_reraise or bluff_reraise:
            target = max(minimum, current * (3.0 if late else 3.5))
            action = raise_to(target, commit=deep_commit)
            if action:
                return action

        if monster:
            return call()
        threshold = 0.76 if late else 0.82
        if current > 450:
            threshold += 0.06
        if current > 1000 or own_raises:
            threshold += 0.05
        if q >= min(0.985, threshold):
            affordable = owed <= stack * (0.26 if premium else 0.12)
            if affordable and price <= 0.38:
                return call()
        if pair and owed <= 0.055 * stack and price <= 0.27:
            return call()
        if free:
            return call()
        return passive()

    range_floor = 0.55
    if raises:
        range_floor = 0.65
    if owed > 0.7 * pot:
        range_floor = 0.73
    equity = _equity(
        hole, board, opponents, rng, range_floor, started + 0.65
    )
    flush_draw, straight_draw = _draws(hole, board)
    draw = flush_draw or straight_draw
    strong_draw = flush_draw and straight_draw

    recent = log[-max(2, opponents):]
    checks = sum(str(a.get("action", "")).lower() == "check" for a in recent)
    initiative = bool(raises and _number(raises[-1].get("seat"), -1) == seat)
    river = street == "river"
    heads_up = opponents == 1
    committed_value = equity >= (0.83 if river else 0.80)
    spr = stack / float(pot)
    if spr <= 1.2 and equity >= 0.70:
        committed_value = True

    if free:
        value_threshold = 0.62 if heads_up else max(0.43, 0.64 - 0.055 * opponents)
        value = equity >= value_threshold
        bluff_chance = 0.0
        if street == "flop":
            bluff_chance = 0.63 if initiative and heads_up else 0.28
        elif street == "turn":
            bluff_chance = 0.29 if heads_up else 0.09
        elif heads_up:
            bluff_chance = 0.16
        if checks:
            bluff_chance += 0.14 if heads_up else 0.06
        if draw and not river:
            bluff_chance += 0.18
        if opponents >= 3:
            bluff_chance *= 0.35
        if value or rng.random() < bluff_chance:
            fraction = 0.48 if street == "flop" else 0.65
            if value and equity > 0.80:
                fraction = 0.78
            if not value and opponents > 1:
                fraction = 0.42
            action = raise_to(
                invested + max(100, pot * fraction),
                commit=committed_value,
            )
            if action:
                return action
        return call()

    cost = min(owed, stack)
    price = cost / float(pot + cost)
    # Multiway and large bets demand a margin over raw simulated equity.
    margin = 0.035 + 0.025 * (opponents - 1)
    if river:
        margin += 0.025
    if owed > 0.65 * pot:
        margin += 0.06
    if cost > 0.30 * stack:
        margin += 0.045
    if cost == stack:
        margin += 0.035

    value_raise = equity >= (0.81 if river else 0.77)
    small_bet = owed <= 0.24 * pot
    semibluff = (
        not river and heads_up and draw
        and equity >= (0.43 if strong_draw else 0.49)
        and cost <= 0.08 * stack and rng.random() < 0.38
    )
    pressure_raise = (
        heads_up and small_bet and equity >= 0.55
        and cost <= 0.05 * stack and rng.random() < 0.24
    )
    if value_raise or semibluff or pressure_raise:
        target = current + max(current - invested, 0.65 * (pot + owed))
        action = raise_to(target, commit=committed_value)
        if action:
            return action

    if equity >= price + margin:
        # Preserve chips against large commitments with marginal holdings.
        if cost > 0.45 * stack and equity < 0.58 and price < 0.30:
            return passive()
        return call()
    return passive()


def decide(game_state: dict) -> dict:
    try:
        return _decide(game_state)
    except Exception:
        if game_state.get("can_check", False):
            return {"action": "check"}
        return {"action": "fold"}
