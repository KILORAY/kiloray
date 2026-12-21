"""Accessibility/UI operations built on real uiautomator hierarchy dumps.

accessibility/node supports structured selectors (text/resource-id/class/
content-desc/package/flags/index plus a documented xpath subset) and real
actions performed through the input service. Hiding accessibility services
from Settings is a ROM feature the base image lacks; those stay honest 501s.
"""
import re
import time
import uuid
import xml.etree.ElementTree as ElementTree
from android_errors import AndroidError

ATTR_MAP = {'text': 'text', 'content_desc': 'content-desc', 'content-desc': 'content-desc',
            'resource_id': 'resource-id', 'resource-id': 'resource-id', 'class_name': 'class',
            'class': 'class', 'package': 'package', 'clickable': 'clickable', 'enabled': 'enabled',
            'scrollable': 'scrollable', 'checkable': 'checkable', 'checked': 'checked',
            'focused': 'focused', 'focusable': 'focusable', 'long_clickable': 'long-clickable',
            'selected': 'selected', 'index': 'index'}


class UiOps:
    OPS = {'accessibility/dump', 'accessibility/dump_compact', 'accessibility/find_node', 'accessibility/node'}

    def _dump_xml(self, identity):
        path = '/data/local/tmp/kiloray-ui-dump-' + uuid.uuid4().hex + '.xml'
        q = self.quote
        try:
            result = self.shell(identity, 'uiautomator dump ' + q(path), checked=False, timeout=40)
            if result['exit_code'] or 'dumped to' not in result['stdout']:
                time.sleep(.5)
                result = self.shell(identity, 'uiautomator dump ' + q(path), checked=False, timeout=40)
                if result['exit_code'] or 'dumped to' not in result['stdout']:
                    raise AndroidError('UI hierarchy dump failed', 502)
            xml = self.execute(identity, ['exec-out', 'cat', path], timeout=40, binary=True).decode('utf8', errors='replace')
        finally:
            self.shell(identity, 'rm -f ' + q(path), checked=False)
        if '<hierarchy' not in xml:
            raise AndroidError('UI hierarchy dump was empty', 502)
        return xml

    def _node_record(self, element):
        bounds = re.findall(r'\[(\d+),(\d+)\]', element.get('bounds', ''))
        box = [int(v) for pair in bounds for v in pair] if len(bounds) == 2 else [0, 0, 0, 0]
        def flag(name):
            return element.get(name) == 'true'
        return {'text': element.get('text', ''), 'content_desc': element.get('content-desc', ''),
                'resource_id': element.get('resource-id', ''), 'class_name': element.get('class', ''),
                'package': element.get('package', ''), 'bounds': box,
                'clickable': flag('clickable'), 'enabled': flag('enabled'), 'scrollable': flag('scrollable'),
                'checkable': flag('checkable'), 'checked': flag('checked'), 'focused': flag('focused'),
                'focusable': flag('focusable'), 'long_clickable': flag('long-clickable'),
                'selected': flag('selected'), 'index': int(element.get('index', '0'))}

    def _all_nodes(self, root):
        return [self._node_record(element) for element in root.iter('node')]

    def _match_selector(self, nodes, selector):
        if not isinstance(selector, dict) or not selector:
            raise AndroidError('selector object is required', 400)
        matched = nodes
        for key, value in selector.items():
            if key == 'index':
                if type(value) is not int or value < 0:
                    raise AndroidError('Invalid selector index', 400)
                matched = matched[value:value + 1]
                continue
            if key == 'xpath':
                matched = self._match_xpath(nodes, value)
                continue
            attribute = ATTR_MAP.get(key)
            if attribute is None:
                raise AndroidError('Unknown selector field: ' + str(key), 400)
            if attribute in ('clickable', 'enabled', 'scrollable', 'checkable', 'checked', 'focused', 'focusable', 'long-clickable', 'selected'):
                if type(value) is not bool:
                    raise AndroidError('Selector flag must be boolean', 400)
                matched = [node for node in matched if node[attribute.replace('-', '_')] == value]
            else:
                if not isinstance(value, str):
                    raise AndroidError('Selector value must be a string', 400)
                field = attribute.replace('-', '_')
                matched = [node for node in matched if node.get(field, '') == value]
        return matched

    def _match_xpath(self, nodes, xpath):
        # Documented subset: //class[@attr='value'] chains, [@attr] presence and
        # [n] positional predicates. Full XPath engines are not bundled.
        if not isinstance(xpath, str) or not xpath.startswith('/') or len(xpath) > 2048:
            raise AndroidError('xpath must start with /', 400)
        steps = [step for step in xpath.split('/') if step]
        if not steps or len(steps) > 8:
            raise AndroidError('Invalid xpath', 400)
        current = nodes
        for step in steps:
            match = re.fullmatch(r"([A-Za-z0-9_.$]+)((?:\[[^\]]*\])*)", step)
            if not match:
                raise AndroidError('Unsupported xpath step: ' + step, 400)
            tag, predicates = match.groups()
            if tag != 'node':
                current = [node for node in current if node['class_name'] == tag or node['class_name'].endswith('.' + tag)]
            for predicate in re.findall(r'\[([^\]]*)\]', predicates):
                condition = re.fullmatch(r"@([A-Za-z0-9_-]+)(?:=['\"]([^'\"]*)['\"])?", predicate)
                if condition:
                    attribute = ATTR_MAP.get(condition.group(1))
                    if attribute is None:
                        raise AndroidError('Unsupported xpath attribute', 400)
                    field = attribute.replace('-', '_')
                    expected = condition.group(2)
                    if expected is None:
                        current = [node for node in current if node.get(field)]
                    else:
                        current = [node for node in current if str(node.get(field, '')) == expected]
                elif predicate.isdigit():
                    position = int(predicate) - 1
                    current = current[position:position + 1]
                else:
                    raise AndroidError('Unsupported xpath predicate', 400)
        return current

    def _find(self, identity, selector, wait_timeout=0, wait_interval=500):
        if type(wait_timeout) is not int or not 0 <= wait_timeout <= 60000:
            raise AndroidError('Invalid wait_timeout', 400)
        if type(wait_interval) is not int or not 50 <= wait_interval <= 5000:
            raise AndroidError('Invalid wait_interval', 400)
        deadline = time.monotonic() + wait_timeout / 1000.0
        while True:
            root = ElementTree.fromstring(self._dump_xml(identity))
            matched = self._match_selector(self._all_nodes(root), selector)
            if matched or time.monotonic() >= deadline:
                return matched
            time.sleep(wait_interval / 1000.0)

    def accessibility_dump(self, identity, body, query, fields=None):
        return self._dump_xml(identity)

    def accessibility_dump_compact(self, identity, body, query, fields=None):
        root = ElementTree.fromstring(self._dump_xml(identity))
        lines = []
        def walk(element, depth):
            for child in element:
                if child.tag != 'node':
                    continue
                record = self._node_record(child)
                short = record['class_name'].rsplit('.', 1)[-1]
                parts = ['  ' * depth + short]
                if record['text']:
                    parts.append('text=%r' % record['text'])
                if record['content_desc']:
                    parts.append('desc=%r' % record['content_desc'])
                if record['resource_id']:
                    parts.append('id=' + record['resource_id'])
                parts.append('bounds=' + str(record['bounds']))
                flags = [name for name in ('clickable', 'scrollable', 'checkable', 'checked', 'focused', 'selected') if record[name]]
                if flags:
                    parts.append(','.join(flags))
                if not record['enabled']:
                    parts.append('disabled')
                lines.append(' '.join(parts))
                walk(child, depth + 1)
        walk(root, 0)
        return '\n'.join(lines)

    def accessibility_find_node(self, identity, body, query, fields=None):
        nodes = self._find(identity, body.get('selector'), body.get('wait_timeout', 0), body.get('wait_interval', 500))
        return {'count': len(nodes), 'nodes': nodes}

    def accessibility_node(self, identity, body, query, fields=None):
        selector = body.get('selector')
        nodes = self._find(identity, selector, body.get('wait_timeout', 0), body.get('wait_interval', 500))
        action = body.get('action')
        if action is None:
            return {'count': len(nodes), 'nodes': nodes}
        allowed = {'click', 'long_click', 'set_text', 'clear_text', 'scroll_forward', 'scroll_backward',
                   'scroll_up', 'scroll_down', 'focus', 'copy', 'paste', 'cut'}
        if action not in allowed:
            raise AndroidError('Unknown node action', 400)
        if not nodes:
            return {'count': 0, 'nodes': [], 'action': action, 'action_index': None, 'action_node': None}
        node = nodes[0]
        left, top, right, bottom = node['bounds']
        if right <= left or bottom <= top:
            raise AndroidError('Matched node has no visible bounds', 409)
        cx, cy = (left + right) // 2, (top + bottom) // 2
        params = body.get('action_params') or {}
        result = {'count': len(nodes), 'nodes': nodes, 'action': action, 'action_index': 0, 'action_node': node}
        if action in ('click', 'focus'):
            self.v2(identity, 'input/click', {'x': cx, 'y': cy}, {})
            result['clicked'] = True
        elif action == 'long_click':
            self.v2(identity, 'input/swipe', {'start_x': cx, 'start_y': cy, 'end_x': cx, 'end_y': cy, 'duration': 800}, {})
            result['clicked'] = True
        elif action == 'set_text':
            text = params.get('text')
            if not isinstance(text, str):
                raise AndroidError('action_params.text is required', 400)
            self.v2(identity, 'input/click', {'x': cx, 'y': cy}, {})
            self.v2(identity, 'input/text', {'text': text, 'clear': True}, {})
            result['text_set'] = True
        elif action in ('clear_text', 'cut'):
            if action == 'cut':
                self.framework(identity, 'clipboard.set', {'text': node['text']})
            self.v2(identity, 'input/click', {'x': cx, 'y': cy}, {})
            self.v2(identity, 'input/keyevent', {'key_codes': [113, 29]}, {})
            self.v2(identity, 'input/keyevent', {'key_code': 67}, {})
            result['cleared'] = True
        elif action == 'copy':
            self.framework(identity, 'clipboard.set', {'text': node['text']})
            result['copied'] = True
        elif action == 'paste':
            self.v2(identity, 'input/click', {'x': cx, 'y': cy}, {})
            self.v2(identity, 'input/keyevent', {'key_code': 279}, {})
            result['pasted'] = True
        elif action in ('scroll_forward', 'scroll_backward', 'scroll_up', 'scroll_down'):
            forward = action in ('scroll_forward', 'scroll_up')
            y1 = top + int((bottom - top) * (.8 if forward else .2))
            y2 = top + int((bottom - top) * (.2 if forward else .8))
            self.v2(identity, 'input/swipe', {'start_x': cx, 'start_y': y1, 'end_x': cx, 'end_y': y2, 'duration': 400}, {})
            result['scrolled'] = True
        return result

    def accessibility_set_hidden(self, identity, body, query, fields=None):
        raise AndroidError('Hiding accessibility services requires ROM app-policy support, which the base image lacks', 501)

    def accessibility_get_hidden(self, identity, body, query, fields=None):
        raise AndroidError('Hiding accessibility services requires ROM app-policy support, which the base image lacks', 501)
