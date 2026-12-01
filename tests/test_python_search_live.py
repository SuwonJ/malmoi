"""Opt-in real C API versus Python worker comparison; uses prepared local index."""
import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERIES = ['의도적으로 관심을 돌려 핵심을 흐리는 행동',
           '한곳에 있지 못하고 주변을 계속 왔다 갔다 함',
           '거칠지는 않지만 작은 요철이 느껴지는 표면']


@unittest.skipUnless(os.environ.get('MALMOI_LIVE_CLI') and os.environ.get('MALMOI_PYTHON_WORKER'),
                     'Set MALMOI_LIVE_CLI and MALMOI_PYTHON_WORKER for real-index integration')
class LiveSearchTests(unittest.TestCase):
    def test_same_results_and_full_dictionary(self):
        python = os.environ.get('MALMOI_PYTHON_EXECUTABLE', 'python3')
        worker = os.environ['MALMOI_PYTHON_WORKER']
        requests = ''.join(json.dumps({'id': i + 1, 'query': q, 'limit': 10}, ensure_ascii=False) + '\n'
                           for i, q in enumerate(QUERIES))
        direct = subprocess.run([python, '-u', worker], input=requests, text=True, encoding='utf-8',
                                capture_output=True, timeout=180, check=True)
        expected = [json.loads(line) for line in direct.stdout.splitlines()]
        self.assertEqual(len(expected), len(QUERIES))
        self.assertTrue(all(r['ok'] for r in expected))
        env = {**os.environ, 'MALMOI_DATA': str(ROOT / 'tests/fixtures/small.mlm'),
               'MALMOI_SEARCH_BACKEND': 'python', 'MALMOI_PYTHON_EXECUTABLE': python,
               'MALMOI_PYTHON_WORKER': worker}
        env.pop('MALMOI_MODEL', None)
        actual = subprocess.run([os.environ['MALMOI_LIVE_CLI']], env=env, text=True,
                                encoding='utf-8', capture_output=True, timeout=180, check=True)
        rows = [[] for _ in QUERIES]
        for line in actual.stdout.splitlines():
            i, word, score, word_id = line.split('\t')
            rows[int(i)].append((word, float(score), int(word_id)))
        for got, response in zip(rows, expected):
            self.assertEqual([r[0] for r in got], [r['word'] for r in response['results']])
            for a, b in zip(got, response['results']):
                self.assertAlmostEqual(a[1], b['score'], places=6)
        # The tiny C fixture does not contain this mixed-origin full-corpus result.
        self.assertIn('물타기하다', [row[0] for row in rows[0]])
        self.assertTrue(any(row[0] == '물타기하다' and row[2] == 2**32 - 1 for row in rows[0]))


if __name__ == '__main__': unittest.main(verbosity=2)
