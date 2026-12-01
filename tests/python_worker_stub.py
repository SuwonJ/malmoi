"""Small deterministic IPC peer for C tests; never loads a search model."""
import json
import os
import sys
import time

for line in sys.stdin:
    r = json.loads(line)
    q = r['query']
    if q == 'die':
        sys.exit(1)
    if q == 'timeout':
        time.sleep(5)
    if q == 'malformed':
        print('not-json', flush=True)
        continue
    if q == 'wrong-id':
        r['id'] += 1
    if q == 'error':
        print(json.dumps({'id': r['id'], 'ok': False, 'error': 'test error'}, separators=(',', ':')), flush=True)
        continue
    if q == 'empty':
        hits = []
    elif q == 'pid':
        hits = [{'word': 'pid:' + str(os.getpid()), 'score': 1.0}]
    elif q == 'known':
        hits = [{'word': '이슬비', 'score': 1.5}]
    else:
        hits = [{'word': q, 'score': 1.5}]
    print(json.dumps({'id': r['id'], 'ok': True, 'results': hits[:r['limit']]}, ensure_ascii=False, separators=(',', ':')), flush=True)
