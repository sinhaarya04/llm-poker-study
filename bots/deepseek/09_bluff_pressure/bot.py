import random
from collections import Counter

RANKS = "23456789TJQKA"
RANK_VAL = {r: i for i, r in enumerate(RANKS)}

def _rank(card):
    return card[0]

def _suit(card):
    return card[1]

def _num(card):
    return RANK_VAL[_rank(card)]

def _hand_strength_preflop(cards):
    r1, r2 = _num(cards[0]), _num(cards[1])
    s1, s2 = _suit(cards[0]), _suit(cards[1])
    hi, lo = max(r1, r2), min(r1, r2)
    suited = s1 == s2
    pair = r1 == r2
    gap = hi - lo
    if pair:
        return 0.5 + min(hi, 12) / 26.0
    score = 0.0
    score += hi / 14.0 * 0.45
    score += lo / 14.0 * 0.20
    if suited:
        score += 0.12
    if gap == 1:
        score += 0.10
    elif gap == 2:
        score += 0.05
    elif gap >= 4:
        score -= 0.08
    if hi == 12:
        score += 0.10
    if hi >= 10 and lo >= 10:
        score += 0.08
    return score

def _evaluate(cards):
    """Return (category, tiebreak) for 5-7 card hand.
    Categories: 8=SF,7=quads,6=FH,5=flush,4=straight,3=trips,2=2pair,1=pair,0=high
    """
    if not cards:
        return (0, (0,))
    nums = sorted((_num(c) for c in cards), reverse=True)
    suits = [_suit(c) for c in cards]
    suit_counts = Counter(suits)
    flush_suit = None
    for s, cnt in suit_counts.items():
        if cnt >= 5:
            flush_suit = s
            break
    rank_counts = Counter(nums)
    # Straight flush
    if flush_suit:
        f_nums = sorted(set(_num(c) for c in cards if _suit(c) == flush_suit), reverse=True)
        sf = _straight_high(f_nums)
        if sf is not None:
            return (8, (sf,))
    # Quads
    quads = [r for r, c in rank_counts.items() if c >= 4]
    if quads:
        q = max(quads)
        kicker = max((r for r in nums if r != q), default=0)
        return (7, (q, kicker))
    # Full house
    trips = sorted([r for r, c in rank_counts.items() if c >= 3], reverse=True)
    if trips:
        t = trips[0]
        pairs = [r for r, c in rank_counts.items() if c >= 2 and r != t]
        if pairs:
            p = max(pairs)
            return (6, (t, p))
    # Flush
    if flush_suit:
        f_nums = sorted((_num(c) for c in cards if _suit(c) == flush_suit), reverse=True)[:5]
        return (5, tuple(f_nums))
    # Straight
    sh = _straight_high(nums)
    if sh is not None:
        return (4, (sh,))
    # Trips
    if trips:
        t = trips[0]
        kickers = sorted((r for r in nums if r != t), reverse=True)[:2]
        return (3, (t, kickers[0] if kickers else 0, kickers[1] if len(kickers) > 1 else 0))
    # 2 pair
    pairs_sorted = sorted([r for r, c in rank_counts.items() if c >= 2], reverse=True)
    if len(pairs_sorted) >= 2:
        p1, p2 = pairs_sorted[0], pairs_sorted[1]
        kicker = max((r for r in nums if r != p1 and r != p2), default=0)
        return (2, (p1, p2, kicker))
    # Pair
    if pairs_sorted:
        p = pairs_sorted[0]
        kickers = sorted((r for r in nums if r != p), reverse=True)[:3]
        return (1, (p, tuple(kickers)))
    return (0, (tuple(nums[:5])))


def _straight_high(nums_sorted_or_list):
    s = set(nums_sorted_or_list)
    if 12 in s:
        s.add(-1)  # Ace low
    s_sorted = sorted(s, reverse=True)
    for i in range(len(s_sorted) - 4):
        chunk = s_sorted[i:i+5]
        if chunk[0] - chunk[4] == 4 and len(set(chunk)) == 5:
            return chunk[0]
    return None


def _count_outs(cards, community):
    """Rough estimate: count immediate improvement cards for draws."""
    # We'll evaluate equity-ish: flush draw, straight draw, overcards.
    outs = 0
    all_cards = cards + community
    num_comm = len(community)
    suits = [_suit(c) for c in all_cards]
    suit_counts = Counter(suits)
    # Flush draw
    for s, c in suit_counts.items():
        if c == 4:
            outs += 9
    # Straight draw
    nums = set(_num(c) for c in all_cards)
    if 12 in nums:
        nums.add(-1)
    # open-ended
    streak = sorted(nums)
    # check gaps
    has_4run = False
    has_gutshot = False
    tmp = sorted(set(nums))
    for i in range(len(tmp) - 3):
        if tmp[i+3] - tmp[i] == 3:
            has_4run = True
    # gutshot
    if not has_4run:
        for i in range(len(tmp) - 3):
            if tmp[i+3] - tmp[i] == 4:
                has_gutshot = True
    if has_4run:
        outs += 8
    elif has_gutshot:
        outs += 4
    # Overcards (if no pair yet on flop)
    if len(cards) == 2 and num_comm == 3:
        board_hi = max((_num(c) for c in community), default=0)
        if all(_num(c) > board_hi for c in cards):
            outs += 6
    return outs


def _made_strength(cards, community):
    if not community:
        return None
    score = _evaluate(cards + community)
    return score


def _facing_agression(action_log, my_seat):
    """Return number of raises/aggressive actions by others this street."""
    raises = 0
    for a in action_log:
        if a.get("seat") == my_seat:
            continue
        act = a.get("action", "")
        if act in ("raise", "all_in", "bet"):
            raises += 1
    return raises


def decide(game_state):
    street = game_state["street"]
    cards = game_state["your_cards"]
    community = game_state["community_cards"]
    pot = game_state["pot"]
    amount_owed = game_state["amount_owed"]
    current_bet = game_state["current_bet"]
    your_stack = game_state["your_stack"]
    your_bet = game_state["your_bet_this_street"]
    min_raise_to = game_state["min_raise_to"]
    can_check = game_state["can_check"]
    players = game_state["players"]
    action_log = game_state.get("action_log", [])
    seat = game_state["seat_to_act"]

    n_active = sum(1 for p in players if p.get("in_hand", True) and p.get("stack", 0) > 0)
    if n_active < 2:
        n_active = 2

    bb = 100
    spr = your_stack / max(pot, 1)

    if street == "preflop":
        hs = _hand_strength_preflop(cards)
        r1, r2 = _num(cards[0]), _num(cards[1])
        pair = r1 == r2
        suited = _suit(cards[0]) == _suit(cards[1])
        # Premium: raise/re-raise
        if pair and r1 >= RANK_VAL["T"]:
            if amount_owed == 0 or amount_owed <= bb:
                if your_stack > 2000:
                    target = max(min_raise_to, current_bet * 3, 300)
                    target = min(target, your_stack)
                    return {"action": "raise", "amount": target}
            else:
                # 3-bet / 4-bet shove with big pairs
                if r1 >= 12:
                    if your_stack <= pot * 2.5 or amount_owed > your_stack * 0.35:
                        return {"action": "all_in"}
                    target = max(min_raise_to, current_bet * 3)
                    if target <= your_stack:
                        return {"action": "raise", "amount": target}
                return {"action": "call"}
        # Strong broadways/aces
        if hs >= 0.72:
            if amount_owed == 0:
                return {"action": "raise", "amount": max(min_raise_to, 250)}
            if amount_owed <= bb * 3:
                return {"action": "call"}
            if amount_owed <= bb * 6 and suited:
                return {"action": "call"}
            return {"action": "fold"}
        # Playable but not strong: call cheap, sometimes steal
        if hs >= 0.55:
            if amount_owed == 0:
                # occasional steal bluff (only with position-ish/good hand)
                if suited and random.random() < 0.35:
                    return {"action": "raise", "amount": max(min_raise_to, 250)}
                return {"action": "check"}
            if amount_owed <= bb * 2:
                return {"action": "call"}
            if amount_owed <= bb * 4 and suited:
                return {"action": "call"}
            return {"action": "fold"}
        # Suited connectors / small pairs: cheap call
        if pair or suited:
            if amount_owed == 0:
                return {"action": "check"}
            if amount_owed <= bb * 2:
                return {"action": "call"}
            return {"action": "fold"}
        # Trash
        if amount_owed == 0:
            # occasional steal
            if random.random() < 0.06 and your_stack > 1500:
                return {"action": "raise", "amount": max(min_raise_to, 250)}
            return {"action": "check"}
        if amount_owed <= bb and random.random() < 0.25:
            return {"action": "call"}
        return {"action": "fold"}

    # Postflop
    strength = _made_strength(cards, community)
    cat, _tb = strength
    outs = _count_outs(cards, community)
    num_opp = max(1, n_active - 1)
    opp_raises = _facing_agression(action_log, seat)

    # Compute pot odds if facing bet
    pot_odds = amount_owed / (pot + amount_owed) if amount_owed > 0 else 0.0

    # Made strong hands: value bet/raise
    strong = cat >= 3  # trips+
    good = cat == 2   # two pair
    medium = cat == 1

    # Strong made hand
    if strong or (good and num_opp <= 1) or (cat == 2):
        if amount_owed == 0:
            # bet ~ 60-75% pot
            bet = int(pot * random.uniform(0.6, 0.8))
            bet = max(bet, min_raise_to)
            bet = min(bet, your_stack)
            if bet < min_raise_to:
                bet = min_raise_to
            return {"action": "raise", "amount": bet}
        else:
            # raise for value, but not against heavy aggression with weak-ish
            if opp_raises >= 2 and cat < 3:
                # call and see
                if pot_odds < 0.4 and amount_owed < your_stack * 0.3:
                    return {"action": "call"}
                return {"action": "fold"}
            if your_stack <= pot * 1.5:
                return {"action": "all_in"}
            raise_amt = max(min_raise_to, current_bet * 3)
            if raise_amt >= your_stack:
                return {"action": "all_in"}
            if random.random() < 0.8:
                return {"action": "raise", "amount": raise_amt}
            return {"action": "call"}

    # Semi-bluff with draws
    draws = outs >= 8

    # Scary boards for opponents
    board_pairs = 0
    if community:
        board_ranks = Counter(_rank(c) for c in community)
        board_pairs = sum(1 for _, c in board_ranks.items() if c >= 2)
    board_high = 0
    if community:
        board_high = max(_num(c) for c in community)
    board_connected = False
    if len(community) >= 3:
        bnums = sorted(set(_num(c) for c in community))
        for i in range(len(bnums) - 2):
            if bnums[i+2] - bnums[i] <= 2:
                board_connected = True

    scary = board_pairs >= 1 or board_high >= RANK_VAL["Q"] or board_connected

    if draws and opp_raises == 0:
        # Semi-bluff aggressively
        if amount_owed == 0:
            bet = int(pot * random.uniform(0.55, 0.85))
            bet = max(bet, min_raise_to)
            bet = min(bet, your_stack)
            if bet < min_raise_to:
                bet = min_raise_to
            if random.random() < 0.75:
                return {"action": "raise", "amount": bet}
            return {"action": "check"}
        else:
            if pot_odds < outs / 46.0 * 1.4 or outs >= 12:
                # raise or call
                if random.random() < 0.45 and your_stack > current_bet * 3:
                    raise_amt = max(min_raise_to, current_bet * 2 + amount_owed)
                    if raise_amt >= your_stack:
                        return {"action": "all_in"}
                    return {"action": "raise", "amount": raise_amt}
                if amount_owed <= pot * 0.7 or outs >= 12:
                    return {"action": "call"}
            if amount_owed == 0 and random.random() < 0.35:
                return {"action": "raise", "amount": max(min_raise_to, int(pot * 0.6))}
            if amount_owed <= pot * 0.4:
                return {"action": "call"}
            return {"action": "fold"}

    # Pure bluff on scary boards when not facing raises
    if opp_raises == 0 and scary and num_opp <= 2:
        if amount_owed == 0:
            if random.random() < 0.55:
                bet = int(pot * random.uniform(0.5, 0.75))
                bet = max(bet, min_raise_to)
                bet = min(bet, your_stack)
                if bet < min_raise_to:
                    bet = min_raise_to
                return {"action": "raise", "amount": bet}
            return {"action": "check"}
        else:
            # bluff raise sometimes, otherwise call small bets
            if amount_owed <= pot * 0.5:
                if random.random() < 0.30 and your_stack > current_bet * 3:
                    raise_amt = max(min_raise_to, current_bet * 2 + amount_owed)
                    if raise_amt >= your_stack:
                        return {"action": "all_in"}
                    return {"action": "raise", "amount": raise_amt}
                return {"action": "call"}
            return {"action": "fold"}

    # Give up vs aggression with medium/weak hands
    if opp_raises >= 1 and cat <= 1:
        if amount_owed == 0:
            return {"action": "check"}
        if pot_odds < 0.25 and amount_owed < pot * 0.35:
            return {"action": "call"}
        return {"action": "fold"}

    # River bluff on scary completed boards with weak hand
    if street == "river" and cat == 0 and opp_raises == 0:
        if amount_owed == 0 and (scary or random.random() < 0.15):
            bet = int(pot * random.uniform(0.6, 0.9))
            bet = max(bet, min_raise_to)
            bet = min(bet, your_stack)
            if bet < min_raise_to:
                bet = min_raise_to
            if random.random() < 0.6:
                return {"action": "raise", "amount": bet}
        if amount_owed > 0 and amount_owed <= pot * 0.4:
            if random.random() < 0.2:
                raise_amt = max(min_raise_to, current_bet * 2 + amount_owed)
                if raise_amt < your_stack:
                    return {"action": "raise", "amount": raise_amt}
        if amount_owed == 0:
            return {"action": "check"}

    # Default decisions
    if amount_owed == 0:
        # sometimes small stab with medium hand
        if medium and random.random() < 0.3 and your_stack > 1000:
            bet = max(min_raise_to, int(pot * 0.5))
            bet = min(bet, your_stack)
            if bet < min_raise_to:
                bet = min_raise_to
            return {"action": "raise", "amount": bet}
        return {"action": "check"}
    else:
        if pot_odds <= 0.25 and amount_owed < your_stack * 0.15:
            return {"action": "call"}
        if medium and amount_owed <= pot * 0.4:
            return {"action": "call"}
        if amount_owed <= pot * 0.25:
            return {"action": "call"}
        return {"action": "fold"}
