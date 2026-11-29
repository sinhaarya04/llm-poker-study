"""Generate one poker bot per (model, prompt) with each model's own CLI, then validate it.

  python generate.py --models claude codex [gemini] [--prompts 01_tight_aggressive ...] [--jobs 3]

Prompts are assembled in RTCC order: Role, Task, Context, Constraints, then the output format.
The free-play control (00_free_play) has only Task + Context + Output. Each CLI runs in an empty
temporary directory with file/shell tools disabled, so the model can only answer with code.
Outputs: bots/<model>/<prompt>/bot.py, raw.txt, meta.json (model id, timing, validator result).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / 'fullhouse-engine'
CODEX = '/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex'
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ENGINE / 'sandbox'))


def assemble(prompt_id):
    body = (HERE / 'prompts' / f'{prompt_id}.md').read_text()
    context = (HERE / 'prompts' / '_context.md').read_text()
    output = (HERE / 'prompts' / '_output.md').read_text()
    if 'CONSTRAINTS' in body:                     # RTCC: put Context between Task and Constraints
        head, constraints = body.split('CONSTRAINTS', 1)
        return f"{head.strip()}\n\n{context.strip()}\n\nCONSTRAINTS{constraints.rstrip()}\n\n{output.strip()}\n"
    return f"{body.strip()}\n\n{context.strip()}\n\n{output.strip()}\n"


def run_cli(model, prompt, workdir):
    if model == 'claude':
        cmd = ['claude', '-p', prompt, '--output-format', 'json',
               '--disallowedTools', 'Bash', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'WebFetch', 'WebSearch']
        out = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=900)
        try:
            data = json.loads(out.stdout)
            model_id = ','.join((data.get('modelUsage') or {}).keys()) or data.get('model') or 'claude'
            return data.get('result', ''), model_id, out.stderr[-2000:]
        except ValueError:
            return out.stdout, 'claude', out.stderr[-2000:]
    if model == 'codex':
        last = Path(workdir) / 'last.txt'
        cmd = [CODEX, 'exec', '--skip-git-repo-check', '-s', 'read-only', '-c', 'approval_policy="never"',
               '-c', 'model_reasoning_effort="medium"', '--output-last-message', str(last), prompt]
        out = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=900)
        log = out.stdout + out.stderr
        m = re.search(r'model:\s*(\S+)', log)
        return (last.read_text() if last.exists() else out.stdout), (m.group(1) if m else 'codex'), log[-2000:]
    if model == 'deepseek':
        import urllib.request
        key = os.environ['DEEPSEEK_API_KEY']
        body = json.dumps({'model': 'deepseek-chat', 'messages': [{'role': 'user', 'content': prompt}],
                           'max_tokens': 8000}).encode()
        req = urllib.request.Request('https://api.deepseek.com/chat/completions', data=body, method='POST',
                                     headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=600) as resp:
            j = json.loads(resp.read())
        return (j.get('choices') or [{}])[0].get('message', {}).get('content', ''), j.get('model', 'deepseek'), ''
    if model == 'gemini':
        cmd = ['gemini', '-p', prompt]
        out = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=900)
        m = re.search(r'model[:\s]+(gemini[\w.\-]+)', out.stdout + out.stderr, re.I)
        return out.stdout, (m.group(1) if m else 'gemini'), out.stderr[-2000:]
    raise ValueError(model)


def extract_code(text):
    blocks = re.findall(r'```(?:python|py)?\s*\n(.*?)```', text, re.S)
    if blocks:
        return max(blocks, key=len)
    return text if 'def decide' in text else ''


def generate(model, prompt_id):
    out_dir = HERE / 'bots' / model / prompt_id
    if (out_dir / 'meta.json').exists():
        return json.loads((out_dir / 'meta.json').read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    prompt = assemble(prompt_id)
    started = time.time()
    with tempfile.TemporaryDirectory() as wd:
        try:
            text, model_id, log = run_cli(model, prompt, wd)
        except subprocess.TimeoutExpired:
            text, model_id, log = '', model, 'timeout'
    (out_dir / 'prompt.txt').write_text(prompt)
    (out_dir / 'raw.txt').write_text(text)
    code = extract_code(text)
    (out_dir / 'bot.py').write_text(code)
    from validator import validate
    try:
        v = validate(str(out_dir / 'bot.py')) if code else {'passed': False, 'errors': ['no code returned']}
    except Exception as exc:
        v = {'passed': False, 'errors': [f'validator crashed: {exc}']}
    meta = {'model': model, 'model_id': model_id, 'prompt': prompt_id, 'seconds': round(time.time() - started, 1),
            'code_lines': code.count('\n'), 'valid': bool(v.get('passed')), 'errors': v.get('errors', [])[:5],
            'cli_log_tail': log[-500:]}
    (out_dir / 'meta.json').write_text(json.dumps(meta, indent=1))
    print(f"{model:7} {prompt_id:26} valid={meta['valid']} lines={meta['code_lines']} {meta['seconds']}s "
          f"{'; '.join(meta['errors'])[:120]}", flush=True)
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--models', nargs='+', default=['claude', 'codex'])
    ap.add_argument('--prompts', nargs='*')
    ap.add_argument('--jobs', type=int, default=3)
    a = ap.parse_args()
    prompts = a.prompts or sorted(p.stem for p in (HERE / 'prompts').glob('[0-9]*.md'))
    jobs = [(m, p) for m in a.models for p in prompts]
    with ThreadPoolExecutor(a.jobs) as ex:
        results = list(ex.map(lambda j: generate(*j), jobs))
    print(f"\n{sum(r['valid'] for r in results)}/{len(results)} bots passed validation")


if __name__ == '__main__':
    main()
