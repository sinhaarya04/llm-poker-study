import itertools
import random
import time
from collections import Counter

_RANKS = "23456789TJQKA"
_DECK = tuple(range(52))
_HAND_CACHE = {}
_RNG = random.Random()


def _card(text):
    return _RANKS.index(text[0].upper()) * 4 + "shdc".index(text[1].lower())


def _rank(card):
    return card // 4 + 2


def _straight(ranks):
    ranks = set(ranks)
    if 14 in ranks:
        ranks.add(1)
    for high in range(14, 5 - 1, -1):
        if all(r in ranks for r in range(high - 4, high + 1)):
            return high
    return 0


def _evaluate(cards):
    """Comparable five-card strength, computed directly from 5–7 cards."""
    counts = Counter(_rank(c) for c in cards)
    ranks = sorted(counts, reverse=True)
    suits = [[] for _ in range(4)]
    for card in cards:
        suits[card % 4].append(_rank(card))

    flush = next((sorted(s, reverse=True) for s in suits if len(s) >= 5), None)
    if flush:
        high = _straight(flush)
        if high:
            return (8, high)

    quads = sorted((r for r in ranks if counts[r] == 4), reverse=True)
    if quads:
        return (7, quads[0], max(r for r in ranks if r != quads[0]))

    trips = sorted((r for r in ranks if counts[r] >= 3), reverse=True)
    if trips:
        pairs = [r for r in ranks if r != trips[0] and counts[r] >= 2]
        if pairs:
            return (6, trips[0], max(pairs))

    if flush:
        return (5,) + tuple(flush[:5])

    high = _straight(ranks)
    if high:
        return (4, high)

    if trips:
        return (3, trips[0]) + tuple(r for r in ranks if r != trips[0])[:2]

    pairs = sorted((r for r in ranks if counts[r] >= 2), reverse=True)
    if len(pairs) >= 2:
        kicker = max(r for r in ranks if r not in pairs[:2])
        return (2, pairs[0], pairs[1], kicker)
    if pairs:
        return (1, pairs[0]) + tuple(r for r in ranks if r != pairs[0])[:3]
    return (0,) + tuple(ranks[:5])


def _preflop_score(high, low, suited):
    if high == low:
        return 46.0 + 2.5 * high
    gap = high - low - 1
    return (
        32.0 + 2.0 * high + 0.9 * low
        + (3.0 if suited else 0.0)
        + (1.5 if gap == 0 else 0.0)
        - min(6.0, 1.2 * max(0, gap))
        + (1.0 if high == 14 and suited and low <= 5 else 0.0)
    )


def _build_ranges():
    classes = []
    for high in range(2, 15):
        for low in range(2, high + 1):
            for suited in ((False,) if high == low else (False, True)):
                weight = 6 if high == low else (4 if suited else 12)
                classes.append(
                    (_preflop_score(high, low, suited), high, low, suited, weight)
                )
    classes.sort(reverse=True)
    result = {}
    seen = 0
    for _, high, low, suited, weight in classes:
        result[(high, low, suited)] = (seen + weight / 2.0) / 1326.0
        seen += weight
    return result


_PERCENTILES = _build_ranges()


def _percentile(cards):
    high, low = sorted((_rank(c) for c in cards), reverse=True)
    suited = high != low and cards[0] % 4 == cards[1] % 4
    return _PERCENTILES[(high, low, suited)]


def _seat(player, default=None):
    for key in ("seat", "seat_id", "seat_index", "id"):
        value = player.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return default


def _action(entry):
    return str(entry.get("action", "")).lower().replace("-", "_").replace(" ", "_")


def _table(state):
    hero = int(state["seat_to_act"])
    players = state.get("players", [])
    seats = [_seat(p, i) for i, p in enumerate(players) if isinstance(p, dict)]
    seats = sorted(set(seats + [hero]))
    return hero, seats, players


def _position(state, hero, seats):
    """
    Seat numbers are assumed to increase clockwise.

    With no dealer field, the first voluntary preflop actor identifies UTG.
    Explicit blind entries improve this inference. An empty preflop log is
    treated as the first decision of the hand. Incomplete logs are inherently
    ambiguous; use a conservative middle-position fallback.
    """
    key = str(state.get("hand_id", ""))
    cached = _HAND_CACHE.get(key)
    if cached and cached[0] == tuple(seats):
        return cached[1]

    n = len(seats)
    log = state.get("action_log", [])
    dealer = None

    for entry in log:
        seat = entry.get("seat")
        if seat not in seats:
            continue
        action = _action(entry)
        index = seats.index(seat)
        if action in ("small_blind", "post_small_blind", "sb"):
            dealer = seats[index if n == 2 else (index - 1) % n]
            break
        if action in ("big_blind", "post_big_blind", "bb"):
            dealer = seats[(index - 1 if n == 2 else index - 2) % n]
            break

    voluntary = {"fold", "check", "call", "raise", "bet", "all_in", "allin"}
    if dealer is None:
        first = next(
            (e["seat"] for e in log
             if e.get("seat") in seats and _action(e) in voluntary),
            None,
        )
        if first is None and state.get("street") == "preflop":
            first = hero
        if first is not None:
            index = seats.index(first)
            dealer = seats[index if n == 2 else (index - 3) % n]

    if dealer is None:
        dealer = seats[(seats.index(hero) + 2) % n]

    if len(_HAND_CACHE) >= 512:
        _HAND_CACHE.clear()
    _HAND_CACHE[key] = (tuple(seats), dealer)
    return dealer


def _opponents(state, hero, seats, players):
    folded = {
        e.get("seat") for e in state.get("action_log", [])
        if _action(e) == "fold"
    }
    all_in = {
        e.get("seat") for e in state.get("action_log", [])
        if _action(e) in ("all_in", "allin")
    }
    for i, player in enumerate(players):
        if not isinstance(player, dict):
            continue
        seat = _seat(player, i)
        status = str(player.get("status", "")).lower()
        if player.get("folded") or status in ("folded", "out", "eliminated", "sitting_out"):
            folded.add(seat)
        if player.get("all_in") or status in ("all_in", "allin"):
            all_in.add(seat)

    opponents = [s for s in seats if s != hero and s not in folded]
    actors = [s for s in opponents if s not in all_in]
    return opponents, actors


def _equity(hole, board, count):
    """Bounded Monte Carlo evaluation; no external dependencies."""
    count = max(1, min(5, count))
    known = set(hole + board)
    deck = [c for c in _DECK if c not in known]
    missing = 5 - len(board)
    deadline = time.perf_counter() + 0.16
    score = 0.0
    samples = 0
    target = 300 if count == 1 else 200

    for i in range(target):
        if i % 8 == 0 and time.perf_counter() >= deadline:
            break
        draw = _RNG.sample(deck, missing + 2 * count)
        complete = board + draw[:missing]
        ours = _evaluate(hole + complete)
        ties = 1
        lost = False
        for j in range(count):
            start = missing + 2 * j
            theirs = _evaluate(draw[start:start + 2] + complete)
            if theirs > ours:
                lost = True
                break
            if theirs == ours:
                ties += 1
        if not lost:
            score += 1.0 / ties
        samples += 1

    return score / samples if samples else 0.0


def _decide(state):
    hero, seats, players = _table(state)
    n = len(seats)
    if n < 2:
        return {"action": "check"} if state.get("can_check") else {"action": "fold"}

    dealer = _position(state, hero, seats)
    distance = (seats.index(hero) - seats.index(dealer)) % n
    button = distance == 0
    small_blind = distance == 1 if n > 2 else button
    big_blind = distance == 2 if n > 2 else not button

    stack = max(0, int(state.get("your_stack", 0)))
    invested = max(0, int(state.get("your_bet_this_street", 0)))
    current = max(0, int(state.get("current_bet", 0)))
    owed = max(0, int(state.get("amount_owed", 0)))
    cost = min(stack, owed)
    pot = max(0, int(state.get("pot", 0)))
    minimum = max(current + 1, int(state.get("min_raise_to", current + 100)))
    maximum = invested + stack
    free = bool(state.get("can_check", owed == 0))
    hole = [_card(c) for c in state.get("your_cards", [])]
    board = [_card(c) for c in state.get("community_cards", [])]

    def passive():
        return {"action": "check" if free else "call"}

    def decline():
        return {"action": "check" if free else "fold"}

    def raise_to(amount):
        if maximum <= current or maximum < minimum:
            return passive()
        target = min(maximum, max(minimum, int(amount)))
        if target >= maximum:
            return {"action": "all_in"}
        return {"action": "raise", "amount": target}

    if len(hole) != 2 or stack == 0:
        return passive()

    opponents, actors = _opponents(state, hero, seats, players)
    # Postflop order starts immediately clockwise of the dealer.
    order = lambda seat: (seats.index(seat) - seats.index(dealer) - 1) % n
    in_position = all(order(hero) > order(s) for s in actors)
    log = state.get("action_log", [])
    percentile = _percentile(hole)

    if state.get("street") == "preflop":
        if button:
            opening = 0.52 if n == 2 else 0.46
        elif small_blind:
            opening = 0.32
        elif big_blind:
            opening = 0.27
        else:
            # UTG through cutoff: sharply widen as fewer players remain.
            opening = {3: 0.12, 4: 0.19, 5: 0.30}.get(distance, 0.16)
            if n < 6:
                opening += 0.04 * (6 - n)

        raises = sum(_action(e) in ("raise", "bet", "all_in", "allin") for e in log)
        limpers = sum(_action(e) == "call" for e in log)
        unopened = current <= 100 and raises == 0
        late = button or (not small_blind and not big_blind and distance == n - 1)

        if unopened:
            if free and big_blind:
                if percentile <= 0.08:
                    return raise_to(400 + 100 * limpers)
                return passive()

            limit = opening * (0.78 if limpers else 1.0)
            if percentile > limit:
                return decline()

            if stack <= 1200:
                shove_limit = min(limit, 0.26 if late else 0.13)
                if percentile <= shove_limit:
                    return {"action": "all_in"}
                return decline()

            size = 225 if button else 250
            if small_blind:
                size = 325
            size += 100 * limpers
            if limpers and not in_position:
                size += 100
            return raise_to(size)

        price = cost / max(1, pot + cost)
        short = maximum <= 1500
        if short:
            shove_limit = 0.065 if current > 500 else (0.13 if late else 0.09)
            if percentile <= shove_limit:
                return {"action": "all_in"}
            if big_blind and price <= 0.18 and percentile <= 0.24:
                return passive()
            return decline()

        # Premiums continue against pressure; speculative calls depend on position.
        if percentile <= 0.018:
            return raise_to(max(current * (3.0 if in_position else 3.7), minimum))

        if raises >= 2 or current >= 1000:
            if percentile <= (0.055 if in_position else 0.035) and cost <= stack * 0.22:
                return passive()
            return decline()

        three_bet = 0.065 if button else (0.045 if in_position else 0.035)
        if percentile <= three_bet:
            return raise_to(current * (3.0 if in_position else 3.8))

        call_limit = 0.20 if button else (0.15 if in_position else 0.095)
        if big_blind and current <= 300:
            call_limit = 0.31 if price < 0.25 else 0.23
        if small_blind and n > 2:
            call_limit = 0.085
        if percentile <= call_limit and cost <= stack * 0.12 and price <= 0.34:
            return passive()
        return decline()

    if len(board) not in (3, 4, 5):
        return decline()

    equity = _equity(hole, board, len(opponents))
    street = state.get("street")
    strength = _evaluate(hole + board)[0]
    multiway = len(opponents) > 1

    if owed:
        price = cost / max(1, pot + cost)
        # Random-hand equity overstates strength against a betting range.
        discount = 0.07 if street == "flop" else 0.11
        discount += 0.035 if not in_position else 0.0
        discount += 0.04 if multiway else 0.0
        discount += 0.04 if owed > pot * 0.65 else 0.0
        adjusted = max(0.0, equity - discount)
        value_threshold = 0.84 if multiway else 0.79

        if equity >= value_threshold and strength >= 2:
            # Out of position, preserve a substantial check/call component.
            if in_position or equity > 0.93 or cost >= stack * 0.30:
                return raise_to(current + max(minimum - current, int((pot + cost) * 0.7)))
        if adjusted >= price + (0.015 if in_position else 0.045):
            return passive()
        return decline()

    if not actors:
        return passive()

    if not in_position:
        # Let position drive the default: check to players behind us.
        if equity > 0.93 and strength >= 3 and _RNG.random() < 0.25:
            return raise_to(max(100, pot * 0.60))
        return passive()

    threshold = (0.65 if multiway else 0.56) + (0.05 if street == "river" else 0.0)
    if equity >= threshold:
        fraction = 0.65 if equity > 0.82 else 0.45
        return raise_to(max(100, pot * fraction))

    # Selective last-to-act steals, with much less bluffing into several players.
    paired_board = len({_rank(c) for c in board}) < len(board)
    suit_counts = Counter(c % 4 for c in board)
    dry = max(suit_counts.values()) < 3 and not paired_board
    bluff_rate = 0.18 if button else 0.11
    if multiway:
        bluff_rate *= 0.20
    if street == "river":
        bluff_rate *= 0.35
    if dry and equity >= 0.20 and stack > pot * 0.6 and _RNG.random() < bluff_rate:
        return raise_to(max(100, pot * 0.38))
    return passive()


def decide(game_state: dict) -> dict:
    try:
        return _decide(game_state)
    except Exception:
        return {"action": "check"} if game_state.get("can_check", False) else {"action": "fold"}
