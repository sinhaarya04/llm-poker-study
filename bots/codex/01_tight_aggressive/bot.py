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
BB = 100


def _rank(card):
    return RANKS.index(card[0]) + 2


def _five(cards):
    ranks = [_rank(c) for c in cards]
    counts = Counter(ranks)
    groups = sorted(((n, r) for r, n in counts.items()), reverse=True)
    unique = set(ranks)
    if 14 in unique:
        unique.add(1)
    straight = next(
        (r for r in range(14, 4, -1)
         if all(v in unique for v in range(r - 4, r + 1))),
        0,
    )
    flush = len({c[1] for c in cards}) == 1
    descending = tuple(sorted(ranks, reverse=True))
    if flush and straight:
        return (8, straight)
    if groups[0][0] == 4:
        return (7, groups[0][1], groups[1][1])
    if groups[0][0] == 3 and groups[1][0] == 2:
        return (6, groups[0][1], groups[1][1])
    if flush:
        return (5,) + descending
    if straight:
        return (4, straight)
    if groups[0][0] == 3:
        return (3, groups[0][1]) + tuple(
            sorted((r for r in ranks if r != groups[0][1]), reverse=True)
        )
    pairs = sorted((r for r, n in counts.items() if n == 2), reverse=True)
    if len(pairs) == 2:
        return (2,) + tuple(pairs) + (
            max(r for r in ranks if r not in pairs),
        )
    if pairs:
        return (1, pairs[0]) + tuple(
            sorted((r for r in ranks if r != pairs[0]), reverse=True)
        )
    return (0,) + descending


def _best(cards):
    return max(_five(c) for c in itertools.combinations(cards, 5))


def _hand_name(cards):
    a, b = sorted(cards, key=_rank, reverse=True)
    if a[0] == b[0]:
        return a[0] + b[0]
    return a[0] + b[0] + ("s" if a[1] == b[1] else "o")


def _position(state):
    seat = state.get("seat_to_act")
    for player in state.get("players", []):
        if player.get("seat", player.get("seat_id")) != seat:
            continue
        value = str(player.get("position", player.get("pos", ""))).upper()
        if value in ("BTN", "BU", "BUTTON", "CO", "CUTOFF"):
            return "late"
        if value in ("SB", "BB", "SMALL_BLIND", "BIG_BLIND"):
            return "blind"
        if value in ("UTG", "EP", "EARLY"):
            return "early"
        if player.get("is_dealer", player.get("is_button", False)):
            return "late"
    return "middle"


def _opponents(state):
    hero = state.get("seat_to_act")
    folded = {
        entry.get("seat")
        for entry in state.get("action_log", [])
        if str(entry.get("action", "")).lower() == "fold"
    }
    count = 0
    for player in state.get("players", []):
        seat = player.get("seat", player.get("seat_id"))
        if seat == hero or seat in folded:
            continue
        status = str(player.get("status", "")).lower()
        if player.get("folded", player.get("has_folded", False)):
            continue
        if player.get("in_hand") is False:
            continue
        if status in ("folded", "out", "sitting_out", "eliminated"):
            continue
        count += 1
    return max(1, min(5, count or 1))


def _range_strength(cards):
    high, low = sorted((_rank(c) for c in cards), reverse=True)
    suited = cards[0][1] == cards[1][1]
    if high == low:
        return 40 + high * 3
    gap = high - low
    return (
        high * 2 + low
        + (5 if suited else 0)
        + (4 if gap == 1 else 2 if gap == 2 else 0)
        + (3 if high == 14 else 0)
    )


def _equity(hole, board, opponents, facing_bet, rng):
    """Sample plausible ranges, with bounded work and conservative adjustments."""
    known = set(hole + board)
    deck = [c for c in DECK if c not in known]
    deadline = time.perf_counter() + 0.35
    target = 240 if eval7 is not None else 65
    encoded = {c: eval7.Card(c) for c in DECK} if eval7 else None

    def evaluate(cards):
        if encoded is not None:
            return eval7.evaluate([encoded[c] for c in cards])
        return _best(cards)

    wins = 0.0
    trials = 0
    threshold =  forty_two = 42
    if facing_bet:
        threshold = 47

    while trials < target:
        if trials and time.perf_counter() >= deadline:
            break
        remaining = list(deck)
        hands = []
        for _ in range(opponents):
            selected = None
            for _ in range(14):
                candidate = rng.sample(remaining, 2)
                if _range_strength(candidate) >= threshold:
                    selected = candidate
                    break
            if selected is None:
                selected = candidate
            for card in selected:
                remaining.remove(card)
            hands.append(selected)

        runout = board + rng.sample(remaining, 5 - len(board))
        hero_score = evaluate(hole + runout)
        scores = [evaluate(hand + runout) for hand in hands]
        best_other = max(scores)
        if hero_score > best_other:
            wins += 1.0
        elif hero_score == best_other:
            wins += 1.0 / (1 + sum(s == hero_score for s in scores))
        trials += 1

    equity = wins / max(1, trials)
    # Starting ranges do not fully describe a bettor's post-flop range.
    if facing_bet:
        equity -= 0.06 + 0.015 * (opponents - 1)
    return max(0.0, min(1.0, equity))


EARLY = set("88 99 TT JJ QQ KK AA ATs AJs AQs AKs KJs KQs QJs AQo AKo".split())
MIDDLE = EARLY | set("66 77 A9s KTs QTs JTs AJo KQo".split())
LATE = MIDDLE | set(
    "44 55 A2s A3s A4s A5s A6s A7s A8s K9s Q9s J9s T9s 98s ATo KJo QJo".split()
)
PREMIUM = {"AA", "KK", "QQ", "AKs", "AKo"}


def _decide(state):
    hole = list(state.get("your_cards", []))
    board = list(state.get("community_cards", []))
    if len(hole) != 2 or any(c not in DECK for c in hole + board):
        return {"action": "check"} if state.get("can_check") else {"action": "fold"}
    if len(set(hole + board)) != len(hole + board):
        return {"action": "check"} if state.get("can_check") else {"action": "fold"}

    stack = max(0, int(state.get("your_stack", 0)))
    invested = max(0, int(state.get("your_bet_this_street", 0)))
    owed = max(0, int(state.get("amount_owed", 0)))
    pot = max(1, int(state.get("pot", 0)))
    current = max(0, int(state.get("current_bet", 0)))
    minimum = max(current + 1, int(state.get("min_raise_to", current + BB)))
    can_check = bool(state.get("can_check", owed == 0))
    opponents = _opponents(state)
    name = _hand_name(hole)
    rng = random.Random(
        repr((state.get("hand_id"), hole, board, pot, owed, invested))
    )

    def passive(call=False):
        if can_check:
            return {"action": "check"}
        return {"action": "call"} if call and stack > 0 else {"action": "fold"}

    def raise_to(total, premium=False, fallback_call=False):
        total = max(minimum, int(total))
        additional = total - invested
        # A failed raise should not turn into an unintended stack commitment.
        if additional <= owed or stack <= owed:
            return passive(fallback_call)
        if additional >= stack:
            return {"action": "all_in"} if premium else passive(fallback_call)
        if additional > 0.55 * stack and not premium:
            return passive(fallback_call)
        return {"action": "raise", "amount": total}

    if not board:
        position = _position(state)
        opening = {
            "early": EARLY,
            "middle": MIDDLE,
            "late": LATE,
            "blind": MIDDLE,
        }[position]
        if name not in opening:
            return passive()

        premium = name in PREMIUM
        if current <= BB:
            if stack <= 15 * BB:
                if premium:
                    return {"action": "all_in"}
                if stack <= 8 * BB:
                    return passive()
            limpers = sum(
                str(entry.get("action", "")).lower() == "call"
                for entry in state.get("action_log", [])
            )
            size = (2.5 + min(4, limpers)) * BB
            if position == "blind":
                size += BB
            return raise_to(size, premium=premium)

        if name in ("AA", "KK"):
            return raise_to(
                max(current * 3.3, current + pot),
                premium=True,
                fallback_call=True,
            )

        # Do not repeatedly re-raise QQ/AK against deep-stack strength.
        if premium:
            if owed >= 0.55 * stack or current > 15 * BB:
                affordable = stack + invested <= 40 * BB
                return passive(affordable)
            if invested > BB and current > invested * 1.4:
                return passive(owed <= 0.18 * stack)
            return raise_to(
                current * (3.5 if position == "blind" else 3.0),
                premium=stack + invested <= 40 * BB,
                fallback_call=owed <= 0.15 * stack,
            )

        if current > 5 * BB or owed > 0.10 * stack:
            return passive()
        if name in ("JJ", "TT", "AQs", "AJs", "KQs"):
            if name in ("JJ", "AQs") and invested <= BB and opponents <= 2:
                return raise_to(current * 3.2, fallback_call=True)
            return passive(True)
        if len(name) == 2 and int(RANKS.index(name[0])) >= RANKS.index("6"):
            return passive(owed <= stack / 18 and owed <= 3 * BB)
        return passive()

    if len(board) not in (3, 4, 5):
        return passive()

    all_cards = hole + board
    score = _best(all_cards)
    category = score[0]
    board_score = _best(board) if len(board) == 5 else None
    plays_board = board_score is not None and score == board_score
    board_ranks = [_rank(c) for c in board]
    hole_ranks = [_rank(c) for c in hole]
    board_counts = Counter(board_ranks)
    suits = Counter(c[1] for c in board)
    max_board_suit = max(suits.values())
    paired_board = max(board_counts.values()) >= 2

    overpair = hole_ranks[0] == hole_ranks[1] and hole_ranks[0] > max(board_ranks)
    top_pair = (
        category == 1
        and max(board_ranks) in hole_ranks
        and board_counts[max(board_ranks)] == 1
    )
    kicker = max((r for r in hole_ranks if r != max(board_ranks)), default=0)
    good_pair = overpair or (top_pair and kicker >= 11)
    own_two_pair = (
        category == 2 and hole_ranks[0] != hole_ranks[1]
        and all(r in board_ranks for r in hole_ranks)
    )
    set_hand = (
        category == 3 and hole_ranks[0] == hole_ranks[1]
        and board_counts[hole_ranks[0]] == 1
    )
    trips = category == 3 and not plays_board and score[1] in hole_ranks
    straight = category == 4 and not plays_board
    flush = category == 5 and not plays_board

    flush_suit = max(suits, key=suits.get)
    flush_hole = max(
        (_rank(c) for c in hole if c[1] == flush_suit), default=0
    )
    premium = (
        (category >= 6 and not plays_board)
        or (flush and (max_board_suit <= 3 or flush_hole >= 13))
        or (straight and not paired_board and max_board_suit < 3)
        or (set_hand and not paired_board and max_board_suit < 3)
    )

    flush_draw = False
    straight_outs = 0
    if len(board) < 5:
        counts = Counter(c[1] for c in all_cards)
        flush_draw = any(
            n == 4 and any(c[1] == suit for c in hole)
            for suit, n in counts.items()
        )
        ranks = {_rank(c) for c in all_cards}
        if 14 in ranks:
            ranks.add(1)
        outs = set()
        for high in range(5, 15):
            window = set(range(high - 4, high + 1))
            missing = window - ranks
            if len(missing) == 1 and any(
                r in window or (r == 14 and 1 in window) for r in hole_ranks
            ):
                outs.add(14 if next(iter(missing)) == 1 else next(iter(missing)))
        straight_outs = 4 * len(outs)
    strong_draw = flush_draw or straight_outs >= 8

    equity = _equity(hole, board, opponents, owed > 0, rng)
    wet = max_board_suit >= 2 or (
        len(set(board_ranks)) >= 3 and max(board_ranks) - min(board_ranks) <= 5
    )
    strong_made = not plays_board and (
        own_two_pair or trips or set_hand or category >= 4
    )

    if owed:
        cost = min(owed, stack)
        pot_odds = cost / (pot + cost)
        large = owed >= 0.65 * pot
        stack_risk = cost >= 0.55 * stack

        if plays_board:
            return passive(equity > pot_odds + 0.12 and not stack_risk)
        if stack_risk and (not premium or equity < max(0.64, pot_odds + 0.14)):
            return passive()
        if large and not strong_made:
            if not strong_draw or equity < pot_odds + 0.13:
                return passive()
        if max_board_suit >= 4 and category < 5:
            return passive()
        if not (strong_made or good_pair or strong_draw):
            return passive()

        margin = 0.05 + 0.025 * (opponents - 1)
        if equity < pot_odds + margin:
            return passive()

        if premium and equity >= 0.73:
            return raise_to(
                current + max(current * 2, 0.65 * (pot + cost)),
                premium=True,
                fallback_call=True,
            )
        if (
            strong_draw and len(board) == 3 and opponents == 1
            and equity > 0.59 and cost < 0.08 * stack
            and rng.random() < 0.25
        ):
            return raise_to(
                current + 0.65 * (pot + cost),
                fallback_call=True,
            )
        return passive(True)

    if plays_board:
        return passive()

    value_threshold = 0.57 + 0.035 * (opponents - 1)
    value_bet = (
        (strong_made and equity >= value_threshold)
        or (good_pair and equity >= value_threshold + 0.03)
    )
    if value_bet:
        fraction = 0.70 if wet or strong_made else 0.50
        if len(board) == 5 and not premium:
            fraction = 0.45
        return raise_to(
            invested + max(BB, pot * fraction),
            premium=premium and equity >= 0.72,
        )

    if (
        strong_draw and len(board) < 5 and opponents <= 2
        and equity >= (0.43 if opponents == 1 else 0.54)
    ):
        return raise_to(invested + max(BB, 0.55 * pot))

    # Occasional small continuation bet with overcards on a dry heads-up flop.
    hero = state.get("seat_to_act")
    aggressors = [
        entry.get("seat")
        for entry in state.get("action_log", [])
        if str(entry.get("action", "")).lower() in ("raise", "bet", "all_in")
    ]
    if (
        len(board) == 3 and opponents == 1 and not wet
        and aggressors and aggressors[-1] == hero
        and min(hole_ranks) > max(board_ranks)
        and equity > 0.40 and rng.random() < 0.35
    ):
        return raise_to(invested + max(BB, 0.33 * pot))
    return passive()


def decide(game_state: dict) -> dict:
    try:
        return _decide(game_state)
    except Exception:
        return (
            {"action": "check"}
            if game_state.get("can_check", False)
            else {"action": "fold"}
        )
