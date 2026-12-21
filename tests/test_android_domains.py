"""Domain-mixin tests with explicit ADB/framework doubles (not device acceptance)."""
import contextlib
import json
import os
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from android_api import AndroidAPI, AndroidError
from android_errors import AndroidError as DomainError


class DomainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.api = AndroidAPI(lambda *_: {'code': 200, 'data': {}}, self.temp.name)
        self.identity = 'KILO' + 'B' * 20
        self.api.target = lambda _: {'db_id': self.identity, 'created': 'one', 'adb_port': 31000}
        self.commands = []
        self.framework_calls = []

    def tearDown(self):
        self.temp.cleanup()

    def record_text(self, responses=None):
        responses = responses or {}
        def text(identity, command):
            self.commands.append(command)
            for prefix, value in responses.items():
                if command.startswith(prefix):
                    return value() if callable(value) else value
            return ''
        self.api.text = text
        return text

    def record_framework(self, responses=None):
        responses = responses or {}
        def framework(identity, operation, payload=None):
            self.framework_calls.append((operation, payload))
            value = responses.get(operation, True)
            return value(payload) if callable(value) else value
        self.api.framework = framework
        return framework

    def wait_until(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(.02)
        return False

    # ---- input ---------------------------------------------------------------
    def test_unicode_text_pastes_via_clipboard_and_restores_previous_clip(self):
        self.record_text()
        self.record_framework({'clipboard.get': {'text': 'previous', 'length': 8}})
        data = self.api.v2(self.identity, 'input/text', {'text': '你好 world', 'clear': True, 'submit': True}, {})
        self.assertEqual(data, {'text': '你好 world', 'length': 8})
        self.assertIn('input keycombination 113 29', self.commands)
        self.assertIn('input keyevent 67', self.commands)
        self.assertIn('input keyevent 279', self.commands)
        self.assertIn('input keyevent 66', self.commands)
        sets = [payload for operation, payload in self.framework_calls if operation == 'clipboard.set']
        self.assertEqual(sets[0]['text'], '你好 world')
        self.assertEqual(sets[-1]['text'], 'previous')

    def test_empty_previous_clipboard_is_cleared_not_faked(self):
        self.record_text()
        self.record_framework({'clipboard.get': {'text': '', 'length': 0}})
        self.api.v2(self.identity, 'input/text', {'text': 'abc'}, {})
        self.assertEqual(self.framework_calls[-1][0], 'clipboard.clear')

    def test_swipe_hold_keeps_finger_down_until_next_gesture(self):
        self.record_text()
        self.api.v2(self.identity, 'input/swipe',
                    {'start_x': 100, 'start_y': 800, 'end_x': 100, 'end_y': 200, 'duration': 100, 'up_delay': -1}, {})
        self.assertTrue(any(c.startswith('input motionevent DOWN') for c in self.commands))
        self.assertFalse(any(c.startswith('input motionevent UP') for c in self.commands))
        self.commands.clear()
        self.api.v2(self.identity, 'input/click', {'x': 5, 'y': 6}, {})
        self.assertEqual(self.commands[0], 'input motionevent UP 100 200')
        self.assertEqual(self.commands[1], 'input tap 5 6')

    def test_key_combination_uses_keycombination(self):
        self.record_text()
        data = self.api.v2(self.identity, 'input/keyevent', {'key_codes': [113, 29]}, {})
        self.assertEqual(data, [113, 29])
        self.assertEqual(self.commands[-1], 'input keycombination 113 29')

    def test_scroll_bezier_repeat_last_absorbs_fling(self):
        self.record_text()
        self.api.v2(self.identity, 'input/scroll_bezier',
                    {'start_x': 200, 'start_y': 1600, 'end_x': 200, 'end_y': 200,
                     'duration': 100, 'clear_fling': 'repeat_last'}, {})
        moves = [c for c in self.commands if c.startswith('input motionevent MOVE')]
        last = moves[-1]
        self.assertGreaterEqual(sum(1 for c in moves if c == last), 4)
        self.assertTrue(self.commands[-1].startswith('input motionevent UP'))

    def test_motion_event_validates_actions_and_counts(self):
        self.record_text()
        data = self.api.v2(self.identity, 'input/motion_event', {'events': [
            {'action': 0, 'x': 10, 'y': 20, 'delay': 0},
            {'action': 2, 'x': 15, 'y': 25, 'delay': 0},
            {'action': 1, 'x': 20, 'y': 30, 'delay': 0}]}, {})
        self.assertEqual(data, {'sent_count': 3})
        with self.assertRaisesRegex(DomainError, 'action'):
            self.api.v2(self.identity, 'input/motion_event', {'events': [{'action': 9, 'x': 0, 'y': 0}]}, {})

    # ---- content providers -----------------------------------------------------
    def test_contact_add_inserts_real_rows_and_reads_back(self):
        def text(identity, command):
            self.commands.append(command)
            if command.startswith('content query') and 'raw_contacts' in command and "--projection '_id'" in command:
                return 'Row: 0 _id=7\n'
            if command.startswith('content query') and 'data/phones' in command and 'raw_contact_id=7' in command:
                if "--projection 'contact_id'" in command:
                    return 'Row: 0 contact_id=3\n'
                if "--projection 'display_name'" in command:
                    return 'Row: 0 display_name=张三\n'
                return 'Row: 0 data1=13800138000\n'
            if command.startswith('content query') and 'data/phones' in command and 'contact_id=3' in command:
                return 'Row: 0 data1=13800138000\n'
            return ''
        self.api.text = text
        data = self.api.v2(self.identity, 'contact/add', {'name': '张三', 'phone': '13800138000'}, {})
        self.assertEqual(data, [{'_id': 3, 'display_name': '张三', 'has_phone_number': 1, 'phones': ['13800138000']}])
        inserts = [c for c in self.commands if c.startswith('content insert')]
        self.assertTrue(any('raw_contacts' in c for c in inserts))
        self.assertTrue(any("'mimetype:s:vnd.android.cursor.item/phone_v2'" in c for c in inserts))
        self.assertTrue(any("'data1:s:张三'" in c for c in inserts))

    def test_sms_add_requires_real_readback(self):
        def text(identity, command):
            self.commands.append(command)
            if command.startswith('content query') and 'date=1700000000000' in command:
                if "--projection '_id'" in command:
                    return 'Row: 0 _id=11\n'
                if "--projection 'address'" in command:
                    return 'Row: 0 address=13800001234\n'
                if "--projection 'body'" in command:
                    return 'Row: 0 body=验证码 123456\n'
                if "--projection 'date'" in command:
                    return 'Row: 0 date=1700000000000\n'
                if "--projection 'type'" in command:
                    return 'Row: 0 type=1\n'
                if "--projection 'read'" in command:
                    return 'Row: 0 read=1\n'
                if "--projection 'seen'" in command:
                    return 'Row: 0 seen=1\n'
                if "--projection 'creator'" in command:
                    return 'Row: 0 creator=NULL\n'
            if command.startswith('content query') and 'data/phones' in command:
                return ''
            return ''
        self.api.text = text
        data = self.api.v2(self.identity, 'sms/add',
                           {'address': '13800001234', 'body': '验证码 123456', 'date': 1700000000000}, {})
        self.assertEqual(data[0]['_id'], 11)
        self.assertEqual(data[0]['type_name'], 'MESSAGE_TYPE_INBOX')
        self.assertIsNone(data[0]['creator'])

    def test_sms_receive_uses_framework_delivery(self):
        self.record_framework()
        self.assertTrue(self.api.v2(self.identity, 'sms/receive', {'sender': '13800001234', 'body': 'hi'}, {}))
        self.assertEqual(self.framework_calls[-1], ('sms.deliver', {'sender': '13800001234', 'body': 'hi'}))

    def test_sms_delete_must_confirm_removal(self):
        def text(identity, command):
            if command.startswith('content query'):
                return 'Row: 0 _id=5\n'
            return ''
        self.api.text = text
        with self.assertRaisesRegex(DomainError, 'not confirmed'):
            self.api.v2(self.identity, 'sms/delete', {'id': 5}, {})

    def test_calllog_add_maps_type_names(self):
        def text(identity, command):
            if command.startswith('content query') and 'call_log' in command and 'date=' in command:
                column = command.split('--projection ')[1].split(' ')[0].strip("'")
                values = {'_id': '4', 'number': '13900005678', 'type': '2', 'date': '1700000000000',
                          'duration': '120', 'new': '0', 'cached_name': 'NULL'}
                return 'Row: 0 %s=%s\n' % (column, values[column])
            return ''
        self.api.text = text
        data = self.api.v2(self.identity, 'calllog/add',
                           {'number': '13900005678', 'type': 2, 'duration': 120, 'date': 1700000000000}, {})
        self.assertEqual(data[0]['type_name'], 'OUTGOING_TYPE')
        self.assertEqual(data[0]['duration'], 120)

    # ---- permissions / packages ---------------------------------------------------
    def test_permission_set_verifies_grant_readback(self):
        state = {'granted': 'false', 'apply': True}
        def text(identity, command):
            self.commands.append(command)
            if command.startswith('dumpsys package'):
                return ('requested permissions:\n  android.permission.CAMERA\n\n'
                        'runtime permissions:\n  android.permission.CAMERA: granted=%s\n' % state['granted'])
            return ''
        self.api.text = text
        def shell(identity, command, checked=True, timeout=120):
            self.commands.append(command)
            if command.startswith('pm grant') and state['apply']:
                state['granted'] = 'true'
            return {'exit_code': 0, 'stdout': '', 'stderr': ''}
        self.api.shell = shell
        data = self.api.v2(self.identity, 'permission/set',
                           {'package_name': 'com.example.app', 'grant': True, 'permissions': ['android.permission.CAMERA']}, {})
        self.assertEqual(data['success_count'], 1)
        state['apply'] = False  # grant silently fails -> readback must catch it
        state['granted'] = 'false'
        with self.assertRaisesRegex(DomainError, 'readback'):
            self.api.v2(self.identity, 'permission/set',
                        {'package_name': 'com.example.app', 'grant': True, 'permissions': ['android.permission.CAMERA']}, {})

    def test_package_enabled_requires_state_readback(self):
        disabled = set()
        def text(identity, command):
            if command.startswith('pm disable-user'):
                disabled.add('com.example.app')
            if command.startswith('pm enable'):
                disabled.discard('com.example.app')
            if command == 'pm list packages -d':
                return ''.join('package:%s\n' % name for name in disabled)
            return ''
        self.api.text = text
        self.assertTrue(self.api.v2(self.identity, 'package/enabled', {'package_name': 'com.example.app', 'enabled': False}, {}))
        self.assertTrue(self.api.v2(self.identity, 'package/enabled', {'package_name': 'com.example.app', 'enabled': True}, {}))

    # ---- workflow --------------------------------------------------------------------
    def _fake_v2(self, handler):
        def v2(identity, operation, body, query, fields=None):
            return handler(operation, body)
        self.api.v2 = v2

    def _content(self):
        return {'steps': {'open': {'actions': [{'path': 'activity/start', 'params': {'package_name': 'com.android.settings'}}]}},
                'flow': ['open']}

    def test_workflow_executes_for_real_and_records_steps(self):
        calls = []
        self._fake_v2(lambda op, body: calls.append((op, body)) or True)
        execution = self.api.workflow_execute(self.identity, {'id': 'demo', 'name': '演示', 'content': self._content()}, {}, {})
        self.assertEqual(execution['status'], 'PENDING')
        self.assertTrue(self.wait_until(lambda: self.api._wf_state(self.identity)['current'] is None))
        history = self.api.workflow_execution_history(self.identity, {}, {})
        self.assertEqual(history[0]['status'], 'COMPLETED')
        self.assertEqual(history[0]['records'][0]['action_results'], [True])
        self.assertEqual(calls, [('activity/start', {'package_name': 'com.android.settings'})])
        scripts = self.api.workflow_script_list(self.identity, {}, {})
        self.assertEqual(scripts['scripts'][0]['id'], 'demo')
        detail = self.api.workflow_script_detail(self.identity, {'id': 'demo'}, {})
        self.assertEqual(detail['content'], self._content())

    def test_workflow_loop_retries_until_throw_if_empty_satisfied(self):
        attempts = {'n': 0}
        def handler(op, body):
            if op == 'accessibility/node':
                attempts['n'] += 1
                return {'clicked': True} if attempts['n'] >= 3 else {}
            return True
        self._fake_v2(handler)
        content = {'steps': {'wait': {'actions': [{'path': 'accessibility/node', 'params': {'selector': {'text': '显示'}},
                                                    'throw_if_empty': ['clicked']}],
                                       'loop': {'max_count': 5, 'interval': 0}}}, 'flow': ['wait']}
        self.api.workflow_execute(self.identity, {'content': content}, {}, {})
        self.assertTrue(self.wait_until(lambda: self.api._wf_state(self.identity)['current'] is None))
        history = self.api.workflow_execution_history(self.identity, {}, {})
        self.assertEqual(history[0]['status'], 'COMPLETED')
        self.assertEqual(attempts['n'], 3)

    def test_workflow_exception_handler_dismisses_popup_then_retries(self):
        state = {'blocked': True}
        def handler(op, body):
            if op == 'accessibility/node' and body.get('selector') == {'text': '关闭'}:
                state['blocked'] = False
                return {'count': 1, 'action_node': {'text': '关闭'}}
            if op == 'input/click':
                if state['blocked']:
                    raise DomainError('target obscured', 409)
                return {'x': 1, 'y': 2}
            return True
        self._fake_v2(handler)
        content = {'steps': {'tap': {'actions': [{'path': 'input/click', 'params': {'x': 1, 'y': 2}}]}},
                   'flow': ['tap'],
                   'exception_handlers': [{'name': '关闭弹窗', 'selector': {'text': '关闭'}, 'action': 'click', 'max_trigger_count': 3}]}
        self.api.workflow_execute(self.identity, {'content': content}, {}, {})
        self.assertTrue(self.wait_until(lambda: self.api._wf_state(self.identity)['current'] is None))
        history = self.api.workflow_execution_history(self.identity, {}, {})
        self.assertEqual(history[0]['status'], 'COMPLETED')

    def test_workflow_failure_is_recorded_not_hidden(self):
        def handler(op, body):
            raise DomainError('package missing', 404)
        self._fake_v2(handler)
        self.api.workflow_execute(self.identity, {'content': self._content()}, {}, {})
        self.assertTrue(self.wait_until(lambda: self.api._wf_state(self.identity)['current'] is None))
        history = self.api.workflow_execution_history(self.identity, {}, {})
        self.assertEqual(history[0]['status'], 'FAILED')
        self.assertIn('package missing', history[0]['error'])

    def test_workflow_cancel_stops_running_execution(self):
        started = threading.Event()
        def handler(op, body):
            started.set()
            time.sleep(.3)
            return True
        self._fake_v2(handler)
        content = {'steps': {'s%d' % i: {'actions': [{'path': 'input/click', 'params': {'x': i, 'y': i}}]} for i in range(8)},
                   'flow': ['s%d' % i for i in range(8)]}
        self.api.workflow_execute(self.identity, {'content': content}, {}, {})
        self.assertTrue(started.wait(5))
        result = self.api.workflow_cancel(self.identity, {}, {})
        self.assertTrue(result['success'])
        self.assertTrue(self.wait_until(lambda: self.api._wf_state(self.identity)['current'] is None))
        history = self.api.workflow_execution_history(self.identity, {}, {})
        self.assertEqual(history[0]['status'], 'CANCELLED')

    def test_workflow_rejects_unknown_action_paths_at_submit(self):
        content = {'steps': {'x': {'actions': [{'path': 'media/inject', 'params': {}}]}}, 'flow': ['x']}
        with self.assertRaisesRegex(DomainError, 'not implemented'):
            self.api.workflow_execute(self.identity, {'content': content}, {}, {})

    # ---- AI agent ---------------------------------------------------------------------
    def test_ai_config_is_private_and_roundtrips(self):
        self.api.ai_agent_config_set(self.identity, {'provider': 'openai', 'model': 'gpt-4o',
                                                     'base_url': 'https://api.example.com/v1', 'api_key': 'sk-secret'}, {}, {})
        path = pathlib.Path(self.temp.name) / 'ai-agent' / self.identity / 'config.json'
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        config = self.api.ai_agent_config_get(self.identity, {}, {})
        self.assertEqual(config['api_key'], 'sk-secret')
        self.assertEqual(config['max_turns'], 50)

    def test_ai_task_requires_configuration(self):
        with self.assertRaisesRegex(DomainError, 'not configured'):
            self.api.ai_agent_task_run(self.identity, {'content': '打开设置'}, {}, {})

    def test_ai_task_runs_real_tool_loop_with_fake_llm(self):
        self.api.ai_agent_config_set(self.identity, {'model': 'm', 'base_url': 'https://api.example.com/v1', 'api_key': 'k'}, {}, {})
        turns = {'n': 0}
        def chat(config, messages, tools):
            turns['n'] += 1
            if turns['n'] == 1:
                return {'choices': [{'message': {'tool_calls': [
                    {'id': 'c1', 'function': {'name': 'top_activity', 'arguments': '{}'}}]}}]}
            return {'choices': [{'message': {'content': '已完成'}}]}
        self.api._chat = chat
        self.api.v2 = lambda identity, op, body, query, fields=None: {'package_name': 'com.android.settings'}
        result = self.api.ai_agent_task_run(self.identity, {'content': '打开设置'}, {}, {})
        self.assertEqual(result['status'], 'running')
        self.assertTrue(self.wait_until(lambda: self.api.ai_agent_task_status(self.identity, {'task_id': result['task_id']}, {})['status'] == 'completed'))
        detail = self.api.ai_agent_task_detail(self.identity, {'task_id': result['task_id']}, {})
        kinds = [event['type'] for event in detail['events']]
        self.assertIn('TOOL_CALL', kinds)
        self.assertIn('TOOL_RESULT', kinds)
        self.assertIn('RUN_FINISHED', kinds)
        self.assertEqual(detail['result'], '已完成')
        self.assertNotIn('sk-secret', json.dumps(detail))
        self.api.ai_agent_task_delete(self.identity, {'task_id': result['task_id']}, {})
        with self.assertRaisesRegex(DomainError, 'not found'):
            self.api.ai_agent_task_status(self.identity, {'task_id': result['task_id']}, {})

    def test_ai_task_final_status_survives_concurrent_status_polling(self):
        # Regression: a status read between "released from running" and "saved as
        # completed" used to mark the task failed ('Service restarted').
        self.api.ai_agent_config_set(self.identity, {'model': 'm', 'base_url': 'https://api.example.com/v1', 'api_key': 'k'}, {}, {})
        self.api._chat = lambda config, messages, tools: {'choices': [{'message': {'content': 'ok'}}]}
        for _ in range(30):
            task_id = self.api.ai_agent_task_run(self.identity, {'content': 'x'}, {}, {})['task_id']
            stop = threading.Event()
            seen = []
            def poll():
                while not stop.is_set():
                    seen.append(self.api.ai_agent_task_status(self.identity, {'task_id': task_id}, {})['status'])
            pollers = [threading.Thread(target=poll) for _ in range(4)]
            for poller in pollers:
                poller.start()
            done = self.wait_until(lambda: self.api.ai_agent_task_status(self.identity, {'task_id': task_id}, {})['status'] != 'running')
            stop.set()
            for poller in pollers:
                poller.join()
            self.assertTrue(done)
            self.assertNotIn('failed', seen)
            self.assertEqual(self.api.ai_agent_task_status(self.identity, {'task_id': task_id}, {})['status'], 'completed')
            self.assertTrue(self.wait_until(lambda: not self.api._ai_runtime(self.identity)['running']))

    def test_ai_task_run_admits_only_one_concurrent_task(self):
        self.api.ai_agent_config_set(self.identity, {'model': 'm', 'base_url': 'https://api.example.com/v1', 'api_key': 'k'}, {}, {})
        release = threading.Event()
        def chat(config, messages, tools):
            release.wait(5)
            return {'choices': [{'message': {'content': 'ok'}}]}
        self.api._chat = chat
        outcomes = []
        def start():
            try:
                outcomes.append(self.api.ai_agent_task_run(self.identity, {'content': 'x'}, {}, {})['status'])
            except DomainError as error:
                outcomes.append(str(error))
        starters = [threading.Thread(target=start) for _ in range(8)]
        for starter in starters:
            starter.start()
        for starter in starters:
            starter.join()
        release.set()
        self.assertEqual(outcomes.count('running'), 1)
        self.assertTrue(self.wait_until(lambda: not self.api._ai_runtime(self.identity)['running']))

    def test_ai_responses_api_type_runs_tool_loop(self):
        self.api.ai_agent_config_set(self.identity, {'model': 'm', 'base_url': 'https://api.example.com/v1',
                                                     'api_key': 'k', 'api_type': 'responses'}, {}, {})
        turns = {'n': 0}
        def fake_responses(config, instructions, input_items, tools, prev_id=None):
            turns['n'] += 1
            if turns['n'] == 1:
                return {'id': 'resp_1', 'output': [{'type': 'function_call', 'call_id': 'fc_1',
                                                    'name': 'top_activity', 'arguments': '{}'}]}
            self.assertEqual(prev_id, 'resp_1')
            return {'id': 'resp_2', 'output_text': '已通过 Responses API 完成'}
        self.api._responses = fake_responses
        self.api.v2 = lambda identity, op, body, query, fields=None: {'package_name': 'com.android.settings'}
        res = self.api.ai_agent_task_run(self.identity, {'content': '查看前台应用'}, {}, {})
        self.assertTrue(self.wait_until(lambda: self.api.ai_agent_task_status(self.identity, {'task_id': res['task_id']}, {})['status'] == 'completed'))
        detail = self.api.ai_agent_task_detail(self.identity, {'task_id': res['task_id']}, {})
        self.assertEqual(detail['result'], '已通过 Responses API 完成')

    def test_skills_install_get_uninstall_and_builtin_protection(self):
        self.api.ai_skill_install(self.identity, {'name': 'my_skill', 'content': '# 我的技能\n自定义描述\n'}, {}, {})
        listing = self.api.ai_skill_list(self.identity, {}, {})
        self.assertTrue(any(row['name'] == 'my_skill' and row['source'] == 'external' for row in listing['skills']))
        detail = self.api.ai_skill_get(self.identity, {'name': 'my_skill'}, {})
        self.assertEqual(detail['display_name'], '我的技能')
        with self.assertRaisesRegex(DomainError, 'Builtin'):
            self.api.ai_skill_uninstall(self.identity, {'name': 'open_app'}, {})
        self.api.ai_skill_uninstall(self.identity, {'name': 'my_skill'}, {})
        with self.assertRaisesRegex(DomainError, 'not found'):
            self.api.ai_skill_get(self.identity, {'name': 'my_skill'}, {})

    # ---- system ---------------------------------------------------------------------
    def test_base_list_action_reports_titles_and_filters(self):
        data = self.api.base_list_action(self.identity, {'paths': ['input/click', 'sms/receive'], 'detail': True}, {})
        self.assertEqual(data['input/click']['title'], '点击/长按')
        self.assertIn('content', data['sms/receive'])
        self.assertNotIn('media/inject', data)

    def test_file_export_url_points_at_assets_route(self):
        self.record_text({'stat -c %s': '1024'})
        data = self.api.v2(self.identity, 'file/export_url', {'paths': ['/sdcard/test.txt']}, {})
        self.assertEqual(data, [{'url': '/assets/sdcard/test.txt?db_id=' + self.identity, 'name': 'test.txt', 'size': 1024}])

    def test_display_rotate_requires_readback(self):
        self.record_text()
        self.record_framework({'display.info': {'width': 1920, 'height': 1080, 'rotation': 1, 'orientation': 2}})
        data = self.api.v2(self.identity, 'display/rotate', {'rotation': 1}, {})
        self.assertEqual(data['rotation'], 1)
        self.assertIn('settings put system user_rotation 1', self.commands)
        self.record_framework({'display.info': {'width': 1080, 'height': 1920, 'rotation': 0, 'orientation': 1}})
        with self.assertRaisesRegex(DomainError, 'readback'):
            self.api.v2(self.identity, 'display/rotate', {'rotation': 2}, {})

    def test_http_request_parses_real_guest_curl_receipt(self):
        self.api.ensure_network_tools = lambda identity: {}
        raw = 'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nX-Test: yes\r\n\r\nhello body'
        self.api.shell = lambda identity, command, checked=True, timeout=120: {'exit_code': 0, 'stdout': raw, 'stderr': ''}
        data = self.api.v2(self.identity, 'http/request', {'url': 'https://example.com', 'method': 'GET'}, {})
        self.assertEqual(data['status_code'], 200)
        self.assertEqual(data['headers']['x-test'], 'yes')
        self.assertEqual(data['body'], 'hello body')

    def test_notification_list_parses_dumpsys_records(self):
        dump = ('NotificationRecord{0x1 pkg=com.example.app id=7 key=0|com.example.app|7|null|1000 '
                'flags=0x2 when=1736412345000 priority=1 extras={android.title=String (标题) android.text=String (内容)}}\n')
        self.record_text({'dumpsys notification': dump})
        data = self.api.v2(self.identity, 'notification/list', {}, {})
        self.assertEqual(data['count'], 1)
        row = data['notifications'][0]
        self.assertEqual(row['package_name'], 'com.example.app')
        self.assertEqual(row['title'], '标题')
        self.assertTrue(row['is_ongoing'])
        self.assertFalse(row['is_clearable'])

    def test_proxy_delegation_uses_owned_proxy_runtime(self):
        class FakeProxy:
            def __init__(self):
                self.lock = threading.Lock()
                self.locks = {}
                self.calls = []
            @contextlib.contextmanager
            def device_lock(self, identity):
                yield
            def set(self, identity, body):
                self.calls.append(('set', body))
                return {'enabled': True}
            def stop(self, identity):
                self.calls.append(('stop',))
                return {'enabled': False}
            def get(self, identity):
                self.calls.append(('get',))
                return {'enabled': False}
        proxy = FakeProxy()
        self.api.proxy_api = proxy
        self.api.v2(self.identity, 'proxy/set_enabled', {'enabled': False}, {})
        self.api.v2(self.identity, 'proxy/set_enabled', {'enabled': True, 'server': 'socks5://x'}, {})
        self.api.v2(self.identity, 'proxy/get', {}, {})
        self.assertEqual([call[0] for call in proxy.calls], ['stop', 'set', 'get'])
        self.api.proxy_api = None
        with self.assertRaisesRegex(DomainError, 'not wired'):
            self.api.v2(self.identity, 'proxy/get', {}, {})

    def test_random_model_only_submits_a_matching_guest_template(self):
        catalog = pathlib.Path(self.temp.name)
        (catalog / 'template.json').write_text(json.dumps([
            {'asopVersion': v, 'name': f'phone{v}.zip'} for v in ('15', '16')]))
        for v in ('15', '16'):
            (catalog / f'phone{v}.zip').touch()
        self.api.target = lambda _: {'aosp_version': '15'}
        props = {'ro.product.brand': 'Xiaomi', 'ro.product.manufacturer': 'Xiaomi', 'ro.product.model': 'MI 11',
                 'ro.product.name': 'cetus', 'ro.product.device': 'cetus', 'ro.hardware': 'qcom'}
        calls = []
        def call(path, body=None):
            calls.append((path, body))
            if path == '/container_api/v1/replace_devinfo':
                return {'code': 200, 'data': {'task_id': 't1'}}
            return {'code': 200, 'data': {'status': 'completed'}}
        self.api.call = call
        with patch('runtime_paths.adi_catalog', return_value=catalog), patch(
                'adi_api.properties_from_zip', return_value=('15', props, 10)) as read_template:
            data = self.api.v2(self.identity, 'device/random_model', {}, {})
            read_template.assert_called_once_with(catalog / 'phone15.zip', '')
            read_template.return_value = ('16', props, 10)
            with self.assertRaisesRegex(AndroidError, 'mismatch'):
                self.api.v2(self.identity, 'device/random_model', {}, {})
            self.api.target = lambda _: {}
            with self.assertRaisesRegex(AndroidError, '版本'):
                self.api.v2(self.identity, 'device/random_model', {}, {})
        self.assertEqual(len(calls), 2)
        self.assertEqual(data['model'], 'MI 11')
        self.assertEqual(calls[0][1]['properties'], props)
        self.assertTrue(calls[0][1]['wipe_data'])

    # ---- accessibility ------------------------------------------------------------------
    def test_node_selector_matches_and_clicks_center(self):
        xml = ('<hierarchy rotation="0"><node index="0" class="android.widget.FrameLayout" package="com.example" '
               'bounds="[0,0][1080,1920]"><node index="0" text="设置" resource-id="com.example:id/title" '
               'class="android.widget.TextView" package="com.example" clickable="true" enabled="true" '
               'bounds="[100,200][500,300]"/></node></hierarchy>')
        self.api._dump_xml = lambda identity: xml
        clicked = []
        self.api.v2 = lambda identity, op, body, query, fields=None: clicked.append((op, body)) or {'x': body.get('x'), 'y': body.get('y')}
        data = self.api.accessibility_node(self.identity, {'selector': {'text': '设置', 'clickable': True}, 'action': 'click'}, {})
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['action_node']['resource_id'], 'com.example:id/title')
        self.assertEqual(clicked, [('input/click', {'x': 300, 'y': 250})])
        self.assertTrue(data['clicked'])

    def test_node_xpath_subset_and_no_match_is_empty_not_fake(self):
        xml = ('<hierarchy><node index="0" text="A" class="android.widget.TextView" bounds="[0,0][10,10]"/>'
               '<node index="1" text="B" class="android.widget.TextView" bounds="[0,20][10,30]"/></hierarchy>')
        self.api._dump_xml = lambda identity: xml
        data = self.api.accessibility_node(self.identity, {'selector': {'xpath': "//android.widget.TextView[@text='B']"}}, {})
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['nodes'][0]['text'], 'B')
        empty = self.api.accessibility_node(self.identity, {'selector': {'text': '不存在'}, 'action': 'click'}, {})
        self.assertEqual(empty['count'], 0)
        self.assertIsNone(empty['action_node'])

    def test_dump_compact_renders_text_and_bounds(self):
        xml = ('<hierarchy><node index="0" text="你好" class="android.widget.TextView" clickable="true" '
               'bounds="[1,2][3,4]"/></hierarchy>')
        self.api._dump_xml = lambda identity: xml
        compact = self.api.accessibility_dump_compact(self.identity, {}, {})
        self.assertIn("text='你好'", compact)
        self.assertIn('bounds=[1, 2, 3, 4]', compact)
        self.assertIn('clickable', compact)

    # ---- HTTP method contract -------------------------------------------------------------
    def test_new_read_only_ops_reject_post_and_mutations_reject_get(self):
        response = self.api.handle('POST', '/android_api/v2/' + self.identity + '/clipboard/get', {}, '127.0.0.1')
        self.assertEqual(response['code'], 405)
        response = self.api.handle('GET', '/android_api/v2/' + self.identity + '/contact/add', {}, '127.0.0.1')
        self.assertEqual(response['code'], 405)
        # Undocumented-method operations accept both verbs.
        self.api.v2 = lambda *_: {'ok': True}
        for method in ('GET', 'POST'):
            response = self.api.handle(method, '/android_api/v2/' + self.identity + '/proxy/get', {}, '127.0.0.1')
            self.assertEqual(response['code'], 200)


if __name__ == '__main__':
    unittest.main()
