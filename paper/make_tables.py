"""Render the study's LaTeX tables straight from results/summary.json and results/analysis.json,
so no number in the paper is typed by hand.   python paper/make_tables.py
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE.parent / 'results'
S = json.loads((RES / 'summary.json').read_text())
A = json.loads((RES / 'analysis.json').read_text())
LLMS = ['claude', 'codex', 'deepseek']
NAME = {'claude': 'Claude', 'codex': 'GPT (Codex)', 'deepseek': 'DeepSeek', 'student': 'Student',
        'reference': 'Reference'}
PROMPT = {'00_free_play': 'Free play (control)', '01_tight_aggressive': 'Tight-aggressive',
          '02_loose_aggressive': 'Loose-aggressive', '03_gto_balanced': 'GTO-balanced',
          '04_exploitative': 'Exploitative', '05_pot_odds_ev': 'Pot-odds / EV',
          '06_risk_averse': 'Risk-averse', '07_short_stack_push_fold': 'Push/fold',
          '08_position_centric': 'Position-centric', '09_bluff_pressure': 'Bluff pressure',
          '10_kelly_bankroll': 'Kelly bankroll'}
REF = {'aggressor': 'Aggressor', 'mathematician': 'Mathematician', 'shark': 'Shark', 'ref_bot_2': 'Ref.\\ bot 2'}


def f(x, d=1):
    return '--' if x is None else f'{x:+.{d}f}' if isinstance(x, float) and d < 0 else f'{x:.{d}f}'


def sgn(x):
    return f'{x:+.1f}'.replace('-', '$-$')


def label(b, s):
    m, p = s['model'], s['prompt']
    if m == 'student':
        return f'Student {p}'
    if m == 'reference':
        return REF.get(p, p)
    return PROMPT.get(p, p)


out = []
# leaderboard
rows = []
for i, r in enumerate(A['leaderboard'], 1):
    ci = r['bb100_ci95']
    rows.append(f"{i} & {NAME[r['model']]} & {label(r['bot'], r)} & {r['matches']} & {sgn(r['bb100'])} & "
                f"[{sgn(ci[0])}, {sgn(ci[1])}] & {r['vpip']:.1f} & {r['pfr']:.1f} & {r['af']:.2f} & "
                f"{r['all_in_per_100']:.2f} \\\\")
out.append('\\newcommand{\\LeaderboardRows}{\n' + '\n'.join(rows) + '\n}')

# by model
rows = []
for m in LLMS + ['student', 'reference']:
    d = A['by_model'][m]
    rows.append(f"{NAME[m]} & {d['bots']} & {sgn(d['mean_bb100'])} & {sgn(d['median_bb100'])} & "
                f"{d['winning_bots']}/{d['bots']} & {d['vpip']:.1f} & {d['pfr']:.1f} & {d['all_in_per_100']:.2f} & "
                f"{d['wtsd']:.1f} & {f(d.get('mean_code_lines'), 0)} & {f(d.get('mean_gen_seconds'), 0)} \\\\")
out.append('\\newcommand{\\ByModelRows}{\n' + '\n'.join(rows) + '\n}')

# prompt x model matrix: bb/100 (VPIP)
rows = []
for p, row in A['matrix'].items():
    best = A['prompt_winners'].get(p)
    cells = []
    for m in LLMS:
        v = row[m]
        c = f"{sgn(v['bb100'])} ({v['vpip']:.0f})" if v else '--'
        cells.append(f'\\textbf{{{c}}}' if m == best else c)
    rows.append(f"{PROMPT[p]} & " + ' & '.join(cells) + ' \\\\' + (' \\midrule' if p == '00_free_play' else ''))
out.append('\\newcommand{\\MatrixRows}{\n' + '\n'.join(rows) + '\n}')

# instructed vs free
rows = []
for m in LLMS:
    d = A['instructed_vs_free'][m]
    fr, im = d['free_play'], d['instructed_mean']
    rows.append(f"{NAME[m]} & {sgn(fr['bb100'])} & {sgn(im['bb100'])} & {d['instructed_beating_free']}/{d['instructed_n']} & "
                f"{fr['vpip']:.1f} & {im['vpip']:.1f} & {d['instructed_range_vpip'][0]:.1f}--{d['instructed_range_vpip'][1]:.1f} & "
                f"{fr['all_in_per_100']:.2f} & {im['all_in_per_100']:.2f} \\\\")
out.append('\\newcommand{\\IvfRows}{\n' + '\n'.join(rows) + '\n}')

# adherence, with the measured value next to the verdict
KEY = {'01_tight_aggressive': 'vpip', '02_loose_aggressive': 'vpip', '06_risk_averse': 'all_in_per_100',
       '07_short_stack_push_fold': 'all_in_per_100'}
rows = []
for p, d in A['adherence'].items():
    cells = []
    for m in LLMS:
        v = A['matrix'][p][m][KEY[p]]
        cells.append(f"{'\\cmark' if d[m] else '\\xmark'} {v:.1f}")
    rows.append(f"{PROMPT[p]} & {d['target'].replace('%', '\\%').replace('>=', '$\\ge$').replace('<', '$<$')} & "
                + ' & '.join(cells) + ' \\\\')
out.append('\\newcommand{\\AdherenceRows}{\n' + '\n'.join(rows) + '\n}')

# style spread
rows = []
for k, lab in [('vpip', 'VPIP (\\%)'), ('pfr', 'PFR (\\%)'), ('all_in_per_100', 'All-ins / 100 hands')]:
    d = A['style_spread'][k]
    rows.append(f"{lab} & {d['sd_across_models_same_prompt']:.2f} & {d['sd_across_prompts_same_model']:.2f} \\\\")
out.append('\\newcommand{\\SpreadRows}{\n' + '\n'.join(rows) + '\n}')

(HERE / 'tables.tex').write_text('\n'.join(out) + '\n')
print('wrote', HERE / 'tables.tex')
