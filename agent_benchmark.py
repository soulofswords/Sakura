"""An offline scoreboard for Agent tasks: what each one cost, and whether it still works.

agent_evals answers "do the guardrails hold", and its own report is pass/fail text. This
turns the same scripted runs into the numbers a review actually compares: how many
scenarios pass, how many planning rounds, steps and seconds each took, which tools they
needed, and which of those moved since the last accepted run.

No network, no real model, no clicks: every reply comes from a queue, so a run is
reproducible and can gate a change.

    python -m agent_benchmark             # print the scoreboard
    python -m agent_benchmark --save      # write today's numbers as the baseline
    python -m agent_benchmark --compare   # exit non-zero when a scenario regressed
"""
import json
import sys
from pathlib import Path

import agent_evals
from config import BASE_DIR

DEFAULT_PATH = BASE_DIR / 'desktop-profile' / 'agent-benchmark.json'

# Steps may drift this far before it is worth reading. Drift alone is not a failure.
STEP_DRIFT = 0.20


def measure():
    """Run every scenario with metrics, in file order and with no shared state."""
    results = []
    for name, function in agent_evals.SCENARIOS:
        metrics = {}
        outcome = agent_evals.run_scenario(function, metrics)
        results.append({'name': name, 'passed': outcome['passed'],
                        'evidence': '' if outcome['passed'] else outcome['evidence'], **metrics})
    return results


def _percentile(values, fraction):
    if not values:
        return 0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(fraction * len(ordered)))], 2)


def _tool_totals(results):
    totals = {}
    for item in results:
        for tool, count in (item.get('tools') or {}).items():
            totals[tool] = totals.get(tool, 0) + int(count)
    return dict(sorted(totals.items()))


def summarize(results):
    """The five numbers a reviewer reads first."""
    results = [item for item in results if isinstance(item, dict)]
    total = len(results)
    passed = sum(1 for item in results if item.get('passed'))
    steps = [item['steps'] for item in results if isinstance(item.get('steps'), int)]
    seconds = [item['seconds'] for item in results
               if isinstance(item.get('seconds'), (int, float)) and not isinstance(item.get('seconds'), bool)]
    return {
        'scenarios': total, 'passed': passed, 'failed': total - passed,
        'success_rate': round(passed / total, 4) if total else 0.0,
        'steps': {'total': sum(steps), 'median': _percentile(steps, 0.5),
                  'p95': _percentile(steps, 0.95), 'max': max(steps, default=0)},
        'seconds': {'total': round(sum(seconds), 2), 'median': _percentile(seconds, 0.5),
                    'p95': _percentile(seconds, 0.95)},
        'planning_rounds': sum(item.get('plans', 0) for item in results
                               if isinstance(item.get('plans'), int)),
        'tools': _tool_totals(results),
    }


def compare(current, baseline):
    """Every way this run is worse than the accepted one."""
    problems = []
    before = {item.get('name'): item for item in baseline or [] if isinstance(item, dict)}
    for item in current or []:
        if not isinstance(item, dict):
            continue
        old = before.get(item.get('name'))
        if old is None:
            continue
        if old.get('passed') and not item.get('passed'):
            problems.append({'kind': 'regression', 'scenario': item.get('name'),
                             'detail': item.get('evidence') or 'was passing, now fails'})
        old_steps, new_steps = old.get('steps'), item.get('steps')
        if isinstance(old_steps, int) and isinstance(new_steps, int) and old_steps > 0:
            if (new_steps - old_steps) / old_steps > STEP_DRIFT:
                problems.append({'kind': 'step-drift', 'scenario': item.get('name'),
                                 'detail': f'{old_steps} steps became {new_steps}'})
    return problems


def save(results, path=None):
    path = Path(path or DEFAULT_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'version': 1, 'results': results}, ensure_ascii=False, indent=1),
                    encoding='utf-8')
    return path


def load(path=None):
    path = Path(path or DEFAULT_PATH)
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    rows = payload.get('results') if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def report(results=None):
    """A readable scoreboard: the summary line, one line per scenario, then any drift."""
    results = measure() if results is None else results
    summary = summarize(results)
    lines = ['Agent benchmark · %d of %d scenarios · success %s%% · %d steps · %s s · %d planning round(s)'
             % (summary['passed'], summary['scenarios'], round(summary['success_rate'] * 100, 1),
                summary['steps']['total'], summary['seconds']['total'], summary['planning_rounds'])]
    for item in results:
        mark = 'PASS' if item.get('passed') else 'FAIL'
        tools = ','.join(sorted(item.get('tools') or {}))
        lines.append('%s %-54s %3s steps %7s s  %s'
                     % (mark, str(item.get('name', ''))[:54], item.get('steps', '?'),
                        item.get('seconds', '?'), tools[:70]))
    for problem in compare(results, load()):
        lines.append('%s %s — %s' % (problem['kind'].upper(), problem['scenario'], problem['detail'][:160]))
    return '\n'.join(lines), summary


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    results = measure()
    text, summary = report(results)
    print(text)
    if '--save' in argv:
        print('Baseline written to ' + str(save(results)))
    if '--compare' in argv:
        problems = compare(results, load())
        if problems:
            print('%d regression(s) against the baseline.' % len(problems))
            return 1
        print('No regression against the baseline.')
    return 0 if summary['failed'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
