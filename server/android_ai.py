"""AI agent tasks and skills for the owned guest.

task_run drives a real LLM tool-calling loop (OpenAI-compatible
chat/completions over HTTPS) whose tools are the same AndroidAPI operations
the HTTP surface exposes. Configuration is stored 0600 per instance; API keys
are never written to logs or task events. The `responses` API type is an
honest 501 until implemented.
"""
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from android_errors import AndroidError

# Tool names must match [A-Za-z0-9_-]; map them back to real API paths.
AGENT_TOOLS = {
    'observe_screen': ('accessibility/dump_compact', {}),
    'display_info': ('display/info', {}),
    'top_activity': ('activity/top_activity', {}),
    'package_list': ('package/list', {}),
    'start_app': ('activity/start', {'package_name': 'string'}),
    'launch_app': ('activity/launch_app', {'package_name': 'string', 'grant_all_permissions': 'boolean'}),
    'click': ('input/click', {'x': 'integer', 'y': 'integer'}),
    'swipe': ('input/swipe', {'start_x': 'integer', 'start_y': 'integer', 'end_x': 'integer', 'end_y': 'integer', 'duration': 'integer'}),
    'input_text': ('input/text', {'text': 'string', 'clear': 'boolean', 'submit': 'boolean'}),
    'key_event': ('input/keyevent', {'key_code': 'integer'}),
    'ui_node': ('accessibility/node', {'selector': 'object', 'action': 'string', 'action_params': 'object', 'wait_timeout': 'integer'}),
    'screenshot_url': ('screenshot/data_url', {}),
    'get_skill': ('ai/skill_get', {'name': 'string'}),
}

BUILTIN_SKILLS = {
    'open_app': {
        'display_name': '打开应用', 'description': '打开指定应用并验证前台页面',
        'scenarios': '当用户要求打开某个应用时使用', 'observe_mode': 'dump_compact',
        'content': '# 打开应用\n\n## 步骤\n1. 用 package_list 确认包名是否已安装\n2. 首启授权场景用 launch_app（grant_all_permissions=true），否则用 start_app\n3. 用 top_activity 验证应用确实到了前台\n',
    },
    'browse_and_read': {
        'display_name': '浏览器搜索与阅读', 'description': '在云机浏览器打开网页并提取页面文本',
        'scenarios': '当用户要求在云机里搜索或阅读网页时使用', 'observe_mode': 'dump_compact',
        'content': '# 浏览器搜索与阅读\n\n## 步骤\n1. 用 start_activity 不可用时改用 ui_node/点击；优先包名 mark.via，其次 com.android.chrome\n2. 通过 activity/browse 打开目标 URL（如可用）\n3. 用 observe_screen 读取页面文本，必要时用 ui_node 点击结果进入详情页\n4. 整理结论；只观察不操作时不要额外点击\n',
    },
    'input_and_search': {
        'display_name': '输入与搜索', 'description': '在输入框中输入文本并提交搜索',
        'scenarios': '当用户要求填写表单或搜索框时使用', 'observe_mode': 'dump_compact',
        'content': '# 输入与搜索\n\n## 步骤\n1. 用 ui_node 定位输入框（class_name=android.widget.EditText 或 resource_id）\n2. action=set_text 写入文本（自动清空旧内容，支持中文）\n3. 用 key_event key_code=66 提交，或 ui_node 点击搜索按钮\n4. 用 observe_screen 验证结果\n',
    },
    'observe_screen': {
        'display_name': '屏幕观察', 'description': '观察当前界面并决定下一步操作',
        'scenarios': '任何操作前后需要确认页面状态时使用', 'observe_mode': 'dump_compact',
        'content': '# 屏幕观察\n\n## 步骤\n1. 文本/表单页面优先 observe_screen（紧凑层级）\n2. 需要视觉布局/图标/坐标时用 screenshot_url\n3. 用 display_info 获取分辨率，规划点击坐标\n4. 每个关键动作后重新观察\n',
    },
}

DEFAULT_SYSTEM_PROMPT = (
    '你是 Android 云机自动化代理。只能使用提供的工具操作设备；每个关键动作后用 observe_screen 或 '
    'top_activity 验证真实状态，不要假设操作成功。优先用 ui_node 结构化定位，坐标点击作为兜底。'
    '完成任务后用简短中文总结实际结果。')


def _now():
    return int(time.time() * 1000)


class AiOps:
    OPS = {'ai_agent/config_set', 'ai_agent/config_get', 'ai_agent/task_run', 'ai_agent/task_status',
           'ai_agent/task_stop', 'ai_agent/task_list', 'ai_agent/task_detail', 'ai_agent/task_delete',
           'ai_agent/stop', 'ai/skill_list', 'ai/skill_get', 'ai/skill_install', 'ai/skill_uninstall'}

    def _ai_dir(self, identity):
        directory = self.state / 'ai-agent' / identity
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _ai_runtime(self, identity):
        with self.lock:
            if not hasattr(self, '_ai_tasks'):
                self._ai_tasks = {}
            runtime = self._ai_tasks.get(identity)
            if runtime is None:
                # 'store' serialises every read-modify-write of tasks.json and every
                # change to 'running', so a reader can never observe a task that is
                # 'running' on disk but already released in memory.
                runtime = {'running': {}, 'store': threading.RLock()}
                self._ai_tasks[identity] = runtime
        return runtime

    def _load_tasks(self, identity):
        with self._ai_runtime(identity)['store']:
            path = self._ai_dir(identity) / 'tasks.json'
            if not path.exists():
                return []
            try:
                tasks = json.loads(path.read_text())
            except (ValueError, OSError):
                return []
            running = self._ai_runtime(identity)['running']
            changed = False
            for task in tasks:
                if task.get('status') == 'running' and task['task_id'] not in running:
                    task['status'] = 'failed'
                    task['error'] = 'Service restarted before the task finished'
                    task['finished_at'] = task.get('finished_at') or _now()
                    changed = True
            if changed:
                self._save_tasks(identity, tasks)
            return tasks

    def _save_tasks(self, identity, tasks):
        with self._ai_runtime(identity)['store']:
            path = self._ai_dir(identity) / 'tasks.json'
            temporary = path.with_name('tasks.%s.tmp' % uuid.uuid4().hex[:8])
            temporary.write_text(json.dumps(tasks, ensure_ascii=False))
            os.chmod(temporary, 0o600)
            temporary.replace(path)

    def _config(self, identity):
        path = self._ai_dir(identity) / 'config.json'
        config = {'provider': '', 'model': '', 'base_url': '', 'api_key': '',
                  'max_turns': 50, 'system_prompt': '', 'api_type': 'chat_completions'}
        if path.exists():
            try:
                config.update(json.loads(path.read_text()))
            except (ValueError, OSError):
                pass
        return config

    def ai_agent_config_set(self, identity, body, query, fields=None):
        config = self._config(identity)
        for key in ('provider', 'model', 'base_url', 'api_key', 'system_prompt'):
            if key in body:
                if not isinstance(body[key], str) or len(body[key]) > 8192:
                    raise AndroidError('Invalid ' + key, 400)
                config[key] = body[key]
        if 'base_url' in body and config['base_url'] and not re.fullmatch(r'https?://[^\s]{1,512}', config['base_url']):
            raise AndroidError('base_url must be http(s)', 400)
        if 'max_turns' in body:
            if type(body['max_turns']) is not int or not 1 <= body['max_turns'] <= 200:
                raise AndroidError('Invalid max_turns', 400)
            config['max_turns'] = body['max_turns']
        if 'api_type' in body:
            if body['api_type'] not in ('chat_completions', 'responses'):
                raise AndroidError('api_type must be chat_completions or responses', 400)
            config['api_type'] = body['api_type']
        path = self._ai_dir(identity) / 'config.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(config, ensure_ascii=False))
        os.chmod(temporary, 0o600)
        temporary.replace(path)
        return {'saved': True}

    def ai_agent_config_get(self, identity, body, query, fields=None):
        return self._config(identity)

    def _tool_schemas(self):
        schemas = []
        for name, (path, params) in AGENT_TOOLS.items():
            properties = {}
            for key, kind in params.items():
                properties[key] = {'type': {'string': 'string', 'integer': 'integer',
                                            'boolean': 'boolean', 'object': 'object'}[kind]}
            schemas.append({'type': 'function', 'function': {
                'name': name, 'description': 'Android API ' + path,
                'parameters': {'type': 'object', 'properties': properties}}})
        return schemas

    def _responses_tool_schemas(self):
        return [{'type': 'function', 'name': s['function']['name'],
                 'description': s['function']['description'],
                 'parameters': s['function']['parameters']} for s in self._tool_schemas()]

    def _responses(self, config, instructions, input_items, tools, previous_response_id=None):
        url = config['base_url'].rstrip('/') + '/responses'
        payload = {'model': config['model'], 'instructions': instructions,
                   'input': input_items, 'tools': tools}
        if previous_response_id:
            payload['previous_response_id'] = previous_response_id
        request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                         headers={'Content-Type': 'application/json',
                                                  'Authorization': 'Bearer ' + config['api_key']})
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read(16 * 1024 * 1024))

    def _chat(self, config, messages, tools):
        url = config['base_url'].rstrip('/') + '/chat/completions'
        payload = {'model': config['model'], 'messages': messages, 'tools': tools, 'tool_choice': 'auto'}
        request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                         headers={'Content-Type': 'application/json',
                                                  'Authorization': 'Bearer ' + config['api_key']})
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(response.read(16 * 1024 * 1024))

    def _run_task(self, identity, task, config, overrides):
        runtime = self._ai_runtime(identity)
        cancel = runtime['running'].get(task['task_id'])
        with self.lock:
            lock = self.locks.setdefault(identity, threading.RLock())
        events = task['events']
        def emit(kind, **extra):
            events.append(dict({'taskId': task['task_id'], 'type': kind, 'timestamp': _now()}, **extra))
            del events[:-500]
        emit('RUN_STARTED')
        model = overrides.get('model') or config['model']
        max_turns = overrides.get('max_turns') or config['max_turns']
        system_prompt = overrides.get('system_prompt') or config['system_prompt'] or DEFAULT_SYSTEM_PROMPT
        api_type = overrides.get('api_type') or config.get('api_type') or 'chat_completions'
        run_config = dict(config, model=model)
        messages = [{'role': 'system', 'content': system_prompt},
                    {'role': 'user', 'content': task['task']}]
        tools = self._responses_tool_schemas() if api_type == 'responses' else self._tool_schemas()
        prev_resp_id = None
        next_input = task['task']
        try:
            for _ in range(max_turns):
                if cancel is not None and cancel.is_set():
                    task['status'] = 'cancelled'
                    emit('RUN_CANCELLED')
                    return
                if api_type == 'responses':
                    response = self._responses(run_config, system_prompt, next_input, tools, prev_resp_id)
                    prev_resp_id = response.get('id') or prev_resp_id
                    output_items = response.get('output') or []
                    calls = [it for it in output_items if it.get('type') == 'function_call']
                    if not calls:
                        text = response.get('output_text') or ''
                        if not text:
                            parts = []
                            for it in output_items:
                                if it.get('type') == 'message':
                                    for c in it.get('content') or []:
                                        if c.get('text'):
                                            parts.append(c['text'])
                            text = '\n'.join(parts)
                        task['result'] = text
                        task['status'] = 'completed'
                        emit('MESSAGE', content=text[:8000])
                        emit('RUN_FINISHED')
                        return
                    tool_outputs = []
                    for call in calls:
                        if cancel is not None and cancel.is_set():
                            task['status'] = 'cancelled'
                            emit('RUN_CANCELLED')
                            return
                        name = call.get('name', '')
                        try:
                            arguments = json.loads(call.get('arguments') or '{}')
                        except ValueError:
                            arguments = {}
                        emit('TOOL_CALL', tool=name, arguments=arguments)
                        if name not in AGENT_TOOLS:
                            outcome = {'error': 'Unknown tool'}
                        else:
                            path = AGENT_TOOLS[name][0]
                            try:
                                with lock:
                                    outcome = self.v2(identity, path, arguments if isinstance(arguments, dict) else {}, {})
                                if isinstance(outcome, tuple):
                                    outcome = {'binary_bytes': len(outcome[0])}
                            except AndroidError as error:
                                outcome = {'error': str(error), 'code': error.code}
                            except (OSError, subprocess.SubprocessError):
                                outcome = {'error': 'Android transport unavailable'}
                        encoded = json.dumps(outcome, ensure_ascii=False)
                        emit('TOOL_RESULT', tool=name, result=encoded[:4000])
                        tool_outputs.append({'type': 'function_call_output',
                                             'call_id': call.get('call_id') or call.get('id', ''),
                                             'output': encoded[:16000]})
                    next_input = tool_outputs
                    continue
                response = self._chat(run_config, messages, tools)
                choice = (response.get('choices') or [{}])[0]
                message = choice.get('message') or {}
                calls = message.get('tool_calls')
                if not calls:
                    text = message.get('content') or ''
                    task['result'] = text
                    task['status'] = 'completed'
                    emit('MESSAGE', content=text[:8000])
                    emit('RUN_FINISHED')
                    return
                messages.append({'role': 'assistant', 'content': message.get('content') or '',
                                 'tool_calls': calls})
                for call in calls:
                    if cancel is not None and cancel.is_set():
                        task['status'] = 'cancelled'
                        emit('RUN_CANCELLED')
                        return
                    function = call.get('function') or {}
                    name = function.get('name', '')
                    try:
                        arguments = json.loads(function.get('arguments') or '{}')
                    except ValueError:
                        arguments = {}
                    emit('TOOL_CALL', tool=name, arguments=arguments)
                    if name not in AGENT_TOOLS:
                        outcome = {'error': 'Unknown tool'}
                    else:
                        path = AGENT_TOOLS[name][0]
                        try:
                            with lock:
                                outcome = self.v2(identity, path, arguments if isinstance(arguments, dict) else {}, {})
                            if isinstance(outcome, tuple):
                                outcome = {'binary_bytes': len(outcome[0])}
                        except AndroidError as error:
                            outcome = {'error': str(error), 'code': error.code}
                        except (OSError, subprocess.SubprocessError):
                            outcome = {'error': 'Android transport unavailable'}
                    encoded = json.dumps(outcome, ensure_ascii=False)
                    emit('TOOL_RESULT', tool=name, result=encoded[:4000])
                    messages.append({'role': 'tool', 'tool_call_id': call.get('id', ''),
                                     'content': encoded[:16000]})
            task['status'] = 'failed'
            task['error'] = 'max_turns exceeded'
            emit('RUN_ERROR', error=task['error'])
        except urllib.error.HTTPError as error:
            task['status'] = 'failed'
            task['error'] = 'LLM API returned HTTP %d' % error.code
            emit('RUN_ERROR', error=task['error'])
        except (urllib.error.URLError, OSError, ValueError):
            task['status'] = 'failed'
            task['error'] = 'LLM transport unavailable'
            emit('RUN_ERROR', error=task['error'])
        finally:
            # Persist the final state first, then release the running slot, all
            # under the store lock (see _ai_runtime).
            with runtime['store']:
                task['finished_at'] = _now()
                tasks = self._load_tasks(identity)
                tasks = [row for row in tasks if row['task_id'] != task['task_id']]
                tasks.insert(0, task)
                self._save_tasks(identity, tasks[:50])
                runtime['running'].pop(task['task_id'], None)

    def ai_agent_task_run(self, identity, body, query, fields=None):
        content = body.get('content')
        if not isinstance(content, str) or not content.strip() or len(content) > 8000:
            raise AndroidError('content task description is required', 400)
        config = self._config(identity)
        if not config['api_key'] or not config['model'] or not config['base_url']:
            raise AndroidError('AI agent is not configured; call ai_agent/config_set first', 409)
        overrides = {}
        for key in ('model', 'system_prompt', 'api_type'):
            if key in body:
                if not isinstance(body[key], str):
                    raise AndroidError('Invalid ' + key, 400)
                overrides[key] = body[key]
        if 'max_turns' in body:
            if type(body['max_turns']) is not int or not 1 <= body['max_turns'] <= 200:
                raise AndroidError('Invalid max_turns', 400)
            overrides['max_turns'] = body['max_turns']
        if overrides.get('api_type', config['api_type']) not in ('chat_completions', 'responses'):
            raise AndroidError('api_type must be chat_completions or responses', 400)
        runtime = self._ai_runtime(identity)
        with runtime['store']:
            if runtime['running']:
                raise AndroidError('An AI task is already running on this instance', 409)
            task = {'task_id': 'r_' + uuid.uuid4().hex[:12], 'task': content, 'status': 'running',
                    'created_at': _now(), 'finished_at': None, 'error': None, 'result': None, 'events': []}
            cancel = threading.Event()
            runtime['running'][task['task_id']] = cancel
            tasks = self._load_tasks(identity)
            tasks.insert(0, task)
            self._save_tasks(identity, tasks[:50])
        threading.Thread(target=self._run_task, args=(identity, task, config, overrides), daemon=True).start()
        return {'task_id': task['task_id'], 'status': 'running'}

    def _get_task(self, identity, task_id):
        if not isinstance(task_id, str):
            raise AndroidError('task_id is required', 400)
        for task in self._load_tasks(identity):
            if task['task_id'] == task_id:
                return task
        raise AndroidError('Task not found', 404)

    def ai_agent_task_status(self, identity, body, query, fields=None):
        task = self._get_task(identity, body.get('task_id'))
        return {'task_id': task['task_id'], 'status': task['status'], 'created_at': task['created_at'],
                'finished_at': task['finished_at'], 'error': task['error']}

    def _stop_task(self, identity, task):
        runtime = self._ai_runtime(identity)
        cancel = runtime['running'].get(task['task_id'])
        if cancel is None:
            return {'stopped': False, 'task_id': task['task_id'], 'message': 'Task is not running'}
        cancel.set()
        return {'stopped': True, 'task_id': task['task_id']}

    def ai_agent_task_stop(self, identity, body, query, fields=None):
        return self._stop_task(identity, self._get_task(identity, body.get('task_id')))

    def ai_agent_stop(self, identity, body, query, fields=None):
        runtime = self._ai_runtime(identity)
        if not runtime['running']:
            return {'stopped': False, 'message': 'No running AI task'}
        task_id = next(iter(runtime['running']))
        return self._stop_task(identity, self._get_task(identity, task_id))

    def ai_agent_task_list(self, identity, body, query, fields=None):
        limit = body.get('limit', 20)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise AndroidError('Invalid limit', 400)
        tasks = self._load_tasks(identity)[:limit]
        return {'tasks': [{'task_id': row['task_id'], 'task': row['task'], 'status': row['status'],
                           'created_at': row['created_at'], 'finished_at': row['finished_at']} for row in tasks]}

    def ai_agent_task_detail(self, identity, body, query, fields=None):
        task = self._get_task(identity, body.get('task_id'))
        return {'task_id': task['task_id'], 'status': task['status'], 'events': task['events'],
                'result': task.get('result'), 'error': task['error']}

    def ai_agent_task_delete(self, identity, body, query, fields=None):
        with self._ai_runtime(identity)['store']:
            task = self._get_task(identity, body.get('task_id'))
            if task['status'] == 'running':
                raise AndroidError('Stop the running task before deleting it', 409)
            tasks = [row for row in self._load_tasks(identity) if row['task_id'] != task['task_id']]
            self._save_tasks(identity, tasks)
        return {'deleted': True, 'task_id': task['task_id']}

    # ---- skills --------------------------------------------------------------
    def _external_skills(self, identity):
        directory = self._ai_dir(identity) / 'skills'
        meta_path = directory / 'skills.json'
        if not meta_path.exists():
            return {}
        try:
            return json.loads(meta_path.read_text())
        except (ValueError, OSError):
            return {}

    def ai_skill_list(self, identity, body, query, fields=None):
        skills = []
        for name, skill in BUILTIN_SKILLS.items():
            skills.append({'name': name, 'display_name': skill['display_name'], 'description': skill['description'],
                           'scenarios': skill['scenarios'], 'source': 'builtin'})
        for name, meta in self._external_skills(identity).items():
            skills.append({'name': name, 'display_name': meta.get('display_name', name),
                           'description': meta.get('description', ''), 'scenarios': meta.get('scenarios', ''),
                           'source': 'external'})
        return {'skills': skills, 'count': len(skills)}

    def ai_skill_get(self, identity, body, query, fields=None):
        name = body.get('name')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
            raise AndroidError('Invalid skill name', 400)
        if name in BUILTIN_SKILLS:
            return dict({'name': name, 'source': 'builtin'}, **BUILTIN_SKILLS[name])
        meta = self._external_skills(identity).get(name)
        content_path = self._ai_dir(identity) / 'skills' / (name + '.md')
        if meta is None or not content_path.exists():
            raise AndroidError('Skill not found', 404)
        return dict({'name': name, 'source': 'external', 'content': content_path.read_text()}, **meta)

    def ai_skill_install(self, identity, body, query, fields=None):
        name, content = body.get('name'), body.get('content')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
            raise AndroidError('Skill name allows letters/digits/underscore/hyphen only', 400)
        if name in BUILTIN_SKILLS:
            raise AndroidError('Builtin skill names cannot be overwritten', 400)
        if not isinstance(content, str) or not content.strip() or len(content.encode()) > 65536:
            raise AndroidError('Skill markdown content is required (max 64KiB)', 400)
        heading = re.search(r'^#\s+(.+)$', content, re.M)
        description = ''
        for line in content.splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith('#'):
                description = stripped[:256]
                break
        directory = self._ai_dir(identity) / 'skills'
        directory.mkdir(exist_ok=True)
        (directory / (name + '.md')).write_text(content)
        meta = self._external_skills(identity)
        meta[name] = {'display_name': heading.group(1).strip()[:128] if heading else name,
                      'description': description, 'scenarios': '', 'installed_at': _now()}
        temporary = directory / 'skills.tmp'
        temporary.write_text(json.dumps(meta, ensure_ascii=False))
        os.chmod(temporary, 0o600)
        temporary.replace(directory / 'skills.json')
        return {'installed': True, 'name': name}

    def ai_skill_uninstall(self, identity, body, query, fields=None):
        name = body.get('name')
        if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
            raise AndroidError('Invalid skill name', 400)
        if name in BUILTIN_SKILLS:
            raise AndroidError('Builtin skills cannot be uninstalled', 400)
        meta = self._external_skills(identity)
        if name not in meta:
            raise AndroidError('Skill not found', 404)
        directory = self._ai_dir(identity) / 'skills'
        meta.pop(name)
        temporary = directory / 'skills.tmp'
        temporary.write_text(json.dumps(meta, ensure_ascii=False))
        os.chmod(temporary, 0o600)
        temporary.replace(directory / 'skills.json')
        content_path = directory / (name + '.md')
        if content_path.exists():
            content_path.unlink()
        return {'uninstalled': True, 'name': name}
