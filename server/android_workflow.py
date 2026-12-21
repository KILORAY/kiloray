"""Real host-side workflow executor for the owned guest.

Workflows run as background threads against the same AndroidAPI dispatch the
HTTP surface uses: steps/flow/loop/exception_handlers/throw_if_empty are all
executed for real, with per-step records, cancellation and persisted history.
Executions interrupted by a service restart are marked INTERRUPTED, never
silently reported as completed.
"""
import json
import os
import re
import subprocess
import threading
import time
import uuid
from android_errors import AndroidError


def _now():
    return int(time.time() * 1000)


def re_fullmatch_id(value):
    return bool(re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value))


class WorkflowOps:
    OPS = {'workflow/execute', 'workflow/run_step', 'workflow/current_execution', 'workflow/execution_get',
           'workflow/execution_history', 'workflow/cancel', 'workflow/script_list', 'workflow/script_detail'}

    def _wf_dir(self, identity):
        directory = self.state / 'workflows' / identity
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _wf_state(self, identity):
        if not hasattr(self, '_workflow_runtime'):
            self._workflow_runtime = {}
        with self.lock:
            state = self._workflow_runtime.get(identity)
            if state is None:
                state = {'current': None, 'cancel': threading.Event(), 'history': None}
                self._workflow_runtime[identity] = state
        return state

    def _load_json(self, path, default):
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text())
        except (ValueError, OSError):
            return default

    def _save_json(self, path, data):
        temporary = path.with_name('%s.%s.tmp' % (path.name, uuid.uuid4().hex[:8]))
        temporary.write_text(json.dumps(data, ensure_ascii=False))
        os.chmod(temporary, 0o600)
        temporary.replace(path)

    def _history(self, identity):
        state = self._wf_state(identity)
        if state['history'] is None:
            records = self._load_json(self._wf_dir(identity) / 'executions.json', [])
            for record in records:
                if record.get('status') in ('PENDING', 'RUNNING'):
                    record['status'] = 'INTERRUPTED'
                    record['error'] = 'Service restarted before the execution finished'
                    record['end_time'] = record.get('end_time') or _now()
            state['history'] = records
            self._save_json(self._wf_dir(identity) / 'executions.json', records)
        return state['history']

    def _persist_execution(self, identity, execution):
        history = self._history(identity)
        history[:] = [row for row in history if row['execution_id'] != execution['execution_id']]
        history.insert(0, json.loads(json.dumps(execution)))
        del history[100:]
        self._save_json(self._wf_dir(identity) / 'executions.json', history)

    def _validate_content(self, content):
        if not isinstance(content, dict):
            raise AndroidError('workflow content object is required', 400)
        steps = content.get('steps')
        if not isinstance(steps, dict) or not 1 <= len(steps) <= 64:
            raise AndroidError('workflow steps are required', 400)
        for step_id, step in steps.items():
            if not isinstance(step_id, str) or not re_fullmatch_id(step_id):
                raise AndroidError('Invalid step id', 400)
            if not isinstance(step, dict):
                raise AndroidError('Invalid step definition', 400)
            self._validate_actions(step.get('actions'))
            loop = step.get('loop')
            if loop is not None:
                if (not isinstance(loop, dict) or type(loop.get('max_count', 1)) is not int
                        or not 1 <= loop.get('max_count', 1) <= 100
                        or type(loop.get('interval', 0)) is not int or not 0 <= loop.get('interval', 0) <= 60000):
                    raise AndroidError('Invalid step loop', 400)
        flow = content.get('flow', list(steps.keys()))
        if not isinstance(flow, list) or not flow or any(step not in steps for step in flow):
            raise AndroidError('workflow flow must reference defined steps', 400)
        handlers = content.get('exception_handlers', [])
        if not isinstance(handlers, list) or len(handlers) > 16:
            raise AndroidError('Invalid exception_handlers', 400)
        for handler in handlers:
            if not isinstance(handler, dict) or not isinstance(handler.get('selector'), dict):
                raise AndroidError('exception handler requires a selector', 400)
            count = handler.get('max_trigger_count', 1)
            if type(count) is not int or not 1 <= count <= 20:
                raise AndroidError('Invalid max_trigger_count', 400)
        return steps, flow, handlers

    def _validate_actions(self, actions):
        if not isinstance(actions, list) or not 1 <= len(actions) <= 64:
            raise AndroidError('step actions are required', 400)
        for action in actions:
            if not isinstance(action, dict) or not isinstance(action.get('path'), str):
                raise AndroidError('Invalid workflow action', 400)
            path = action['path'].lstrip('/')
            if path not in self.SUPPORTED:
                raise AndroidError('Workflow action is not implemented: ' + path, 400)
            if action.get('params') is not None and not isinstance(action['params'], dict):
                raise AndroidError('Workflow action params must be an object', 400)
            empty = action.get('throw_if_empty')
            if empty is not None and (not isinstance(empty, list) or any(not isinstance(k, str) for k in empty)):
                raise AndroidError('Invalid throw_if_empty', 400)

    def _run_action(self, identity, action):
        path = action['path'].lstrip('/')
        result = self.v2(identity, path, action.get('params') or {}, {})
        if isinstance(result, tuple):
            result = {'binary_bytes': len(result[0])}
        for key in action.get('throw_if_empty') or []:
            value = result.get(key) if isinstance(result, dict) else None
            if value is None or value == '' or value == [] or value == {}:
                raise AndroidError('throw_if_empty: ' + key, 409)
        return result

    def _run_step(self, identity, step_id, step, handlers, triggers, cancel):
        record = {'step_id': step_id, 'succeed': False, 'error': None,
                  'start_time': _now(), 'end_time': None, 'duration': 0, 'action_results': []}
        loop = step.get('loop') or {}
        attempts = loop.get('max_count', 1)
        interval = loop.get('interval', 0)
        last_error = None
        for attempt in range(attempts):
            if cancel.is_set():
                raise AndroidError('Workflow cancelled', 409)
            record['action_results'] = []
            failed = None
            for action in step.get('actions', []):
                if cancel.is_set():
                    raise AndroidError('Workflow cancelled', 409)
                try:
                    record['action_results'].append(self._run_action(identity, action))
                except AndroidError as error:
                    failed = (action, error)
                    break
            if failed is None:
                record['succeed'] = True
                last_error = None
                break
            action, error = failed
            last_error = str(error)
            # Exception handlers: try to dismiss the blocking UI, then retry.
            handled = False
            for index, handler in enumerate(handlers):
                if triggers[index] >= handler.get('max_trigger_count', 1):
                    continue
                try:
                    outcome = self.v2(identity, 'accessibility/node',
                                      {'selector': handler['selector'], 'action': handler.get('action', 'click')}, {})
                except AndroidError:
                    continue
                if outcome.get('action_node'):
                    triggers[index] += 1
                    handled = True
                    try:
                        record['action_results'].append(self._run_action(identity, action))
                        failed = None
                    except AndroidError as retry_error:
                        last_error = str(retry_error)
                    break
            if failed is None and handled:
                record['succeed'] = True
                last_error = None
                break
            if attempt + 1 < attempts and interval:
                time.sleep(interval / 1000.0)
        record['error'] = None if record['succeed'] else last_error
        record['end_time'] = _now()
        record['duration'] = record['end_time'] - record['start_time']
        return record

    def _execute_async(self, identity, execution, steps, flow, handlers):
        state = self._wf_state(identity)
        cancel = state['cancel']
        with self.lock:
            lock = self.locks.setdefault(identity, threading.RLock())
        execution['status'] = 'RUNNING'
        execution['start_time'] = _now()
        triggers = [0] * len(handlers)
        try:
            for step_id in flow:
                if cancel.is_set():
                    execution['status'] = 'CANCELLED'
                    execution['error'] = 'Workflow cancelled'
                    break
                with lock:
                    record = self._run_step(identity, step_id, steps[step_id], handlers, triggers, cancel)
                execution['records'].append(record)
                if not record['succeed']:
                    execution['status'] = 'FAILED'
                    execution['error'] = 'Step %s failed: %s' % (step_id, record['error'])
                    break
            else:
                execution['status'] = 'COMPLETED'
        except AndroidError as error:
            execution['status'] = 'CANCELLED' if cancel.is_set() else 'FAILED'
            execution['error'] = str(error)
        except (OSError, subprocess.SubprocessError):
            execution['status'] = 'FAILED'
            execution['error'] = 'Android transport unavailable'
        finally:
            execution['end_time'] = _now()
            with lock:
                self._persist_execution(identity, execution)
            state['current'] = None

    def workflow_execute(self, identity, body, query, fields=None):
        if getattr(self, 'automation', None) and self.automation.occupied(identity):
            raise AndroidError('已有自动化脚本正在运行', 409)
        content = body.get('content')
        steps, flow, handlers = self._validate_content(content)
        state = self._wf_state(identity)
        current = state['current']
        if current is not None and current['status'] in ('PENDING', 'RUNNING'):
            raise AndroidError('A workflow execution is already running', 409)
        workflow_id = body.get('id') or uuid.uuid4().hex[:12]
        if not isinstance(workflow_id, str) or not re_fullmatch_id(workflow_id):
            raise AndroidError('Invalid workflow id', 400)
        name = body.get('name') or workflow_id
        if not isinstance(name, str) or len(name) > 256:
            raise AndroidError('Invalid workflow name', 400)
        scripts = self._load_json(self._wf_dir(identity) / 'scripts.json', {})
        scripts[workflow_id] = {'id': workflow_id, 'name': name, 'content': content, 'updated_at': _now()}
        self._save_json(self._wf_dir(identity) / 'scripts.json', scripts)
        execution = {'execution_id': uuid.uuid4().hex[:12], 'workflow_id': workflow_id, 'workflow_name': name,
                     'status': 'PENDING', 'start_time': None, 'end_time': None,
                     'variables': None, 'error': None, 'records': []}
        state['cancel'] = threading.Event()
        state['current'] = execution
        snapshot = json.loads(json.dumps(execution))
        thread = threading.Thread(target=self._execute_async,
                                  args=(identity, execution, steps, flow, handlers), daemon=True)
        thread.start()
        return snapshot

    def workflow_run_step(self, identity, body, query, fields=None):
        step = body.get('step') or body.get('content') or body
        if not isinstance(step, dict):
            raise AndroidError('step object is required', 400)
        self._validate_actions(step.get('actions'))
        with self.lock:
            lock = self.locks.setdefault(identity, threading.RLock())
        with lock:
            record = self._run_step(identity, body.get('step_id', 'ad-hoc'), step, [], [], threading.Event())
        return record

    def workflow_current_execution(self, identity, body, query, fields=None):
        current = self._wf_state(identity)['current']
        return json.loads(json.dumps(current)) if current else None

    def _find_execution(self, identity, execution_id):
        current = self._wf_state(identity)['current']
        if current and current['execution_id'] == execution_id:
            return current
        for record in self._history(identity):
            if record['execution_id'] == execution_id:
                return record
        return None

    def workflow_execution_get(self, identity, body, query, fields=None):
        execution_id = body.get('execution_id')
        if not isinstance(execution_id, str):
            raise AndroidError('execution_id is required', 400)
        record = self._find_execution(identity, execution_id)
        if record is None:
            raise AndroidError('Execution not found', 404)
        return json.loads(json.dumps(record))

    def workflow_execution_history(self, identity, body, query, fields=None):
        workflow_id = body.get('workflow_id')
        limit = body.get('limit', 50)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise AndroidError('Invalid limit', 400)
        records = self._history(identity)
        if workflow_id is not None:
            records = [row for row in records if row['workflow_id'] == workflow_id]
        return json.loads(json.dumps(records[:limit]))

    def workflow_cancel(self, identity, body, query, fields=None):
        state = self._wf_state(identity)
        current = state['current']
        if current is None or current['status'] not in ('PENDING', 'RUNNING'):
            return {'success': False, 'message': 'No running execution'}
        state['cancel'].set()
        return {'success': True, 'message': 'Workflow cancelled'}

    def workflow_script_list(self, identity, body, query, fields=None):
        scripts = self._load_json(self._wf_dir(identity) / 'scripts.json', {})
        rows = [{'id': row['id'], 'name': row['name'], 'updated_at': row['updated_at']} for row in scripts.values()]
        rows.sort(key=lambda row: row['updated_at'], reverse=True)
        return {'count': len(rows), 'scripts': rows}

    def workflow_script_detail(self, identity, body, query, fields=None):
        script_id = body.get('id', body.get('script_id'))
        scripts = self._load_json(self._wf_dir(identity) / 'scripts.json', {})
        if not isinstance(script_id, str) or script_id not in scripts:
            raise AndroidError('Workflow script not found', 404)
        return scripts[script_id]
