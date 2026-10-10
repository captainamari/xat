"""Reproduce the 2026-10-10 review at code baseline 5112cbc.

Run from a checkout using Python 3.11+ with requests installed. Evidence is
retained in a new temporary directory. Exit 0 means the probes completed,
not that the product passed. See the companion review for expected behavior.
Only temporary test files and loopback HTTP requests are used.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap

ROOT = Path(__file__).resolve().parents[3] / 'prototype'
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import xat
from test_request_layer import case_ctx, make_echo_server

OUT = Path(tempfile.mkdtemp(prefix='xat-rereview-'))
evidence = {}

def probe(name, source, args=(), extra_files=None):
    d = OUT / name
    d.mkdir(exist_ok=True)
    (d / 'test_case.py').write_text(textwrap.dedent(source), encoding="utf-8")
    for path, body in (extra_files or {}).items():
        (d / path).write_text(body, encoding="utf-8")
    result, junit, events = [d / f for f in ('result.json', 'junit.xml', 'events.jsonl')]
    events.unlink(missing_ok=True)
    cmd = [sys.executable, '-m', 'xat', 'run', str(d), '--result-json', str(result),
           '--junit', str(junit), '--events', str(events), *args]
    p = subprocess.run(cmd, cwd=d, env=dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8"),
                       capture_output=True, text=True, encoding="utf-8", timeout=20)
    (d / 'stderr.txt').write_text(p.stderr, encoding="utf-8")
    doc = json.loads(result.read_text(encoding="utf-8")) if result.exists() else None
    ev = [json.loads(l) for l in events.read_text(encoding="utf-8").splitlines()] if events.exists() else []
    row = {'exit': p.returncode, 'summary': doc['summary'] if doc else None,
           'run': doc['run'] if doc else None, 'event_end': ev[-1] if ev else None, 'cases': doc['cases'] if doc else None}
    evidence[name] = row
    return d, doc, ev, row

probe('failure_then_skip', '''
    import xat
    class T(xat.TestCase):
        def test_fail(self): self.fail('business defect')
        def tearDown(self): self.skipTest('cleanup unavailable')
    class U(xat.TestCase):
        def test_pass(self): pass
''')

probe('discovery_filtered', '''
    import xat
    class T(xat.TestCase):
        def test_good(self): pass
''', ['-k', 'test_good'], {'test_broken.py': 'import missing_dependency_review_xyz\n'})

probe('junit_write_failed', '''
    import xat
    class T(xat.TestCase):
        def test_good(self): pass
''', ['--junit', str(OUT / 'missing-parent' / 'junit.xml')])

d, doc, ev, row = probe('redaction_exits', '''
    import xat
    class T(xat.TestCase):
        def test_extra(self): self.ctx.extra['password'] = 'REVIEW_EXTRA_SECRET'
        def test_skip(self): self.skipTest('token=REVIEW_SKIP_SECRET')
''')
row['leaked_channels'] = {secret: [p.name for p in d.iterdir()
    if p.suffix in ('.json', '.xml', '.jsonl') and secret in p.read_text(encoding="utf-8")]
    for secret in ('REVIEW_EXTRA_SECRET', 'REVIEW_SKIP_SECRET')}

probe('both_critical_hooks', '''
    import xat
    @xat.hooks.on('case_start', critical=True)
    def start(ctx): raise RuntimeError('start failed')
    @xat.hooks.on('case_end', critical=True)
    def end(ctx): raise RuntimeError('end failed')
    class T(xat.TestCase):
        def test_good(self): pass
''')

probe('subtest_skipped', '''
    import xat
    class T(xat.TestCase):
        def test_all_subtests_skipped(self):
            for v in (1, 2):
                with self.subTest(v=v): self.skipTest('no fixture')
''')

server, url = make_echo_server()
try:
    with case_ctx():
        svc = xat.Service(base_url=url, trace_header=None)
        svc.request('GET', '/set-cookie', headers={'Authorization': 'Bearer review-user-a'})
        response = svc.request('GET', '/whoami', headers={'Authorization': 'Bearer review-user-b'})
        evidence['header_identity'] = {'second_request_headers': json.loads(response.text)['headers']}
finally:
    server.shutdown()
    server.server_close()

# requests prepares the real wire body from data if both data and json are truthy.
import requests
wire = requests.Request('POST', 'http://example.invalid', json={'source': 'JSON'}, data='source=DATA').prepare()
summary = xat.redact.summarize_request_body({'source': 'JSON'}, 'source=DATA')
evidence['both_body_inputs'] = {'wire_body': wire.body, 'recorded_body': summary[0], 'recorded_type': summary[1]}

(OUT / 'summary.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
print('Evidence directory:', OUT)
print(json.dumps(evidence, ensure_ascii=False, indent=2))
