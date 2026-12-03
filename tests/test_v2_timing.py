"""Server timing header, slow-request log and the per-route report (V2 performance, task 1). Synthetic data, temporary database."""
import json
import logging
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_api_v2 import setup, login, ORIGIN  # noqa: E402,F401
import api_v2_timing  # noqa: E402
from api_v2_timing import install_timing, summarise  # noqa: E402


def test_every_response_carries_server_timing(setup):
    c, _ = setup
    r = c.get('/api/mop/health')
    assert re.fullmatch(r'app;dur=\d+(\.\d+)?', r.headers['Server-Timing'])
    assert r.headers['Cache-Control'] == 'no-store'                      # the existing middleware is untouched
    assert r.json() == {'status': 'ok', 'version': '2.0'}                # and so is the body


def test_a_slow_request_is_logged_with_its_route_template_not_its_path(setup, tmp_path):
    c, _ = setup
    log = tmp_path / 'timing_test' / 'v2.log'                            # the folder does not exist yet
    install_timing(c.app, log, slow_ms=0)                                # before the first request, as create_app does
    login(c)
    assert c.get('/api/mop/tasks/1/history').status_code == 200
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    mine = [x for x in rows if x['method'] == 'GET' and 'history' in x['route']]
    assert mine and mine[-1]['route'] == '/api/mop/tasks/{task_id}/history'
    assert set(mine[-1]) == {'t', 'route', 'method', 'ms', 'status', 'bytes'} and mine[-1]['status'] == 200
    assert not any('/tasks/1/' in x['route'] for x in rows)


def test_a_log_that_cannot_be_written_never_breaks_a_request(setup, tmp_path, caplog):
    c, _ = setup
    blocker = tmp_path / 'file_not_folder'
    blocker.write_text('x')
    install_timing(c.app, blocker / 'v2.log', slow_ms=0)                 # parent is a file: every write fails
    with caplog.at_level(logging.WARNING, logger='api_v2_timing'):
        r = c.get('/api/mop/health')
        c.get('/api/mop/health')
    assert r.status_code == 200 and 'Server-Timing' in r.headers
    assert len([x for x in caplog.records if 'cannot be written' in x.getMessage()]) == 1


def test_fast_requests_are_sampled_one_in_twenty(setup, tmp_path):
    c, _ = setup
    log = tmp_path / 'sample.log'
    install_timing(c.app, log, slow_ms=10_000_000, sample_every=20)      # nothing is slow: only the sample is written
    for _ in range(40):
        c.get('/api/mop/health')
    assert len(log.read_text().splitlines()) == 2


def test_by_default_every_request_is_logged(setup, tmp_path):
    c, _ = setup
    log = tmp_path / 'all.log'
    install_timing(c.app, log, slow_ms=10_000_000)                       # nothing is slow, no sampling argument
    for _ in range(5):
        c.get('/api/mop/health')
    assert len(log.read_text().splitlines()) == 5


def test_the_log_rotates_when_it_exceeds_the_size_limit(setup, tmp_path, monkeypatch):
    c, _ = setup
    monkeypatch.setattr(api_v2_timing, 'MAX_LOG_BYTES', 400)
    log = tmp_path / 'rot.log'
    install_timing(c.app, log)
    for _ in range(12):
        c.get('/api/mop/health')
    old = tmp_path / 'rot.log.1'
    assert old.exists() and old.stat().st_size > 0
    longest = max(len(x) + 1 for x in log.read_text().splitlines() + old.read_text().splitlines())
    assert log.stat().st_size < 400 + longest


def test_a_request_that_raises_is_logged_as_500_and_still_raises(setup, tmp_path):
    c, _ = setup
    log = tmp_path / 'crash.log'
    install_timing(c.app, log, slow_ms=10_000_000)

    @c.app.get('/api/mop/_boom/{thing}')
    def boom(thing: str):
        raise RuntimeError('boom')

    r = c.get('/api/mop/_boom/7')
    assert r.status_code == 500                                          # the client still sees the failure
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    mine = [x for x in rows if x['route'] == '/api/mop/_boom/{thing}']
    assert len(mine) == 1 and mine[0]['status'] == 500 and mine[0]['ms'] >= 0


def test_the_warning_repeats_after_a_recovery(setup, tmp_path, caplog):
    c, _ = setup
    folder = tmp_path / 'sub'
    install_timing(c.app, folder / 'v2.log', slow_ms=0)

    def warnings():
        return len([x for x in caplog.records if 'cannot be written' in x.getMessage()])

    with caplog.at_level(logging.WARNING, logger='api_v2_timing'):
        folder.write_text('x')                                           # failure episode 1
        c.get('/api/mop/health')
        assert warnings() == 1
        c.get('/api/mop/health')                                         # still failing: no second warning
        assert warnings() == 1
        folder.unlink()                                                  # recovery: a write succeeds
        c.get('/api/mop/health')
        assert (folder / 'v2.log').exists() and warnings() == 1
        (folder / 'v2.log').unlink()
        folder.rmdir()
        folder.write_text('x')                                           # failure episode 2
        c.get('/api/mop/health')
        assert warnings() == 2


def test_summarise_orders_by_p95():
    lines = [json.dumps({'route': '/a', 'ms': ms}) for ms in (10, 20, 30)] + \
            [json.dumps({'route': '/b', 'ms': ms}) for ms in (100, 200, 400)] + ['not json', '']
    out = summarise(lines)
    assert [x['route'] for x in out] == ['/b', '/a']
    b = out[0]
    assert b['n'] == 3 and b['p50'] == 200 and b['max'] == 400 and 200 < b['p95'] <= 400
    assert out[1]['p50'] == 20 and out[1]['max'] == 30
