"""Private per-game decision journal; recording failure never changes a duel."""
from pathlib import Path
from collections import defaultdict
import json
import time

MAX_AUDIT_BYTES = 64 * 1024 * 1024


class DecisionJournal:
    def __init__(self, prefix, logger=None):
        self.path = Path(str(prefix) + '.decisions.jsonl')
        self.logger = logger
        self.unavailable = False

    def append(self, event, **fields):
        if self.unavailable:
            return
        try:
            body = json.dumps({'schema': 1, 'event': event, 'created_at': time.time(), **fields}, ensure_ascii=False) + '\n'
            size = self.path.stat().st_size if self.path.exists() else 0
            if size + len(body.encode('utf-8')) > MAX_AUDIT_BYTES:
                raise ValueError('audit_size_limit')
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open('a', encoding='utf-8', newline='\n') as handle:
                handle.write(body)
        except (OSError, ValueError, TypeError):
            self.unavailable = True
            if self.logger is not None:
                self.logger.warning('决策审计记录不可写或达到64MiB上限；本局继续运行，后续执行证据可能缺失')


def read_events(path):
    """Only read bounded local JSONL, tolerating a final incomplete write."""
    path = Path(path)
    if not path.exists():
        return []
    if path.stat().st_size > MAX_AUDIT_BYTES:
        raise ValueError('audit_file_too_large')
    result = []
    with path.open(encoding='utf-8-sig') as handle:
        for line in handle:
            if len(line) > 2 * 1024 * 1024:
                raise ValueError('audit_record_too_large')
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict) and row.get('schema') == 1:
                result.append(row)
    return result


def execution_report(prefix):
    """Queued responses prove client submission, never server acceptance/effect resolution."""
    prefix = str(prefix)
    model = read_events(prefix + '.decisions.jsonl')
    engine = read_events(prefix + '.trace.jsonl')
    groups = defaultdict(list)
    wires_by_id = defaultdict(list)
    for row in model + engine:
        if row.get('question_id') is not None:
            groups[(str(row['question_id']), row.get('event'))].append(row)
    for row in engine:
        if row.get('event') == 'wire_response_queued':
            for qid in row.get('question_ids', []):
                wires_by_id[str(qid)].append(row)
    ids = {str(r.get('question_id')) for r in model if r.get('question_id') is not None}
    ids.update(str(r['question_id']) for r in engine if r.get('question_id') is not None)
    decisions = []
    for qid in sorted(ids, key=lambda value: (not value.isdecimal(), int(value) if value.isdecimal() else value)):
        emitted, read, decoded, final = [groups[(qid, key)] for key in (
            'model_answer_written', 'answer_read', 'selection_decoded', 'selection_final')]
        questions, failures = groups[(qid, 'model_question')], groups[(qid, 'model_failed')]
        wires = wires_by_id[qid]
        same = bool(emitted and read and str(emitted[-1].get('answer')) == str(read[-1].get('answer')))
        selected = bool(same and decoded and final and wires and not final[-1].get('repaired_by_script'))
        if selected:
            keys = ('index', 'code', 'controller', 'location', 'sequence')
            compact = lambda rows: [tuple(r.get(k) for k in keys) for r in rows or []]
            expected = final[-1].get('selected') or []
            try:
                payload = bytes([len(expected), *[r['wire_index'] for r in expected]]).hex()
                selected = compact(decoded[-1].get('selected')) == compact(expected) and payload == wires[-1].get('payload_hex')
            except (TypeError, ValueError, KeyError):
                selected = False
        decisions.append({'question_id': qid, 'kind': (emitted or questions or failures or [{}])[-1].get('kind'),
            'model_failure': failures[-1].get('status') if failures else None,
            'model_answer': emitted[-1].get('answer') if emitted else None,
            'model_original_answer': emitted[-1].get('model_original_answer', emitted[-1].get('answer')) if emitted else None,
            'resource_guard': emitted[-1].get('resource_guard') if emitted else None,
            'client_read_same_answer': same,
            'status': 'client_selection_submitted' if selected else 'client_answer_read' if same else 'unconfirmed',
            'response_observed': bool(wires),
            'decoded_selection': decoded[-1].get('selected') if decoded else None,
            'final_selection': final[-1] if final else None,
            'wire_payload_hex': wires[-1].get('payload_hex') if wires else None,
            'server_acceptance_confirmed': False})
    return {'schema': 1, 'decisions': decisions,
            'fallbacks': [r for r in engine if r.get('event') == 'fallback'],
            'engine_trace_available': bool(engine), 'model_trace_available': bool(model),
            'limitations': '客户端提交响应不证明服务器接受或效果成功结算；缺失回执不能归因为模型执行。'}
