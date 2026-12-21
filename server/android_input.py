"""Input operations over the owned guest's real `input` service and framework bridge.

Unicode text uses the clipboard paste path (ClipboardManager + KEYCODE_PASTE),
not a fabricated IME. Held touches (up_delay=-1) are tracked per instance so the
next gesture releases the finger first, matching the official drag semantics.
"""
import time
from android_errors import AndroidError


class InputOps:
    OPS = {'input/click', 'input/multi_click', 'input/swipe', 'input/scroll_bezier',
           'input/motion_event', 'input/keyevent', 'input/text'}

    def _integer(self, body, key, default=None, low=0, high=100000):
        value = body.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise AndroidError('Invalid input coordinate/key', 400)
        return value

    def _held(self):
        if not hasattr(self, '_touch_held'):
            self._touch_held = {}
        return self._touch_held

    def _release_held(self, identity):
        held = self._held().pop(identity, None)
        if held:
            self.text(identity, 'input motionevent UP %d %d' % held)

    def _motion(self, identity, events):
        # events: list of (action_name, x, y, delay_ms_before)
        for action, x, y, delay in events:
            if delay > 0:
                time.sleep(delay / 1000.0)
            self.text(identity, 'input motionevent %s %d %d' % (action, x, y))

    def input_click(self, identity, body, query, fields=None):
        x, y = self._integer(body, 'x'), self._integer(body, 'y')
        self._release_held(identity)
        self.text(identity, 'input tap %d %d' % (x, y))
        return {'x': x, 'y': y}

    def input_multi_click(self, identity, body, query, fields=None):
        x, y = self._integer(body, 'x'), self._integer(body, 'y')
        times = self._integer(body, 'times', 2, low=1, high=20)
        interval = self._integer(body, 'interval', 100, low=0, high=10000)
        self._release_held(identity)
        for index in range(times):
            if index and interval:
                time.sleep(interval / 1000.0)
            self.text(identity, 'input tap %d %d' % (x, y))
        return {'x': x, 'y': y, 'times': times, 'interval': interval}

    def _swipe_events(self, points, duration, up_delay):
        # Sample the path into timed MOVE events between DOWN and (optional) UP.
        events = [('DOWN', points[0][0], points[0][1], 0)]
        steps = max(2, min(40, duration // 16))
        for index in range(1, len(points)):
            x0, y0 = points[index - 1]
            x1, y1 = points[index]
            segment = duration / (len(points) - 1)
            for step in range(1, steps + 1):
                x = round(x0 + (x1 - x0) * step / steps)
                y = round(y0 + (y1 - y0) * step / steps)
                events.append(('MOVE', x, y, round(segment / steps)))
        if up_delay is None:
            events.append(('UP', points[-1][0], points[-1][1], 0))
        elif up_delay >= 0:
            events.append(('UP', points[-1][0], points[-1][1], up_delay))
        return events

    def input_swipe(self, identity, body, query, fields=None):
        start_x = self._integer(body, 'start_x', body.get('x1'))
        start_y = self._integer(body, 'start_y', body.get('y1'))
        end_x = self._integer(body, 'end_x', body.get('x2'))
        end_y = self._integer(body, 'end_y', body.get('y2'))
        duration = self._integer(body, 'duration', 300, low=0, high=30000)
        up_delay = body.get('up_delay')
        if up_delay is not None and (type(up_delay) is not int or up_delay < -1 or up_delay > 60000):
            raise AndroidError('Invalid up_delay', 400)
        self._release_held(identity)
        if up_delay is None and duration <= 30000:
            self.text(identity, 'input swipe %d %d %d %d %d' % (start_x, start_y, end_x, end_y, duration))
        else:
            self._motion(identity, self._swipe_events([(start_x, start_y), (end_x, end_y)], max(duration, 16), up_delay))
        if up_delay == -1:
            self._held()[identity] = (end_x, end_y)
        return {'start_x': start_x, 'start_y': start_y, 'end_x': end_x, 'end_y': end_y,
                'duration': duration, 'up_delay': up_delay}

    def input_scroll_bezier(self, identity, body, query, fields=None):
        start_x = self._integer(body, 'start_x')
        start_y = self._integer(body, 'start_y')
        end_x = self._integer(body, 'end_x')
        end_y = self._integer(body, 'end_y')
        duration = self._integer(body, 'duration', 500, low=16, high=30000)
        up_delay = body.get('up_delay')
        if up_delay is not None and (type(up_delay) is not int or up_delay < -1 or up_delay > 60000):
            raise AndroidError('Invalid up_delay', 400)
        clear_fling = body.get('clear_fling')
        if clear_fling not in (None, 'repeat_last'):
            raise AndroidError('Unknown clear_fling strategy', 400)
        # Cubic bezier with a gentle perpendicular bow, sampled into MOVE events.
        dx, dy = end_x - start_x, end_y - start_y
        length = max(1.0, (dx * dx + dy * dy) ** .5)
        bow = min(120.0, length * .12)
        nx, ny = -dy / length, dx / length
        c1 = (start_x + dx / 3 + nx * bow, start_y + dy / 3 + ny * bow)
        c2 = (start_x + 2 * dx / 3 + nx * bow, start_y + 2 * dy / 3 + ny * bow)
        points = []
        samples = 24
        for index in range(samples + 1):
            t = index / samples
            u = 1 - t
            x = u ** 3 * start_x + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t ** 3 * end_x
            y = u ** 3 * start_y + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t ** 3 * end_y
            points.append((round(x), round(y)))
        self._release_held(identity)
        events = [('DOWN', points[0][0], points[0][1], 0)]
        for index in range(1, len(points)):
            events.append(('MOVE', points[index][0], points[index][1], round(duration / samples)))
        if clear_fling == 'repeat_last':
            # Repeating the final position absorbs the fling velocity.
            for _ in range(3):
                events.append(('MOVE', points[-1][0], points[-1][1], 40))
        if up_delay is None:
            events.append(('UP', points[-1][0], points[-1][1], 0))
        elif up_delay >= 0:
            events.append(('UP', points[-1][0], points[-1][1], up_delay))
        self._motion(identity, events)
        if up_delay == -1:
            self._held()[identity] = points[-1]
        return {'start_x': start_x, 'start_y': start_y, 'end_x': end_x, 'end_y': end_y, 'duration': duration}

    def input_motion_event(self, identity, body, query, fields=None):
        events = body.get('events')
        if not isinstance(events, list) or not 1 <= len(events) <= 512:
            raise AndroidError('events array is required', 400)
        names = {0: 'DOWN', 1: 'UP', 2: 'MOVE', 3: 'CANCEL'}
        parsed = []
        for event in events:
            if not isinstance(event, dict):
                raise AndroidError('Invalid motion event', 400)
            action = event.get('action')
            if action not in names:
                raise AndroidError('Invalid motion action', 400)
            x = self._integer(event, 'x')
            y = self._integer(event, 'y')
            delay = self._integer(event, 'delay', 0, low=0, high=60000)
            parsed.append((names[action], x, y, delay))
        if parsed[0][0] == 'DOWN':
            self._release_held(identity)
        self._motion(identity, parsed)
        if parsed[-1][0] in ('UP', 'CANCEL'):
            self._held().pop(identity, None)
        elif parsed[-1][0] == 'DOWN' or any(name == 'DOWN' for name, _, _, _ in parsed):
            self._held()[identity] = (parsed[-1][1], parsed[-1][2])
        return {'sent_count': len(parsed)}

    def input_keyevent(self, identity, body, query, fields=None):
        codes = body.get('key_codes')
        single = body.get('key_code', body.get('keycode'))
        if codes is not None:
            if not isinstance(codes, list) or not 1 <= len(codes) <= 8 or any(type(c) is not int or not 0 <= c <= 400 for c in codes):
                raise AndroidError('Invalid key_codes', 400)
            self._release_held(identity)
            self.text(identity, 'input keycombination ' + ' '.join(str(c) for c in codes))
            return list(codes)
        if type(single) is not int or not 0 <= single <= 400:
            raise AndroidError('key_code or key_codes is required', 400)
        self._release_held(identity)
        self.text(identity, 'input keyevent %d' % single)
        return [single]

    def input_text(self, identity, body, query, fields=None):
        text = body.get('text')
        if not isinstance(text, str) or len(text) > 4096:
            raise AndroidError('Invalid input text', 400)
        clear, submit = bool(body.get('clear')), bool(body.get('submit'))
        self._release_held(identity)
        # Real Unicode path: set the clipboard through the framework bridge,
        # paste with KEYCODE_PASTE, then restore the previous clipboard.
        previous = self.framework(identity, 'clipboard.get')
        self.framework(identity, 'clipboard.set', {'text': text})
        try:
            if clear:
                self.text(identity, 'input keycombination 113 29')  # CTRL+A
                self.text(identity, 'input keyevent 67')            # DEL
            if text:
                self.text(identity, 'input keyevent 279')           # PASTE
            if submit:
                self.text(identity, 'input keyevent 66')            # ENTER
        finally:
            original = previous.get('text', '')
            if original:
                self.framework(identity, 'clipboard.set', {'text': original})
            else:
                self.framework(identity, 'clipboard.clear')
        return {'text': text, 'length': len(text)}
