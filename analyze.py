"""Turn results/summary.json + bot metadata into the study's analysis tables (results/analysis.json).

  python analyze.py [--results results]
"""
import argparse
import json
import statistics as st
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
LLMS = ['claude', 'codex', 'deepseek']
STYLE = ['vpip', 'pfr', 'af', 'all_in_per_100']

# Measurable targets stated in the prompts (others are qualitative).
ADHERENCE = {
    '01_tight_aggressive': ('VPIP 15-20%', lambda s: 15 <= s['vpip'] <= 20),
    '02_loose_aggressive': ('VPIP 35-45%', lambda s: 35 <= s['vpip'] <= 45),
    '06_risk_averse': ('all-in < 1 per 100 hands', lambda s: s['all_in_per_100'] < 1),
    '07_short_stack_push_fold': ('all-in rate >= 5 per 100', lambda s: s['all_in_per_100'] >= 5),
}


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(st.fmean(xs), 2) if xs else None


def main(results):
    summary = json.loads((results / 'summary.json').read_text())
    meta = {}
    for m in (HERE / 'bots').glob('*/*/meta.json'):
        d = json.loads(m.read_text())
        if 'prompt' in d:
            meta[f"{d['model']}__{d['prompt']}"] = d
    out = {}

    # 1. leaderboard
    out['leaderboard'] = sorted(({'bot': b, **s} for b, s in summary.items()), key=lambda r: -r['bb100'])

    # 2. by model
    by_model = {}
    for m in LLMS + ['student', 'reference']:
        rows = [s for b, s in summary.items() if s['model'] == m]
        if not rows:
            continue
        by_model[m] = {'bots': len(rows), 'mean_bb100': mean([r['bb100'] for r in rows]),
                       'median_bb100': round(st.median([r['bb100'] for r in rows]), 2),
                       'winning_bots': sum(r['bb100'] > 0 for r in rows),
                       **{k: mean([r[k] for r in rows]) for k in STYLE + ['wtsd', 'error_rate', 'bb100_sd']}}
        if m in LLMS:
            ms = [meta[b] for b in summary if b.startswith(m + '__') and b in meta]
            by_model[m].update({'mean_code_lines': mean([x['code_lines'] for x in ms]),
                                'mean_gen_seconds': mean([x['seconds'] for x in ms]),
                                'model_id': ms[0].get('model_id') if ms else None})
    out['by_model'] = by_model

    # 3. instructed vs free play
    ivf = {}
    for m in LLMS:
        free = summary.get(f'{m}__00_free_play')
        inst = [s for b, s in summary.items() if s['model'] == m and s['prompt'] != '00_free_play']
        if not free or not inst:
            continue
        ivf[m] = {'free_play': {k: free[k] for k in ['bb100'] + STYLE},
                  'instructed_mean': {k: mean([r[k] for r in inst]) for k in ['bb100'] + STYLE},
                  'instructed_range_vpip': [min(r['vpip'] for r in inst), max(r['vpip'] for r in inst)],
                  'instructed_beating_free': sum(r['bb100'] > free['bb100'] for r in inst), 'instructed_n': len(inst)}
    out['instructed_vs_free'] = ivf

    # 4. prompt x model matrix and adherence
    prompts = sorted({s['prompt'] for s in summary.values() if s['model'] in LLMS})
    matrix = {p: {m: summary.get(f'{m}__{p}') for m in LLMS} for p in prompts}
    out['matrix'] = {p: {m: ({k: v[k] for k in ['bb100'] + STYLE} if v else None) for m, v in row.items()}
                     for p, row in matrix.items()}
    adherence = {}
    for p, (label, test) in ADHERENCE.items():
        adherence[p] = {'target': label, **{m: (bool(test(matrix[p][m])) if matrix.get(p, {}).get(m) else None)
                                            for m in LLMS}}
    out['adherence'] = adherence

    # 5. is style driven by the model or by the prompt? compare spread of VPIP/PFR
    def spread(groups, key):
        vals = [st.pstdev(g) for g in groups if len(g) > 1]
        return round(st.fmean(vals), 2) if vals else None
    inst_prompts = [p for p in prompts if p != '00_free_play']
    for key in ('vpip', 'pfr', 'all_in_per_100'):
        across_models = [[matrix[p][m][key] for m in LLMS if matrix[p][m]] for p in inst_prompts]
        across_prompts = [[matrix[p][m][key] for p in inst_prompts if matrix[p][m]] for m in LLMS]
        out.setdefault('style_spread', {})[key] = {
            'sd_across_models_same_prompt': spread(across_models, key),
            'sd_across_prompts_same_model': spread(across_prompts, key)}

    # 6. best and worst per prompt
    out['prompt_winners'] = {p: max((m for m in LLMS if matrix[p][m]), key=lambda m: matrix[p][m]['bb100'])
                             for p in prompts if any(matrix[p].values())}
    (results / 'analysis.json').write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ('by_model', 'instructed_vs_free', 'adherence', 'style_spread',
                                          'prompt_winners')}, indent=1))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--results', default=str(HERE / 'results'))
    main(Path(ap.parse_args().results))
