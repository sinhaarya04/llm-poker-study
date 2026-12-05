"""Run the study tournament and compute per-bot poker statistics.

  python tournament.py --matches 1500 --hands 400 --workers 4      # writes results/matches.jsonl
  python tournament.py --report                                     # writes results/summary.json

Pool = every validated LLM bot (bots/<model>/<prompt>/bot.py), the engine's reference bots, and any
anonymised student bots in bots/student/<id>/bot.py. Each match seats 6 distinct bots drawn at
random, plays `hands` hands of 6-max NLHE (blinds 50/100, 10k stacks) with a fixed seed.
"""
import argparse
import json
import random
import statistics
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / 'fullhouse-engine'
RESULTS = HERE / 'results'
BB = 100
REFERENCE = ['aggressor', 'mathematician', 'shark', 'ref_bot_2']


def pool():
    bots = {}
    for meta in sorted((HERE / 'bots').glob('*/*/meta.json')):
        m = json.loads(meta.read_text())
        if m.get('valid'):
            bots[f"{m['model']}__{m['prompt']}"] = str(meta.parent / 'bot.py')
    for sb in sorted((HERE / 'bots' / 'student').glob('*/bot.py')):
        bots[f'student__{sb.parent.name}'] = str(sb)
    for r in REFERENCE:
        bots[f'reference__{r}'] = str(ENGINE / 'bots' / r / 'bot.py')
    return bots


def play(args):
    match_id, seat_bots, hands, seed = args
    sys.path.insert(0, str(ENGINE))
    sys.path.insert(0, str(ENGINE / 'sandbox'))
    from match import run_match
    try:
        res = run_match(match_id, seat_bots, n_hands=hands, seed=seed)
    except Exception as exc:  # a crashing match is recorded, not fatal
        return {'match_id': match_id, 'error': f'{type(exc).__name__}: {exc}', 'bots': list(seat_bots)}
    stats = defaultdict(lambda: defaultdict(int))
    for h in res['hands']:
        seen, vpip, pfr = set(), set(), set()
        for e in h.get('events', []):
            b = e.get('bot_id')
            if not b:
                continue
            seen.add(b)
            a, street = e.get('action'), e.get('street')
            if e.get('type') != 'action':
                continue
            s = stats[b]
            if street == 'preflop':
                if a in ('call', 'raise', 'all_in'):
                    vpip.add(b)
                if a in ('raise', 'all_in'):
                    pfr.add(b)
            else:
                s['post_aggr'] += a in ('raise', 'all_in')
                s['post_call'] += a == 'call'
                s['post_fold'] += a == 'fold'
                s['post_actions'] += 1
            s['all_in'] += a == 'all_in'
            s['actions'] += 1
        for b in seen:
            stats[b]['hands'] += 1
        for b in vpip:
            stats[b]['vpip'] += 1
        for b in pfr:
            stats[b]['pfr'] += 1
        if h.get('showdown'):
            for b in (h.get('revealed_cards') or {}):
                stats[b]['showdowns'] += 1
    return {'match_id': match_id, 'seed': seed, 'hands': hands, 'hands_played': len(res['hands']),
            'chip_delta': res['chip_delta'],
            'errors': {b: len(v) for b, v in res['bot_errors'].items()},
            'stats': {b: dict(v) for b, v in stats.items()}}


def run(n_matches, hands, workers, seed):
    RESULTS.mkdir(exist_ok=True)
    bots = pool()
    names = sorted(bots)
    rng = random.Random(seed)
    out = RESULTS / 'matches.jsonl'
    done = sum(1 for _ in out.open()) if out.exists() else 0
    jobs = []
    for k in range(n_matches):
        table = rng.sample(names, 6)
        if k < done:
            continue
        jobs.append((f'm{k:05d}', {b: bots[b] for b in table}, hands, seed * 100000 + k))
    print(f'pool {len(names)} bots; {len(jobs)} matches to play ({done} already done)', flush=True)
    with ProcessPoolExecutor(workers) as ex, out.open('a') as fh:
        futs = [ex.submit(play, j) for j in jobs]
        for i, f in enumerate(as_completed(futs), 1):
            fh.write(json.dumps(f.result()) + '\n')
            fh.flush()
            if i % 50 == 0:
                print(f'  {i}/{len(jobs)} matches', flush=True)


def bootstrap_ci(per_match, n=2000, seed=7):
    rng = random.Random(seed)
    if len(per_match) < 2:
        return None, None
    means = sorted(statistics.fmean(rng.choices(per_match, k=len(per_match))) for _ in range(n))
    return means[int(.025 * n)], means[int(.975 * n)]


def report():
    rows = [json.loads(l) for l in (RESULTS / 'matches.jsonl').open()]
    ok = [r for r in rows if 'chip_delta' in r]
    per = defaultdict(lambda: {'bb100': [], 'agg': defaultdict(int), 'errors': 0, 'matches': 0})
    for r in ok:
        for b, d in r['chip_delta'].items():
            st = r['stats'].get(b, {})
            match_hands = max(r.get('hands_played') or r['hands'], 1)   # per 100 hands of the match
            per[b]['bb100'].append(d / BB / match_hands * 100)
            for k, v in st.items():
                per[b]['agg'][k] += v
            per[b]['errors'] += r['errors'].get(b, 0)
            per[b]['matches'] += 1
    summary = {}
    for b, p in per.items():
        a = p['agg']
        hands = max(a['hands'], 1)
        lo, hi = bootstrap_ci(p['bb100'])
        summary[b] = {
            'model': b.split('__')[0], 'prompt': b.split('__')[1], 'matches': p['matches'], 'hands': a['hands'],
            'bb100': round(statistics.fmean(p['bb100']), 2), 'bb100_ci95': [round(lo, 2), round(hi, 2)] if lo is not None else None,
            'bb100_sd': round(statistics.pstdev(p['bb100']), 2),
            'vpip': round(100 * a['vpip'] / hands, 1), 'pfr': round(100 * a['pfr'] / hands, 1),
            'af': round(a['post_aggr'] / max(a['post_call'], 1), 2),
            'wtsd': round(100 * a['showdowns'] / hands, 1),
            'all_in_per_100': round(100 * a['all_in'] / hands, 2),
            'error_rate': round(p['errors'] / max(a['actions'], 1), 4),
        }
    (RESULTS / 'summary.json').write_text(json.dumps(summary, indent=1))
    print(f"{len(ok)} matches ({len(rows) - len(ok)} crashed)")
    print(f"{'bot':42} {'n':>4} {'bb/100':>8} {'95% CI':>17} {'VPIP':>5} {'PFR':>5} {'AF':>5} {'AI/100':>6}")
    for b, s in sorted(summary.items(), key=lambda kv: -kv[1]['bb100']):
        ci = s['bb100_ci95'] or ['', '']
        print(f"{b:42} {s['matches']:>4} {s['bb100']:>8} {str(ci):>17} {s['vpip']:>5} {s['pfr']:>5} {s['af']:>5} "
              f"{s['all_in_per_100']:>6}")


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--matches', type=int, default=1500)
    ap.add_argument('--hands', type=int, default=400)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--seed', type=int, default=2026)
    ap.add_argument('--report', action='store_true')
    ap.add_argument('--results', default=str(RESULTS))
    a = ap.parse_args()
    RESULTS = Path(a.results)
    report() if a.report else run(a.matches, a.hands, a.workers, a.seed)
