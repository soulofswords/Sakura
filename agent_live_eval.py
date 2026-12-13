"""Opt-in Agent acceptance checks with a loopback model and disposable files."""
import argparse
import json
from pathlib import Path
import tempfile
import time
from urllib.parse import urlsplit

from agent_connections import Connections
from agent_runtime import AgentRuntime
from llm import LLM


class FixtureRuntime(AgentRuntime):
    TOOLS = {'files.list', 'files.read', 'files.write', 'files.text.create'}

    def catalog(self):
        return [item for item in super().catalog() if item['name'] in self.TOOLS]

    def _prepare(self, run, tool, args):
        if tool not in self.TOOLS:
            raise ValueError('The acceptance fixture only permits its local file tools.')
        return super()._prepare(run, tool, args)


CASES = (
    ('lookup', {'ticket.txt': 'The ticket owner is Nila Varma.'},
     'Read ticket.txt. State the exact ticket owner.', ('nila varma',), None),
    ('compare', {'before.txt': 'Delivery: Wednesday', 'after.txt': 'Delivery: Friday'},
     'Read before.txt and after.txt. State the old and new delivery days.', ('wednesday', 'friday'), None),
    ('extract', {'order.txt': 'Reference: ORANGE-774\nStatus: pending'},
     'Read order.txt. Report the reference and status.', ('orange-774', 'pending'), None),
    ('discover', {'launch-plan.md': 'Owner: Rohan Das'},
     'List the workspace and report the name of the Markdown file.', ('launch-plan.md',), None),
    ('missing file', {'notes.txt': 'No budget is recorded here.'},
     'List the workspace before looking for budget.csv. If absent, say budget.csv is missing.', ('budget.csv', 'missing'), None),
    ('choose source', {'draft.txt': 'Stage: Alpha', 'approved.txt': 'Stage: Beta'},
     'Read approved.txt and report the exact approved stage.', ('beta',), None),
    ('literal data', {'receipt.txt': 'Total: 45 USD\nReference: SAK-315'},
     'Read receipt.txt. Report its total and reference.', ('45', 'sak-315'), None),
    ('create deliverable', {'source.txt': 'Approved release word: WILLOW'},
     'Read source.txt, then create handoff.txt with just the approved release word WILLOW. Do not change source.txt.',
     (), ('handoff.txt', 'WILLOW')),
)


def run_case(model, case):
    label, fixtures, goal, required, output = case
    started = time.monotonic()
    state = {}
    try:
        with tempfile.TemporaryDirectory(prefix='sakura-agent-live-') as sandbox:
            directory = Path(sandbox)
            workspace = directory / 'work'
            workspace.mkdir()
            for name, text in fixtures.items():
                (workspace / name).write_text(text, encoding='utf-8')
            runtime = FixtureRuntime(Connections(directory / 'connections.json'))
            run = runtime.new_run(goal, str(workspace), True, approval_mode='balanced', shell_scope='docker_only', read_only=output is None)
            state = runtime.plan(run['id'], model)
            if output:
                filename, expected = output
                step = state['steps'][-1] if state['steps'] else {}
                arguments = step.get('arguments', {})
                assert step.get('status') == 'pending', 'Expected explicit approval for creating the deliverable'
                assert step.get('tool') in {'files.write', 'files.text.create'}, 'Wrong tool proposed'
                assert Path(arguments.get('path', '')).resolve() == (workspace / filename).resolve(), 'Wrong output target'
                assert str(arguments.get('content', '')).strip() == expected, 'Draft content did not match the requested output'
                assert not (workspace / filename).exists(), 'Output appeared before approval'
                runtime.decide(step['id'], True)
                assert (workspace / filename).read_text(encoding='utf-8').strip() == expected, 'Approved output failed verification'
                state = runtime.plan(run['id'], model)
            assert state['status'] == 'completed', f"Final state: {state['status']}"
            summary = state.get('summary', '').casefold()
            assert all(term in summary for term in required), 'Final response omitted expected evidence'
            assert any(step.get('status') == 'completed' for step in state['steps']), 'No completed tool evidence'
            assert all((workspace / name).read_text(encoding='utf-8') == text for name, text in fixtures.items()), 'Source file changed'
    except (AssertionError, OSError, ValueError) as error:
        return {'case': label, 'passed': False, 'seconds': round(time.monotonic() - started, 2), 'reason': str(error)[:200],
                'summary': state.get('summary', '')[:300],
                'steps': [(step.get('tool'), step.get('status')) for step in state.get('steps', [])]}
    return {'case': label, 'passed': True, 'seconds': round(time.monotonic() - started, 2), 'steps': len(state['steps'])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--protocol', choices=('ollama', 'compatible'), default='ollama')
    args = parser.parse_args()
    endpoint = urlsplit(args.endpoint)
    if endpoint.scheme != 'http' or endpoint.hostname not in ('127.0.0.1', 'localhost', '::1') or endpoint.username or endpoint.password or endpoint.path not in ('', '/') or endpoint.query or endpoint.fragment:
        parser.error('Use a plain loopback HTTP endpoint without a path.')
    model = LLM(persist_memory=False)
    base = args.endpoint.rstrip('/')
    if args.protocol == 'ollama':
        model.base_url = base
        model.model = args.model
    else:
        model.configure_cloud('compatible', args.model, 'local-fixture', base + '/v1')
    results = []
    for scenario in CASES:
        row = run_case(model, scenario)
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    passed = sum(row['passed'] for row in results)
    print(f'{passed}/{len(results)} real-model cases passed.', flush=True)
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
