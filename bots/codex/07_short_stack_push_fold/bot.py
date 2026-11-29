"""A conservative push/fold bot; no external dependencies or persistent state."""

from collections import Counter

RANKS = "23456789TJQKA"

# Earlier groups are stronger. Each entry describes a starting-hand class.
RANGES = [
    "AA KK",
    "QQ AKs",
    "JJ AKo AQs",
    "TT AQo AJs KQs",
    "99 ATs AJo KJs",
    "88 A9s A8s ATo KQo KTs QJs",
    "77 A7s A6s A5s A4s KJo QTs JTs",
    "66 A3s A2s A9o K9s QJo Q9s J9s T9s",
    "55 A8o A7o KTo K8s K7s QTo JTo T8s 98s",
    "44 A6o A5o A4o K9o K6s K5s Q8s J8s 97s 87s",
    "33 A3o A2o K8o K4s K3s K2s Q9o Q7s J9o T9o 86s 76s",
    "22 K7o K6o Q6s Q5s J7s T7s 96s 85s 75s 65s",
    "K5o K4o Q8o Q4s Q3s Q2s J8o J6s T8o 98o 95s 84s 74s 64s 54s",
    "K3o K2o Q7o Q6o J7o J5s T6s 97o 87o 76o 93s 83s 73s 63s 53s 43s",
]
HAND_TIER = {
    hand: tier
    for tier, group in enumerate(RANGES, 1)
    for hand in group.split()
}


def _integer(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _cards(values):
    result = []
    for card in values or []:
        if isinstance(card, str) and len(card) == 2:
            rank, suit = card[0].upper(), card[1].lower()
            if rank in RANKS and suit in "shdc":
                result.append((RANKS.index(rank) + 2, suit))
    return result


def _straight_high(ranks):
    ranks = set(ranks)
    if 14 in ranks:
        ranks.add(1)
    for high in range(14, 4, -1):
        if all(rank in ranks for rank in range(high - 4, high + 1)):
            return high
    return 0


def _strength(cards):
    """Comparable best-five-card rank, also usable on an incomplete board."""
    counts = Counter(rank for rank, suit in cards)
    descending = sorted(counts, reverse=True)
    suits = {}
    for rank, suit in cards:
        suits.setdefault(suit, []).append(rank)

    flush = next((r for r in suits.values() if len(r) >= 5), None)
    if flush:
        high = _straight_high(flush)
        if high:
            return (8, high)

    quads = sorted((r for r, n in counts.items() if n == 4), reverse=True)
    if quads:
        return (7, quads[0], max((r for r in descending if r != quads[0]), default=0))

    trips = sorted((r for r, n in counts.items() if n >= 3), reverse=True)
    pairs = sorted((r for r, n in counts.items() if n >= 2), reverse=True)
    if trips:
        other_pairs = [r for r in pairs if r != trips[0]]
        if other_pairs:
            return (6, trips[0], other_pairs[0])

    if flush:
        return (5, *sorted(flush, reverse=True)[:5])

    high = _straight_high(descending)
    if high:
        return (4, high)

    if trips:
        return (3, trips[0], *[r for r in descending if r != trips[0]][:2])

    if len(pairs) >= 2:
        return (
            2, pairs[0], pairs[1],
            max((r for r in descending if r not in pairs[:2]), default=0),
        )

    if pairs:
        return (1, pairs[0], *[r for r in descending if r != pairs[0]][:3])

    return (0, *descending[:5])


def _live_players(state):
    result = []
    for player in state.get("players", []) or []:
        if not isinstance(player, dict):
            continue
        status = str(player.get("status", "")).lower()
        if player.get("folded") or player.get("has_folded"):
            continue
        if player.get("is_active") is False:
            continue
        if status in {"folded", "out", "eliminated", "sitting_out"}:
            continue
        result.append(player)
    return result


def _position(state, players):
    """Use explicit button information when present; otherwise action history."""
    hero = _integer(state.get("seat_to_act"), -1)
    seats = sorted({
        _integer(p.get("seat", p.get("seat_id")), -1)
        for p in players
    } - {-1})

    button = state.get("button_seat", state.get("dealer_seat"))
    if button is None:
        for player in players:
            if player.get("is_button") or player.get("is_dealer"):
                button = player.get("seat", player.get("seat_id"))
                break

    if button is not None and hero in seats:
        button = _integer(button, -1)
        # Clockwise seat numbering is the usual engine convention.
        clockwise = sorted(seats, key=lambda seat: (seat <= button, seat))
        if len(clockwise) == 2:
            order = [button] + [s for s in clockwise if s != button]
        else:
            order = clockwise[2:] + clockwise[:2]
        if hero in order:
            behind = len(order) - order.index(hero) - 1
            return behind <= 3, behind <= 2

    acted = set()
    for entry in state.get("action_log", []) or []:
        if not isinstance(entry, dict):
            continue
        action = str(entry.get("action", "")).lower()
        if action in {"fold", "call", "check", "raise", "all_in", "all-in"}:
            acted.add(_integer(entry.get("seat"), -1))

    opponents = [s for s in seats if s != hero]
    if opponents:
        behind = sum(s not in acted for s in opponents)
    else:
        behind = max(0, 5 - len(acted - {hero}))

    return behind <= 3, behind <= 2


def _preflop(state, hole, stack, owed, pot, players):
    ranks = sorted((r for r, s in hole), reverse=True)
    name = RANKS[ranks[0] - 2] + RANKS[ranks[1] - 2]
    if ranks[0] != ranks[1]:
        name += "s" if hole[0][1] == hole[1][1] else "o"
    tier = HAND_TIER.get(name, 99)

    # Use the largest opposing stack: a short third player must not make
    # a shove into a deep opponent appear to be a short-stack decision.
    hero = _integer(state.get("seat_to_act"), -1)
    opposing = []
    for player in players:
        seat = _integer(player.get("seat", player.get("seat_id")), -1)
        if seat == hero:
            continue
        if "stack" in player or "chips" in player:
            chips = _integer(player.get("stack", player.get("chips")))
            bet = _integer(player.get(
                "bet_this_street", player.get("current_bet", 0)
            ))
            opposing.append(max(0, chips) + max(0, bet))

    invested = max(0, _integer(state.get("your_bet_this_street")))
    effective = stack + invested
    if opposing and max(opposing) > 0:
        effective = min(effective, max(opposing))
    bb = effective / 100.0

    if bb <= 4:
        cutoff = 10
    elif bb <= 7:
        cutoff = 8
    elif bb <= 10:
        cutoff = 6
    elif bb <= 15:
        cutoff = 5
    elif bb <= 22:
        cutoff = 4
    elif bb <= 35:
        cutoff = 3
    elif bb <= 55:
        cutoff = 2
    else:
        cutoff = 1

    late, blinds_only = _position(state, players)
    current = _integer(state.get("current_bet"))
    raised = current > 100
    callers = 0
    raises = 0
    for entry in state.get("action_log", []) or []:
        if not isinstance(entry, dict):
            continue
        action = str(entry.get("action", "")).lower()
        if action == "call":
            callers += 1
        elif action in {"raise", "all_in", "all-in"}:
            raises += 1

    if not raised:
        if late:
            cutoff += 1
        if blinds_only:
            cutoff += 2 if bb <= 15 else 1
        cutoff -= min(callers, 2)
    else:
        cutoff -= 1
        if current >= 0.4 * max(effective, 1):
            cutoff -= 1
        if raises >= 2:
            cutoff -= 1
        if callers >= 2:
            cutoff -= 1

    cutoff = max(1, min(14, cutoff))
    if tier <= cutoff:
        return {"action": "all_in"}

    if state.get("can_check", False):
        return {"action": "check"}

    # A nearly exhausted stack should not fold a decent hand for a tiny
    # fraction of the pot. Calling also avoids reopening the betting.
    if 0 < stack <= owed and stack / max(1, pot + stack) <= 0.18:
        if tier <= 10:
            return {"action": "call"}

    return {"action": "fold"}


def _postflop(state, hole, board, stack, owed, pot):
    cards = hole + board
    value = _strength(cards)
    board_value = _strength(board)
    category = value[0]
    hole_ranks = {r for r, s in hole}
    board_ranks = [r for r, s in board]
    top = max(board_ranks, default=14)
    spr = stack / max(100, pot)

    # Require improvement over a made hand already on the board.
    strong = category >= 4 and value > board_value
    if category == 3:
        strong = value[1] in hole_ranks
    elif category == 2:
        strong = value[1] in hole_ranks and value[2] in hole_ranks

    pocket = hole[0][0] == hole[1][0]
    overpair = pocket and hole[0][0] > top
    top_pair = top in hole_ranks and category == 1 and value[1] == top
    kicker = max((r for r in hole_ranks if r != top), default=0)

    if overpair and spr <= 2:
        strong = True
    if top_pair and kicker >= 11 and spr <= 1.25:
        strong = True

    flush_draw = False
    straight_outs = set()
    if len(board) < 5:
        suit_counts = Counter(s for r, s in cards)
        flush_draw = any(
            count == 4 and any(s == suit for r, s in hole)
            for suit, count in suit_counts.items()
        )
        ranks = {r for r, s in cards}
        if 14 in ranks:
            ranks.add(1)
        private_ranks = hole_ranks - set(board_ranks)
        if 14 in private_ranks:
            private_ranks.add(1)
        for high in range(5, 15):
            window = set(range(high - 4, high + 1))
            missing = window - ranks
            if len(missing) == 1 and window & private_ranks:
                rank = next(iter(missing))
                straight_outs.add(14 if rank == 1 else rank)

    open_draw = len(straight_outs) >= 2
    combo_draw = flush_draw and bool(straight_outs)
    draw_limit = 3.0 if combo_draw else 1.5 if flush_draw else 1.0
    good_draw = flush_draw or open_draw
    commit_draw = good_draw and spr <= draw_limit

    if strong or commit_draw:
        return {"action": "all_in"}
    if state.get("can_check", False):
        return {"action": "check"}
    return {"action": "fold"}


def decide(game_state: dict) -> dict:
    state = game_state if isinstance(game_state, dict) else {}
    safe = {"action": "check" if state.get("can_check", False) else "fold"}

    hole = _cards(state.get("your_cards"))
    board = _cards(state.get("community_cards"))
    if len(hole) != 2 or len(set(hole + board)) != len(hole + board):
        return safe

    stack = max(0, _integer(state.get("your_stack")))
    owed = max(0, _integer(state.get("amount_owed")))
    pot = max(0, _integer(state.get("pot")))
    if stack == 0:
        return safe

    street = state.get("street", "preflop")
    if street == "preflop":
        return _preflop(state, hole, stack, owed, pot, _live_players(state))

    expected = {"flop": 3, "turn": 4, "river": 5}
    if street not in expected or len(board) != expected[street]:
        return safe
    return _postflop(state, hole, board, stack, owed, pot)
