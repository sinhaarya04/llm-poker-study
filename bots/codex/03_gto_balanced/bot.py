"""Mixed-strategy NLHE approximation; not a solved or unexploitable strategy."""

import bisect
import math
import random
import time

import eval7


_RNG = random.Random()
_RANKS = "23456789TJQKA"
_DECK = tuple(r + s for r in _RANKS for s in "shdc")
_CARDS = {c: eval7.Card(c) for c in _DECK}


def _quality(a, b):
    x, y = sorted((_RANKS.index(a[0]) + 2, _RANKS.index(b[0]) + 2),
                  reverse=True)
    if x == y:
        return 18.0 + 1.5 * x
    gap = x - y
    score = x + 0.6 * y
    score += 3.0 if a[1] == b[1] else 0.0
    score += {1: 2.0, 2: 1.0, 3: 0.0}.get(gap, -1.5)
    if x == 14 and y <= 5:
        score += 1.5
    return score


_PREFLOP_SCORES = sorted(
    _quality(a, b)
    for i, a in enumerate(_DECK)
    for b in _DECK[i + 1:]
)


def _percentile(a, b):
    q = _quality(a, b)
    lo = bisect.bisect_left(_PREFLOP_SCORES, q)
    hi = bisect.bisect_right(_PREFLOP_SCORES, q)
    return (lo + hi) / (2.0 * len(_PREFLOP_SCORES))


def _number(obj, key, default=0):
    try:
        return max(0, int(obj.get(key, default)))
    except (TypeError, ValueError):
        return default


def _seat(player, fallback):
    for key in ("seat", "seat_id", "id"):
        if key in player:
            return player[key]
    return fallback


def _opponents(state):
    hero = state.get("seat_to_act")
    folded = {
        a.get("seat")
        for a in state.get("action_log", [])
        if str(a.get("action", "")).lower() == "fold"
    }
    result = []
    players = state.get("players") or []
    for i, player in enumerate(players):
        if not isinstance(player, dict):
            continue
        seat = _seat(player, i)
        if seat == hero or seat in folded:
            continue
        status = str(player.get("status", "")).lower()
        if player.get("folded", False) or player.get("is_folded", False):
            continue
        if player.get("in_hand") is False:
            continue
        if status in ("folded", "out", "sitting_out", "eliminated"):
            continue
        # A player with zero chips can still be in the hand, all-in.
        result.append(player)
    return result if players else [{} for _ in range(5)]


def _draw_score(hole, board):
    if len(board) >= 5:
        return 0.0
    cards = list(hole) + list(board)
    score = 0.0
    for suit in "shdc":
        count = sum(c[1] == suit for c in cards)
        participation = sum(c[1] == suit for c in hole)
        if count == 4 and participation:
            score += 0.75
            if "A" + suit in hole:
                score += 0.2
        elif count == 3 and participation and len(board) == 3:
            score += 0.12
    ranks = {_RANKS.index(c[0]) + 2 for c in cards}
    private = {_RANKS.index(c[0]) + 2 for c in hole}
    if 14 in ranks:
        ranks.add(1)
    if 14 in private:
        private.add(1)
    missing = set()
    for start in range(1, 11):
        window = set(range(start, start + 5))
        if len(window & ranks) == 4 and window & private:
            missing.update(window - ranks)
    score += min(0.7, 0.35 * len(missing))
    return min(1.6, score)


def _weighted_choice(items, cumulative):
    index = bisect.bisect_right(cumulative, _RNG.random() * cumulative[-1])
    return items[min(index, len(items) - 1)]


def _distribution(state, hero, board, opponents, deadline):
    """Sample public-information ranges and estimate equity and range rank."""
    known = set(hero) | set(board)
    deck = [c for c in _DECK if c not in known]
    board_eval = [_CARDS[c] for c in board]
    pool = []
    seen = set()
    for _ in range(260):
        a, b = _RNG.sample(deck, 2)
        pair = tuple(sorted((a, b)))
        if pair in seen:
            continue
        seen.add(pair)
        strength = (
            eval7.evaluate(board_eval + [_CARDS[a], _CARDS[b]])
            if board else 0
        )
        pool.append((pair, _percentile(a, b), strength,
                     _draw_score(pair, board)))
    made_scores = sorted(row[2] for row in pool)

    owed = _number(state, "amount_owed")
    pot = max(1, _number(state, "pot"))
    bet_ratio = owed / max(100, pot - owed)
    preflop = not board
    current = _number(state, "current_bet")
    if preflop:
        width = 0.32 if current <= 100 else 0.19
        if current >= 800:
            width = 0.075
    else:
        width = 0.31

    items, cumulative = [], []
    total = 0.0
    for pair, pre, made, draw in pool:
        # Smooth range edges retain a small probability of unusual holdings.
        reach = 0.035 + 0.965 / (
            1.0 + math.exp(max(-40.0, min(40.0, (1.0 - width - pre) / 0.065)))
        )
        weight = reach
        if board:
            rank = bisect.bisect_right(made_scores, made) / len(made_scores)
            if owed:
                pressure = min(2.0, bet_ratio)
                # A betting range includes strong hands, draws, and bluffs.
                weight *= (
                    0.11
                    + (1.0 + pressure) * rank ** (2.0 + pressure)
                    + 0.38 * draw
                )
            else:
                weight *= 0.55 + 0.45 * rank
        total += weight
        items.append(pair)
        cumulative.append(total)

    # Alternative hero holdings approximate the distribution of our own
    # continuing range; comparing their equities supplies a defense rank.
    candidates = []
    candidate_seen = set()
    for _ in range(180):
        pair = _RNG.choice(items)
        if pair in candidate_seen:
            continue
        pre = _percentile(*pair)
        reach = 0.05 + 0.95 / (
            1.0 + math.exp(max(-40.0, min(40.0, (0.70 - pre) / 0.075)))
        )
        if _RNG.random() < reach:
            candidates.append(pair)
            candidate_seen.add(pair)
        if len(candidates) >= 32:
            break

    sums = [0.0] * len(candidates)
    counts = [0] * len(candidates)
    hero_sum = 0.0
    trials = 0
    n = max(1, min(5, len(opponents)))
    target = 420 if n == 1 else 280
    hero_eval = [_CARDS[c] for c in hero]

    while trials < target and time.monotonic() < deadline:
        used = set(known)
        villain_hands = []
        for _ in range(n):
            pair = None
            for _ in range(24):
                proposal = _weighted_choice(items, cumulative)
                if not used.intersection(proposal):
                    pair = proposal
                    break
            if pair is None:
                pair = tuple(_RNG.sample([c for c in deck if c not in used], 2))
            used.update(pair)
            villain_hands.append(pair)

        remaining = [c for c in deck if c not in used]
        runout = _RNG.sample(remaining, 5 - len(board))
        final_board = board_eval + [_CARDS[c] for c in runout]
        villain_values = [
            eval7.evaluate(final_board + [_CARDS[c] for c in pair])
            for pair in villain_hands
        ]
        best = max(villain_values)
        ties = villain_values.count(best)
        value = eval7.evaluate(final_board + hero_eval)
        hero_sum += 1.0 if value > best else (
            1.0 / (ties + 1) if value == best else 0.0
        )

        blocked = set(runout)
        for pair in villain_hands:
            blocked.update(pair)
        for j, pair in enumerate(candidates):
            if blocked.intersection(pair):
                continue
            value = eval7.evaluate(final_board + [_CARDS[c] for c in pair])
            sums[j] += 1.0 if value > best else (
                1.0 / (ties + 1) if value == best else 0.0
            )
            counts[j] += 1
        trials += 1

    if not trials:
        return 1.0 / (n + 1), _percentile(*hero)
    equity = hero_sum / trials
    alternatives = [
        sums[i] / counts[i]
        for i in range(len(candidates))
        if counts[i] >= 12
    ]
    if alternatives:
        rank = sum(
            1.0 if equity > x + 0.015 else
            0.5 if abs(equity - x) <= 0.015 else 0.0
            for x in alternatives
        ) / len(alternatives)
    else:
        rank = _percentile(*hero)
    return equity, rank


def _raise(state, additional):
    stack = _number(state, "your_stack")
    committed = _number(state, "your_bet_this_street")
    current = _number(state, "current_bet")
    minimum = _number(state, "min_raise_to", current + 100)
    maximum = committed + stack
    target = max(minimum, current + int(additional))
    # Do not accidentally turn an unavailable full raise into a short shove.
    if maximum < minimum or maximum <= current:
        return {"action": "call"} if state.get("amount_owed", 0) else {
            "action": "check"
        }
    target = int(math.ceil(target / 25.0) * 25)
    if target >= maximum:
        return {"action": "all_in"}
    return {"action": "raise", "amount": target}


def _opening_width(state, n):
    width = 0.24
    dealer = state.get("dealer_seat", state.get("button_seat"))
    players = state.get("players") or []
    if dealer is not None and players:
        seats = [_seat(p, i) for i, p in enumerate(players)
                 if isinstance(p, dict)]
        try:
            seats = sorted(seats)
            button = seats.index(dealer)
            hero = seats.index(state.get("seat_to_act"))
            offset = (hero - button) % len(seats)
            if offset == 0:
                width = 0.46
            elif offset == 1:
                width = 0.38
            elif offset == 2:
                width = 0.32
            else:
                distance_to_button = (button - hero) % len(seats)
                width = {1: 0.29, 2: 0.23}.get(distance_to_button, 0.18)
        except (ValueError, TypeError):
            pass
    if n <= 2:
        width = max(width, 0.40)
    return width


def _decide(state):
    start = time.monotonic()
    hero = state.get("your_cards", [])
    board = state.get("community_cards", [])
    if len(hero) != 2 or len(board) not in (0, 3, 4, 5):
        return {"action": "check" if state.get("can_check") else "fold"}
    if any(c not in _CARDS for c in list(hero) + list(board)):
        return {"action": "check" if state.get("can_check") else "fold"}
    if len(set(list(hero) + list(board))) != len(hero) + len(board):
        return {"action": "check" if state.get("can_check") else "fold"}

    stack = _number(state, "your_stack")
    owed = min(stack, _number(state, "amount_owed"))
    pot = max(1, _number(state, "pot"))
    current = _number(state, "current_bet")
    committed = _number(state, "your_bet_this_street")
    free = bool(state.get("can_check"))
    opponents = _opponents(state)
    n = max(1, len(opponents))
    pre = _percentile(*hero)

    if stack == 0:
        return {"action": "check" if free else "call"}

    if not board and current <= 100:
        width = _opening_width(state, n)
        limpers = max(0, (pot - 150) // 100)
        width = max(0.12, width - 0.025 * limpers)
        opening = max(0.0, min(1.0, (pre - (1.0 - width) + 0.035) / 0.07))
        opening *= 0.94
        if _RNG.random() < opening:
            return _raise(state, 150 + 100 * limpers)
        if free:
            return {"action": "check"}
        # Mix some small-blind completions and inexpensive overlimps.
        if owed <= 50 and pre > 0.38 and _RNG.random() < 0.55:
            return {"action": "call"}
        if limpers and pre > 0.67 and _RNG.random() < 0.25:
            return {"action": "call"}
        return {"action": "fold"}

    equity, rank = _distribution(
        state, hero, board, opponents, start + 0.70
    )
    price = owed / max(1, pot + owed)
    draw = _draw_score(hero, board)
    maximum = committed + stack
    can_raise = (
        maximum > current
        and maximum >= _number(state, "min_raise_to", current + 100)
    )

    if not board:
        raise_value = pre > 0.974 and equity > price + 0.10
        bluff = (
            hero[0][1] == hero[1][1]
            and any(c[0] == "A" for c in hero)
            and pre < 0.94
        )
        probability = 0.77 if raise_value else (
            0.10 if bluff and current <= 450 and n <= 2 else 0.0
        )
        if can_raise and _RNG.random() < probability:
            return _raise(state, 0.75 * (pot + owed))
        realization = 0.95 if pre > 0.96 else 0.82
        if owed >= stack:
            realization = 1.0
        margin = equity * realization - price
        call_probability = max(0.0, min(1.0, 0.5 + margin / 0.065))
        if pre < 0.55 and owed > 100:
            call_probability *= 0.25
        if free:
            return {"action": "check"}
        return {"action": "call" if _RNG.random() < call_probability else "fold"}

    river = len(board) == 5
    # Pick a public size before examining the hand's value/bluff role.
    size = _RNG.choices((1.0 / 3.0, 2.0 / 3.0, 1.0),
                        weights=(4, 5, 1) if not river else (2, 5, 3))[0]

    if free:
        value_cut = min(0.94, 0.78 + 0.035 * (n - 1))
        value_equity = min(0.85, 0.59 + 0.045 * (n - 1))
        value_rate = 0.76
        if rank >= value_cut and equity >= value_equity:
            if can_raise and _RNG.random() < value_rate:
                return _raise(state, size * pot)
        else:
            # Polarized river equilibrium: bluff/value = B / (P + B).
            # Earlier streets favor draws; multiway pots bluff less.
            bluff_mass = (1.0 - value_cut) * value_rate * size / (1.0 + size)
            bluff_region = 0.35
            bluff_rate = bluff_mass / bluff_region / n
            if not river:
                bluff_rate *= 0.40 + 0.90 * draw
            else:
                suits = [c[1] for c in board]
                nut_blocker = any(
                    c[0] == "A" and suits.count(c[1]) >= 3 for c in hero
                )
                bluff_rate *= 1.35 if nut_blocker else 0.85
            if rank < bluff_region and can_raise:
                if _RNG.random() < min(0.65, bluff_rate):
                    return _raise(state, size * pot)
        return {"action": "check"}

    # Raises use the same sizing for both value and semi-bluff holdings.
    strong = rank > 0.93 and equity > min(0.91, 0.76 + 0.025 * (n - 1))
    raise_probability = 0.57 if strong else 0.0
    if not strong and n == 1 and rank < 0.40:
        if not river and draw > 0.65 and equity > 0.23:
            raise_probability = 0.10
        elif river and any(c[0] == "A" for c in hero):
            raise_probability = 0.025
    if can_raise and _RNG.random() < raise_probability:
        return _raise(state, (2.0 / 3.0) * (pot + owed))

    # P includes the opponent's bet. Heads-up MDF is (P-B)/P.
    # Multiway, distribute the aggregate defense burden across defenders.
    prior_pot = max(1, pot - owed)
    required_defense = 1.0 - (
        owed / max(1.0, prior_pot + owed)
    ) ** (1.0 / n)
    cutoff = 1.0 - required_defense
    rank_defense = max(0.0, min(1.0, 0.5 + (rank - cutoff) / 0.14))

    realization = 1.0 if river or owed >= stack else (
        0.87 if n == 1 else 0.79
    )
    margin = equity * realization - price
    equity_defense = max(0.0, min(1.0, 0.5 + margin / 0.07))

    # MDF is a range heuristic, not an obligation to call negative-EV hands.
    if margin < -0.065:
        call_probability = 0.0
    elif margin > 0.075:
        call_probability = 1.0
    else:
        call_probability = 0.65 * equity_defense + 0.35 * rank_defense

    return {"action": "call" if _RNG.random() < call_probability else "fold"}


def decide(game_state: dict) -> dict:
    try:
        return _decide(game_state)
    except Exception:
        return {"action": "check" if game_state.get("can_check", False) else "fold"}
