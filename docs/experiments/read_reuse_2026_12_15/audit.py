"""시스템 AI 실사용의 자료 재조회와 재사용. 정본 루트에서 시작·종료(미포함) 시각을 지정한다."""
import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


def connect(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True))


def episodes(data, start, end):
    with connect(data / 'world_pulse.db') as db, connect(data / 'system_ai_memory.db') as tasks:
        rows = db.execute("""
            SELECT id, task_id, total_ms FROM episode_log
            WHERE agent='system_ai' AND source='usage' AND started_at>=? AND started_at<?""", (start, end))
        for episode, task, elapsed in rows:
            channel = tasks.execute('SELECT requester_channel FROM tasks WHERE task_id=?', (task,)).fetchone()
            events = db.execute("""
                SELECT kind, data FROM trajectory_event WHERE episode_id=?
                AND kind IN ('ibl.checkpoint','ibl.finished','model.usage') ORDER BY ts,event_seq""", (episode,))
            runs, stats, seen = set(), Counter(), set()
            offered, suggested = set(), set()
            for kind, payload in events:
                event = json.loads(payload)
                if kind == 'ibl.checkpoint':
                    runs.add(event['resume']['run_id'])
                elif kind == 'ibl.finished':
                    info = event.get('read_reuse', {})
                    if 'offered_run' in info:
                        offered.add(info['offered_run'])
                        stats['offers'] += 1
                    if 'candidate_run' in info:
                        suggested.add(info['candidate_run'])
                        stats['suggestions'] += 1
                    if info.get('read_hits'):
                        stats['hit_runs_after_offer'] += info['requested_run'] in offered
                        stats['hit_runs_after_suggestion'] += info['requested_run'] in suggested
                elif kind == 'model.usage':
                    if event.get('usage_id') and event['usage_id'] in seen:
                        continue
                    seen.add(event.get('usage_id'))
                    stats['model_usage_events'] += 1
                    for key in ('input', 'output', 'cache_read', 'cache_create'):
                        if key in event:
                            stats[key] += event[key]
            if elapsed is not None:
                stats['elapsed_ms'] += elapsed
                stats['timed_episodes'] += 1
            yield episode, channel[0] if channel else 'unknown', runs, stats


def audit(data, start, end):
    wanted, channels, costs = {}, {}, {}
    totals = defaultdict(Counter)
    for episode, channel, runs, stats in episodes(data, start, end):
        totals[channel]['episodes'] += 1
        totals[channel]['checkpoints'] += len(runs)
        wanted.update({run: episode for run in runs})
        channels[episode], costs[episode] = channel, stats
    turns = defaultdict(list)
    errors = 0
    for path in (data / 'ibl_runs').glob('*/*.sqlite'):
        run = path.stem
        if run not in wanted:
            continue
        try:
            with connect(path) as db:
                row = db.execute("""SELECT created, json_extract(result,'$.continuation'),
                    json_extract(result,'$.reuse') FROM lifecycle CROSS JOIN continuation
                    WHERE result IS NOT NULL AND ended IS NOT NULL""").fetchone()
            if row:
                ts, cont, reuse = row
                turns[wanted[run]].append((ts, run, json.loads(cont or '{}'), json.loads(reuse or '{}')))
        except (sqlite3.Error, ValueError):
            errors += 1
    actions = defaultdict(Counter)
    for episode, entries in turns.items():
        entries.sort()
        channel = channels[episode]
        stats = totals[channel]
        stats.update(costs[episode])
        stats['with_journal'] += 1
        stats['runs'] += len(entries)
        stats['multi'] += len(entries) > 1
        marked = False
        for i, (_, run, cont, reuse) in enumerate(entries):
            if reuse:
                stats['reuse_requests'] += 1
                reads = reuse.get('reused_calls', 0) - reuse.get('model_calls', 0)
                stats['read_hits'] += reads
                stats['hit_runs'] += reads > 0
            if cont.get('already_read'):
                marked = True
                stats['repeated_runs'] += 1
                for prior in cont['already_read']:
                    stats['repeated_calls'] += prior['calls']
                    if i and prior['run_id'] == entries[i-1][1]:
                        stats['from_immediate_prior'] += prior['calls']
                    elif prior['run_id'] in {row[1] for row in entries[:i]}:
                        stats['from_older'] += prior['calls']
                    else:
                        stats['unlinked'] += prior['calls']
                    actions[channel].update(prior['actions'])
                    if len(prior['actions']) == 1:
                        stats['repeat:' + prior['actions'][0]] += prior['calls']
                    else:
                        stats['mixed_action_repeats'] += prior['calls']
        stats['marked_episodes'] += marked
    print('unreadable', errors)
    for name, stats in sorted(totals.items()):
        print(name, dict(stats))
        print('actions per marked pair', actions[name].most_common(12))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('start')
    parser.add_argument('end')
    args = parser.parse_args()
    audit(Path('data'), args.start, args.end)
