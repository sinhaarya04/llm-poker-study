import hashlib
import itertools
import random
import time
from collections import Counter

try:
    import eval7
except ImportError:
    eval7 = None


RANKS = "23456789TJQKA"
DECK = tuple(r + s for r in RANKS for s in "shdc")
CARD_OBJECTS = {c: eval7.Card(c) for c in DECK} if eval7 else {}
_memory = {"hand": None, "street": None, "raised_to": None}


def _straight_high(ranks):
    ranks = set(ranks)
    if 14 in ranks:
        ranks.add(1)
    for high in range(14, 4, -1):
        if all(r in ranks for r in range(high - 4, high + 1)):
            return high
    return 0


def _five(cards):
    ranks = [RANKS.index(c[0]) + 2 for c in cards]
    counts = Counter(ranks)
    groups = sorted(((n, r) for r, n in counts.items()), reverse=True)
    flush = len({c[1] for c in cards}) == 1
    straight = _straight_high(ranks)
    if flush and straight:
        return (8, straight)
    if groups[0][0] == 4:
        return (7, groups[0][1], groups[1][1])
    if groups[0][0] == 3 and groups[1][0] == 2:
        return (6, groups[0][1], groups[1][1])
    if flush:
        return (5, *sorted(ranks, reverse=True))
    if straight:
        return (4, straight)
    if groups[0][0] == 3:
        return (3, groups[0][1],
                *sorted((r for r in ranks if r != groups[0][1]), reverse=True))
    pairs = sorted((r for r, n in counts.items() if n == 2), reverse=True)
    if len(pairs) == 2:
        return (2, *pairs, next(r for r, n in counts.items() if n == 1))
    if pairs:
        return (1, pairs[0],
                *sorted((r for r in ranks if r != pairs[0]), reverse=True))
    return (0, *sorted(ranks, reverse=True))


def _rank(cards):
    if eval7:
        return eval7.evaluate([CARD_OBJECTS[c] for c in cards])
    return max(_five(c) for c in itertools.combinations(cards, 5))


def _opponents(state):
    players = state.get("players") or []
    active = []
    explicit_folds = {
        a.get("seat") for a in state.get("action_log", [])
        if str(a.get("action", "")).lower() == "fold"
    }
    for p in players:
        seat = p.get("seat", p.get("seat_id"))
        if seat == state["seat_to_act"] or seat in explicit_folds:
            continue
        status = str(p.get("status", "")).lower()
        if (p.get("folded", False) or p.get("is_folded", False)
                or p.get("in_hand") is False
                or p.get("is_active") is False
                or status in ("folded", "out", "eliminated", "sitting_out")):
            continue
        active.append(p)
    # Public player schemas vary; retain a conservative fallback.
    return max(1, min(5, len(active) if players else 2))


def _equity(hole, board, opponents, rng):
    remaining = [c for c in DECK if c not in hole and c not in board]
    missing = 5 - len(board)
    needed = missing + 2 * opponents
    wins = 0.0
    trials = 0
    deadline = time.perf_counter() + 0.20
    target = 240 if eval7 else 65
    while trials < target:
        if trials and time.perf_counter() >= deadline:
            break
        sample = rng.sample(remaining, needed)
        runout = board + sample[:missing]
        hero = _rank(hole + runout)
        tied = 1
        beaten = False
        for j in range(opponents):
            offset = missing + j * 2
            villain = _rank(sample[offset:offset + 2] + runout)
            if villain > hero:
                beaten = True
                break
            if villain == hero:
                tied += 1
        if not beaten:
            wins += 1.0 / tied
        trials += 1
    return wins / max(1, trials)


def _texture(hole, board):
    """Return draw quality, scare factor, made category, and blockers."""
    hr = [RANKS.index(c[0]) + 2 for c in hole]
    br = [RANKS.index(c[0]) + 2 for c in board]
    cards = hole + board
    ranks = set(hr + br)
    suits = Counter(c[1] for c in cards)
    board_suits = Counter(c[1] for c in board)
    flush_draw = any(
        suits[s] == 4 and any(c[1] == s for c in hole)
        for s in "shdc"
    )
    straight_out_ranks = []
    if not _straight_high(ranks):
        for r in range(2, 15):
            if r in ranks:
                continue
            high = _straight_high(ranks | {r})
            if high and not _straight_high(set(br) | {r}):
                straight_out_ranks.append(r)

    overcards = sum(r > max(br) for r in hr) if br else 0
    draw = (0.60 if flush_draw else 0.0)
    draw += min(0.55, 0.27 * len(straight_out_ranks))
    draw += 0.10 * overcards
    if len(board) >= 5:
        draw = 0.0

    paired = len(set(br)) < len(br)
    scare = 0.17 * paired
    scare += 0.20 * (max(br, default=0) >= 12)
    scare += 0.23 * (max(board_suits.values(), default=0) >= 3)
    connected = set(br)
    if 14 in connected:
        connected.add(1)
    scare += 0.15 * any(
        len(connected.intersection(range(low, low + 5))) >= 4
        for low in range(1, 11)
    )
    if len(board) >= 4:
        last = br[-1]
        scare += 0.22 * (last >= 12 and last > max(br[:-1]))
        scare += 0.16 * (board_suits[board[-1][1]] == 3)

    blockers = 0.0
    for c in hole:
        rank = RANKS.index(c[0]) + 2
        if rank == 14 and board_suits[c[1]] >= 3:
            blockers += 0.35
        elif rank >= 13 and board_suits[c[1]] >= 3:
            blockers += 0.15
    made = max(_five(c) for c in itertools.combinations(cards, 5))[0]
    return min(1.0, draw), min(1.0, scare), made, blockers


def decide(game_state):
    s = game_state
    hole = list(s["your_cards"])
    board = list(s.get("community_cards", []))
    street = s["street"]
    seat = s["seat_to_act"]
    stack = max(0, int(s["your_stack"]))
    own = max(0, int(s.get("your_bet_this_street", 0)))
    current = max(0, int(s.get("current_bet", 0)))
    owed = max(0, int(s.get("amount_owed", 0)))
    pot = max(1, int(s.get("pot", 0)))
    minimum = int(s.get("min_raise_to", current + 100))
    can_check = bool(s.get("can_check", owed == 0))
    log = s.get("action_log") or []

    seed_text = repr((s.get("hand_id"), street, seat, hole, board,
                      stack, pot, current, len(log)))
    seed = int.from_bytes(
        hashlib.blake2b(seed_text.encode(), digest_size=8).digest(), "big"
    )
    rng = random.Random(seed)

    if (_memory["hand"], _memory["street"]) != (s.get("hand_id"), street):
        _memory.update(hand=s.get("hand_id"), street=street, raised_to=None)

    reraised = (
        _memory["raised_to"] is not None
        and current > _memory["raised_to"]
        and owed > 0
    )
    # Same-street tracking survives repeated decisions in a persistent process.
    # Explicit street tags also support stateless engine invocation.
    our_raise_seen = False
    for a in log:
        if a.get("street") != street:
            continue
        action = str(a.get("action", "")).lower()
        if a.get("seat") == seat and action in ("raise", "bet", "all_in"):
            our_raise_seen = True
        elif our_raise_seen and action in ("raise", "all_in"):
            reraised = True

    def passive():
        return {"action": "check"} if can_check else {"action": "fold"}

    def call():
        return {"action": "check"} if can_check else {"action": "call"}

    def raise_to(total):
        maximum = own + stack
        if maximum <= current or maximum < minimum:
            return call() if can_check else passive()
        total = max(minimum, min(maximum, int(total)))
        _memory["raised_to"] = total
        if total == maximum:
            return {"action": "all_in"}
        return {"action": "raise", "amount": total}

    def bet(fraction):
        total = own + owed + int(fraction * (pot + owed))
        maximum = own + stack
        if total >= maximum * 0.88:
            total = maximum
        return raise_to(total)

    if stack <= 0:
        return passive()

    opponents = _opponents(s)
    equity = _equity(hole, board, opponents, rng)
    call_cost = min(owed, stack)
    price = call_cost / max(1, pot + call_cost)
    pressure = owed / max(1, pot)
    can_raise = own + stack >= minimum and own + stack > current
    multiway = 0.64 ** (opponents - 1)

    if street == "preflop":
        ranks = sorted((RANKS.index(c[0]) + 2 for c in hole), reverse=True)
        high, low = ranks
        pair = high == low
        suited = hole[0][1] == hole[1][1]
        gap = high - low
        premium = (pair and high >= 12) or (high == 14 and low == 13)
        strong = premium or (pair and high >= 10) or (
            high == 14 and low >= 11 and suited
        )
        playable = (
            pair or (high >= 12 and low >= 10)
            or (suited and gap <= 2 and low >= 5)
            or (suited and high == 14)
        )
        bluff_candidate = suited and (
            (high == 14 and low <= 5) or (gap <= 1 and low >= 6)
        )
        raised_pot = current > 100
        heavy = current >= 900 or pressure > 0.8

        if reraised:
            if premium and can_raise:
                return bet(0.85)
            if strong and equity > price + 0.13:
                return call()
            return passive()

        if premium and can_raise:
            return bet(0.85) if raised_pot else raise_to(300 + 45 * opponents)
        if raised_pot:
            if strong and can_raise and rng.random() < 0.80:
                return bet(0.80)
            if (bluff_candidate and not heavy and can_raise
                    and rng.random() < 0.25 * multiway):
                return bet(0.90)
            if playable and equity > price + (0.13 if heavy else 0.06):
                return call()
            return passive()

        open_frequency = 0.92 if playable else (
            0.28 if high >= 12 or (suited and gap <= 3) else 0.06
        )
        if can_raise and rng.random() < open_frequency:
            return raise_to(275 + max(0, pot - 150) * 0.65)
        if can_check:
            return passive()
        if playable and equity > price + 0.04:
            return call()
        return passive()

    draw, scare, made, blockers = _texture(hole, board)
    river = street == "river"
    # Uniform-card equity is optimistic against bets; discount for pressure.
    adjusted = max(0.0, equity - (0.05 + min(0.12, pressure * 0.10)
                                if owed else 0.0))
    value_threshold = 0.69 if opponents == 1 else 0.74
    value = adjusted >= value_threshold
    strong_value = adjusted >= 0.85

    if reraised:
        # Stop bluffing immediately; continue draws only at a sound price.
        if strong_value and can_raise:
            return bet(0.90)
        margin = 0.12 if river else 0.10
        if adjusted >= price + margin:
            return call()
        return passive()

    if value:
        if can_raise and rng.random() < (0.94 if strong_value else 0.83):
            return bet(0.78 if river else 0.65 + 0.18 * draw)
        return call()

    if can_check:
        # Weak showdown hands and draws supply most of the bluff range.
        weak_showdown = made == 0 or equity < 0.32
        if river:
            bluff_frequency = (
                (0.13 + 0.27 * scare + blockers) * multiway
                if weak_showdown else 0.02 * multiway
            )
        else:
            bluff_frequency = (
                0.10 + 0.64 * draw + 0.22 * scare + 0.15 * blockers
            ) * multiway
            if made >= 1 and draw < 0.25 and equity >= 0.35:
                bluff_frequency *= 0.35
        if can_raise and rng.random() < min(0.83, bluff_frequency):
            return bet(0.72 if river else 0.52 + 0.20 * scare)
        return passive()

    # Favor semi-bluff raises against modest bets, preserving fold equity.
    room = stack > owed + 0.50 * (pot + owed)
    if can_raise and room and pressure <= 0.65:
        if not river and draw >= 0.35:
            frequency = (0.22 + 0.42 * draw + 0.12 * scare) * multiway
            if rng.random() < frequency:
                return bet(0.72)
        elif river and made <= 1 and blockers >= 0.15:
            if rng.random() < 0.12 * multiway:
                return bet(0.90)

    margin = 0.06 if opponents == 1 else 0.09
    if adjusted >= price + margin:
        return call()
    return passive()
