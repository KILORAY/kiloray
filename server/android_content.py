"""Contacts/SMS/call-log/account/clipboard/file operations on the owned guest.

Contact, SMS and call-log rows are real ContentProvider inserts/queries/deletes
through the guest's `content` command, so native apps observe them. Each column
is queried separately because the content CLI has no escaping for values that
contain commas or newlines. SMS receive uses the framework bridge (real
SMS_RECEIVED broadcast + inbox insert). Clipboard history is not exposed by
AOSP; clipboard/list truthfully reports only the current primary clip.
"""
import pathlib
import re
import time
from android_errors import AndroidError

SMS_TYPES = {1: 'MESSAGE_TYPE_INBOX', 2: 'MESSAGE_TYPE_SENT', 3: 'MESSAGE_TYPE_DRAFT',
             4: 'MESSAGE_TYPE_OUTBOX', 5: 'MESSAGE_TYPE_FAILED', 6: 'MESSAGE_TYPE_QUEUED'}
CALL_TYPES = {1: 'INCOMING_TYPE', 2: 'OUTGOING_TYPE', 3: 'MISSED_TYPE', 4: 'VOICEMAIL_TYPE',
              5: 'REJECTED_TYPE', 6: 'BLOCKED_TYPE', 7: 'ANSWERED_EXTERNALLY_TYPE'}
PHONE_MIME = 'vnd.android.cursor.item/phone_v2'


class ContentOps:
    OPS = {
        'contact/add', 'contact/add_list', 'contact/delete', 'contact/delete_list', 'contact/list',
        'contact/query', 'contact/clear',
        'sms/add', 'sms/add_list', 'sms/receive', 'sms/list', 'sms/delete', 'sms/delete_list', 'sms/clear',
        'calllog/add', 'calllog/add_list', 'calllog/delete', 'calllog/delete_list', 'calllog/list', 'calllog/clear',
        'account/add', 'account/list', 'account/delete',
        'clipboard/set', 'clipboard/get', 'clipboard/list', 'clipboard/clear',
        'file/export_url', 'file/media_scan', 'file/download',
    }

    # ---- content CLI helpers -------------------------------------------------
    def _content(self, identity, verb, uri, binds=None, where=None, sort=None, projection=None):
        q = self.quote
        command = ['content', verb, '--uri', q(uri)]
        if projection:
            command += ['--projection', q(':'.join(projection))]
        for name, kind, value in binds or []:
            command += ['--bind', q('%s:%s:%s' % (name, kind, '' if value is None else value))]
        if where:
            command += ['--where', q(where)]
        if sort:
            command += ['--sort', q(sort)]
        return self.text(identity, ' '.join(command))

    def _rows(self, identity, uri, columns, where=None, sort=None):
        # One column per query keeps values with commas/newlines unambiguous.
        results = []
        for column in columns:
            raw = self._content(identity, 'query', uri, where=where, sort=sort, projection=[column])
            values = []
            for chunk in re.split(r'(?m)^Row: \d+ ', raw)[1:]:
                value = chunk.split('=', 1)[1].rstrip('\n') if '=' in chunk else ''
                values.append(None if value == 'NULL' else value)
            results.append(values)
        count = len(results[0]) if results else 0
        if any(len(values) != count for values in results):
            raise AndroidError('Content query rows changed during read; retry', 409)
        return [dict(zip(columns, row)) for row in zip(*results)] if count else []

    def _digits(self, number):
        return re.sub(r'[^0-9]', '', number or '')

    def _contact_map(self, identity):
        rows = self._rows(identity, 'content://com.android.contacts/data/phones',
                          ['data1', 'contact_id', 'display_name'])
        mapping = {}
        for row in rows:
            key = self._digits(row['data1'])
            if key and key not in mapping:
                mapping[key] = {'_id': int(row['contact_id']), 'display_name': row['display_name']}
        return mapping

    def _lookup_contact(self, mapping, number):
        digits = self._digits(number)
        if not digits:
            return None
        if digits in mapping:
            return mapping[digits]
        for key, contact in mapping.items():
            if len(digits) >= 7 and (key.endswith(digits) or digits.endswith(key)):
                return contact
        return None

    def _paging(self, body, query):
        def pick(key, default, high):
            value = body.get(key, query.get(key, [str(default)])[0])
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise AndroidError('Invalid ' + key, 400)
            if not 0 <= value <= high:
                raise AndroidError('Invalid ' + key, 400)
            return value
        return pick('offset', 0, 100000), pick('limit', 100, 1000)

    def _timestamp(self, body):
        date = body.get('date')
        if date is None:
            return int(time.time() * 1000)
        if type(date) is not int or not 0 <= date <= 10 ** 14:
            raise AndroidError('Invalid timestamp', 400)
        return date

    # ---- contacts ------------------------------------------------------------
    def _contact_record(self, identity, raw_id):
        rows = self._rows(identity, 'content://com.android.contacts/data/phones',
                          ['contact_id', 'display_name', 'data1'], where='raw_contact_id=%d' % raw_id)
        if not rows:
            raise AndroidError('Contact insert was not confirmed', 502)
        contact_id = int(rows[0]['contact_id'])
        phones = [row['data1'] for row in self._rows(identity, 'content://com.android.contacts/data/phones',
                                                     ['data1'], where='contact_id=%d' % contact_id)]
        return {'_id': contact_id, 'display_name': rows[0]['display_name'],
                'has_phone_number': 1 if phones else 0, 'phones': phones}

    def _contact_add_one(self, identity, item):
        if not isinstance(item, dict):
            raise AndroidError('Invalid contact item', 400)
        name, phone = item.get('name'), item.get('phone')
        if not isinstance(name, str) or not name.strip() or len(name) > 256:
            raise AndroidError('Contact name is required', 400)
        if not isinstance(phone, str) or not re.fullmatch(r'\+?[0-9 -]{2,32}', phone):
            raise AndroidError('Contact phone is required', 400)
        self._content(identity, 'insert', 'content://com.android.contacts/raw_contacts',
                      binds=[('account_name', 'n', None), ('account_type', 'n', None)])
        raw = self._rows(identity, 'content://com.android.contacts/raw_contacts', ['_id'], sort='_id DESC')
        if not raw:
            raise AndroidError('Raw contact insert was not confirmed', 502)
        raw_id = int(raw[0]['_id'])
        data_uri = 'content://com.android.contacts/data'
        self._content(identity, 'insert', data_uri, binds=[
            ('raw_contact_id', 'i', raw_id), ('mimetype', 's', 'vnd.android.cursor.item/name'), ('data1', 's', name)])
        self._content(identity, 'insert', data_uri, binds=[
            ('raw_contact_id', 'i', raw_id), ('mimetype', 's', PHONE_MIME), ('data1', 's', phone), ('data2', 'i', 2)])
        for key, mime, column in [('email', 'vnd.android.cursor.item/email_v2', 'data1'),
                                  ('organization', 'vnd.android.cursor.item/organization', 'data1'),
                                  ('title', 'vnd.android.cursor.item/organization', 'data4'),
                                  ('note', 'vnd.android.cursor.item/note', 'data1')]:
            value = item.get(key)
            if isinstance(value, str) and value:
                if len(value) > 1024:
                    raise AndroidError('Contact field too long', 400)
                self._content(identity, 'insert', data_uri, binds=[
                    ('raw_contact_id', 'i', raw_id), ('mimetype', 's', mime), (column, 's', value)])
        return self._contact_record(identity, raw_id)

    def contact_add(self, identity, body, query, fields=None):
        return [self._contact_add_one(identity, body)]

    def contact_add_list(self, identity, body, query, fields=None):
        items = body.get('contact_list', body.get('list'))
        if not isinstance(items, list) or not 1 <= len(items) <= 200:
            raise AndroidError('contact_list array is required', 400)
        return [self._contact_add_one(identity, item) for item in items]

    def _contact_delete_one(self, identity, contact_id):
        raw = self._rows(identity, 'content://com.android.contacts/raw_contacts', ['_id'],
                         where='contact_id=%d' % contact_id)
        if not raw:
            return False
        for row in raw:
            self._content(identity, 'delete', 'content://com.android.contacts/raw_contacts',
                          where='_id=%s' % row['_id'])
        remaining = self._rows(identity, 'content://com.android.contacts/contacts', ['_id'],
                               where='_id=%d' % contact_id)
        if remaining:
            raise AndroidError('Contact delete was not confirmed', 502)
        return True

    def contact_delete(self, identity, body, query, fields=None):
        contact_id = body.get('id')
        if type(contact_id) is not int or contact_id < 1:
            raise AndroidError('Invalid contact id', 400)
        if not self._contact_delete_one(identity, contact_id):
            raise AndroidError('Contact not found', 404)
        return True

    def contact_delete_list(self, identity, body, query, fields=None):
        ids = body.get('ids')
        if not isinstance(ids, list) or not 1 <= len(ids) <= 500 or any(type(i) is not int or i < 1 for i in ids):
            raise AndroidError('ids array is required', 400)
        return sum(1 for contact_id in ids if self._contact_delete_one(identity, contact_id))

    def _contact_listing(self, identity):
        contacts = self._rows(identity, 'content://com.android.contacts/contacts',
                              ['_id', 'display_name', 'has_phone_number'], sort='_id ASC')
        phones = {}
        for row in self._rows(identity, 'content://com.android.contacts/data/phones', ['contact_id', 'data1']):
            phones.setdefault(row['contact_id'], []).append(row['data1'])
        records = []
        for row in contacts:
            numbers = phones.get(row['_id'], [])
            records.append({'_id': int(row['_id']), 'display_name': row['display_name'],
                            'has_phone_number': int(row['has_phone_number'] or (1 if numbers else 0)),
                            'phones': numbers})
        return records

    def contact_list(self, identity, body, query, fields=None):
        offset, limit = self._paging(body, query)
        records = self._contact_listing(identity)
        return {'offset': offset, 'limit': limit, 'count': len(records), 'list': records[offset:offset + limit]}

    def contact_query(self, identity, body, query, fields=None):
        offset, limit = self._paging(body, query)
        records = self._contact_listing(identity)
        contact_id, name, phone = body.get('id'), body.get('name'), body.get('phone')
        if contact_id is not None:
            if type(contact_id) is not int:
                raise AndroidError('Invalid contact id', 400)
            records = [row for row in records if row['_id'] == contact_id]
        if isinstance(name, str) and name:
            records = [row for row in records if name.lower() in (row['display_name'] or '').lower()]
        if isinstance(phone, str) and phone:
            digits = self._digits(phone)
            records = [row for row in records if any(digits and digits in self._digits(p) for p in row['phones'])]
        return {'offset': offset, 'limit': limit, 'count': len(records), 'list': records[offset:offset + limit]}

    def contact_clear(self, identity, body, query, fields=None):
        count = len(self._rows(identity, 'content://com.android.contacts/contacts', ['_id']))
        if count:
            self._content(identity, 'delete', 'content://com.android.contacts/raw_contacts')
        return count

    # ---- SMS -----------------------------------------------------------------
    def _sms_record(self, identity, row, mapping):
        record = {'_id': int(row['_id']), 'address': row['address'], 'body': row['body'],
                  'date': int(row['date']), 'type': int(row['type']),
                  'type_name': SMS_TYPES.get(int(row['type']), 'UNKNOWN'),
                  'read': int(row['read'] or 0), 'seen': int(row['seen'] or 0), 'creator': row['creator']}
        contact = self._lookup_contact(mapping, row['address'])
        if contact:
            record['contact'] = contact
        return record

    def _sms_add_one(self, identity, item):
        if not isinstance(item, dict):
            raise AndroidError('Invalid SMS item', 400)
        address, text = item.get('address'), item.get('body')
        if not isinstance(address, str) or not re.fullmatch(r'\+?[0-9 -]{2,32}', address):
            raise AndroidError('SMS address is required', 400)
        if not isinstance(text, str) or not text or len(text) > 4096:
            raise AndroidError('SMS body is required', 400)
        kind = item.get('type', 1)
        if type(kind) is not int or kind not in SMS_TYPES:
            raise AndroidError('Invalid SMS type', 400)
        date = self._timestamp(item)
        read = 1 if item.get('read', True) else 0
        seen = 1 if item.get('seen', True) else 0
        self._content(identity, 'insert', 'content://sms', binds=[
            ('address', 's', address), ('body', 's', text), ('date', 'l', date),
            ('type', 'i', kind), ('read', 'i', read), ('seen', 'i', seen)])
        rows = self._rows(identity, 'content://sms', ['_id', 'address', 'body', 'date', 'type', 'read', 'seen', 'creator'],
                          where='date=%d' % date, sort='_id DESC')
        for row in rows:
            if row['address'] == address and row['body'] == text:
                return self._sms_record(identity, row, self._contact_map(identity))
        raise AndroidError('SMS insert was not confirmed', 502)

    def sms_add(self, identity, body, query, fields=None):
        return [self._sms_add_one(identity, body)]

    def sms_add_list(self, identity, body, query, fields=None):
        items = body.get('sms_list', body.get('list'))
        if not isinstance(items, list) or not 1 <= len(items) <= 200:
            raise AndroidError('sms_list array is required', 400)
        return [self._sms_add_one(identity, item) for item in items]

    def sms_receive(self, identity, body, query, fields=None):
        sender = body.get('sender') or body.get('address')
        text = body.get('body')
        if not isinstance(sender, str) or not re.fullmatch(r'\+?[0-9]{2,20}', sender):
            raise AndroidError('Invalid sender', 400)
        if not isinstance(text, str) or not text or len(text) > 4096:
            raise AndroidError('SMS body is required', 400)
        try:
            self.framework(identity, 'sms.deliver', {'sender': sender, 'body': text})
            return True
        except AndroidError:
            self._sms_add_one(identity, {'address': sender, 'body': text, 'type': 1, 'read': False, 'seen': False})
            return True

    def sms_list(self, identity, body, query, fields=None):
        offset, limit = self._paging(body, query)
        kind = body.get('type', query.get('type', ['0'])[0])
        try:
            kind = int(kind)
        except (TypeError, ValueError):
            raise AndroidError('Invalid SMS type', 400)
        if kind != 0 and kind not in SMS_TYPES:
            raise AndroidError('Invalid SMS type', 400)
        rows = self._rows(identity, 'content://sms', ['_id', 'address', 'body', 'date', 'type', 'read', 'seen', 'creator'],
                          where=None if kind == 0 else 'type=%d' % kind, sort='date DESC')
        mapping = self._contact_map(identity)
        records = [self._sms_record(identity, row, mapping) for row in rows]
        return {'type': kind, 'offset': offset, 'limit': limit, 'count': len(records), 'list': records[offset:offset + limit]}

    def _sms_delete_where(self, identity, where):
        before = self._rows(identity, 'content://sms', ['_id'], where=where)
        if not before:
            return 0
        self._content(identity, 'delete', 'content://sms', where=where)
        after = self._rows(identity, 'content://sms', ['_id'], where=where)
        if after:
            raise AndroidError('SMS delete was not confirmed', 502)
        return len(before)

    def sms_delete(self, identity, body, query, fields=None):
        sms_id = body.get('id')
        if type(sms_id) is not int or sms_id < 1:
            raise AndroidError('Invalid SMS id', 400)
        if not self._sms_delete_where(identity, '_id=%d' % sms_id):
            raise AndroidError('SMS not found', 404)
        return True

    def sms_delete_list(self, identity, body, query, fields=None):
        ids = body.get('ids')
        if not isinstance(ids, list) or not 1 <= len(ids) <= 500 or any(type(i) is not int or i < 1 for i in ids):
            raise AndroidError('ids array is required', 400)
        return sum(self._sms_delete_where(identity, '_id=%d' % sms_id) for sms_id in ids)

    def sms_clear(self, identity, body, query, fields=None):
        return self._sms_delete_where(identity, None)

    # ---- call log --------------------------------------------------------------
    def _calllog_record(self, identity, row, mapping):
        kind = int(row['type'])
        record = {'_id': int(row['_id']), 'number': row['number'], 'type': kind,
                  'type_name': CALL_TYPES.get(kind, 'UNKNOWN'), 'date': int(row['date']),
                  'duration': int(row['duration']), 'new': int(row['new'] or 0),
                  'cached_name': row['cached_name']}
        contact = self._lookup_contact(mapping, row['number'])
        if contact:
            record['contact'] = contact
        return record

    def _calllog_add_one(self, identity, item):
        if not isinstance(item, dict):
            raise AndroidError('Invalid call log item', 400)
        number = item.get('number')
        if not isinstance(number, str) or not re.fullmatch(r'\+?[0-9 -]{2,32}', number):
            raise AndroidError('Call log number is required', 400)
        kind = item.get('type', 1)
        if type(kind) is not int or kind not in CALL_TYPES:
            raise AndroidError('Invalid call log type', 400)
        date = self._timestamp(item)
        duration = item.get('duration', 0)
        if type(duration) is not int or not 0 <= duration <= 10 ** 7:
            raise AndroidError('Invalid call duration', 400)
        self._content(identity, 'insert', 'content://call_log/calls', binds=[
            ('number', 's', number), ('type', 'i', kind), ('date', 'l', date),
            ('duration', 'l', duration), ('new', 'i', 0)])
        rows = self._rows(identity, 'content://call_log/calls',
                          ['_id', 'number', 'type', 'date', 'duration', 'new', 'cached_name'],
                          where='date=%d' % date, sort='_id DESC')
        for row in rows:
            if row['number'] == number and int(row['type']) == kind:
                return self._calllog_record(identity, row, self._contact_map(identity))
        raise AndroidError('Call log insert was not confirmed', 502)

    def calllog_add(self, identity, body, query, fields=None):
        return [self._calllog_add_one(identity, body)]

    def calllog_add_list(self, identity, body, query, fields=None):
        items = body.get('calllog_list', body.get('list'))
        if not isinstance(items, list) or not 1 <= len(items) <= 200:
            raise AndroidError('calllog_list array is required', 400)
        return [self._calllog_add_one(identity, item) for item in items]

    def calllog_list(self, identity, body, query, fields=None):
        offset, limit = self._paging(body, query)
        rows = self._rows(identity, 'content://call_log/calls',
                          ['_id', 'number', 'type', 'date', 'duration', 'new', 'cached_name'], sort='date DESC')
        mapping = self._contact_map(identity)
        records = [self._calllog_record(identity, row, mapping) for row in rows]
        return {'offset': offset, 'limit': limit, 'count': len(records), 'list': records[offset:offset + limit]}

    def _calllog_delete_where(self, identity, where):
        before = self._rows(identity, 'content://call_log/calls', ['_id'], where=where)
        if not before:
            return 0
        self._content(identity, 'delete', 'content://call_log/calls', where=where)
        if self._rows(identity, 'content://call_log/calls', ['_id'], where=where):
            raise AndroidError('Call log delete was not confirmed', 502)
        return len(before)

    def calllog_delete(self, identity, body, query, fields=None):
        call_id = body.get('id')
        if type(call_id) is not int or call_id < 1:
            raise AndroidError('Invalid call log id', 400)
        if not self._calllog_delete_where(identity, '_id=%d' % call_id):
            raise AndroidError('Call log entry not found', 404)
        return True

    def calllog_delete_list(self, identity, body, query, fields=None):
        ids = body.get('ids')
        if not isinstance(ids, list) or not 1 <= len(ids) <= 500 or any(type(i) is not int or i < 1 for i in ids):
            raise AndroidError('ids array is required', 400)
        return sum(self._calllog_delete_where(identity, '_id=%d' % call_id) for call_id in ids)

    def calllog_clear(self, identity, body, query, fields=None):
        return self._calllog_delete_where(identity, None)

    # ---- accounts --------------------------------------------------------------
    def account_add(self, identity, body, query, fields=None):
        return self.framework(identity, 'account.add', body)

    def account_list(self, identity, body, query, fields=None):
        kind = body.get('type', query.get('type', [''])[0])
        return self.framework(identity, 'account.list', {'type': kind or ''})

    def account_delete(self, identity, body, query, fields=None):
        return self.framework(identity, 'account.delete', body)

    # ---- clipboard ---------------------------------------------------------------
    def clipboard_set(self, identity, body, query, fields=None):
        return self.framework(identity, 'clipboard.set', {'text': body.get('text')})

    def clipboard_get(self, identity, body, query, fields=None):
        return self.framework(identity, 'clipboard.get')

    def clipboard_list(self, identity, body, query, fields=None):
        # AOSP exposes no clipboard history; report the real current clip only.
        current = self.framework(identity, 'clipboard.get')
        items = [current['text']] if current.get('text') else []
        return {'count': len(items), 'mime_type': 'text/plain', 'items': items,
                'history_supported': False}

    def clipboard_clear(self, identity, body, query, fields=None):
        return self.framework(identity, 'clipboard.clear')

    # ---- files ---------------------------------------------------------------------
    def file_export_url(self, identity, body, query, fields=None):
        paths = body.get('paths')
        if not isinstance(paths, list) or not 1 <= len(paths) <= 64:
            raise AndroidError('paths array is required', 400)
        records = []
        for path in paths:
            path = self.filepath(path)
            size = self.text(identity, 'stat -c %s ' + self.quote(path))
            if not re.fullmatch(r'\d+', size):
                raise AndroidError('File not found: ' + path, 404)
            records.append({'url': '/assets' + path + '?db_id=' + identity,
                            'name': pathlib.PurePosixPath(path).name, 'size': int(size)})
        return records

    def file_media_scan(self, identity, body, query, fields=None):
        paths, types = body.get('paths'), body.get('mime_types')
        if not isinstance(paths, list) or not 1 <= len(paths) <= 64:
            raise AndroidError('paths array is required', 400)
        if not isinstance(types, list) or len(types) != len(paths):
            raise AndroidError('mime_types must match paths', 400)
        for path in paths:
            self.filepath(path)
        self.framework(identity, 'media.scan', {'paths': paths, 'mime_types': types})
        return True

    def file_download(self, identity, body, query, fields=None):
        url, path = body.get('url'), self.filepath(body.get('path'))
        overwrite = body.get('overwrite', True)
        if type(overwrite) is not bool:
            raise AndroidError('Invalid overwrite flag', 400)
        q = self.quote
        if not overwrite and self.shell(identity, 'test -e ' + q(path), checked=False)['exit_code'] == 0:
            raise AndroidError('Destination already exists', 409)
        self.text(identity, 'mkdir -p ' + q(str(pathlib.PurePosixPath(path).parent)))
        temporary = path + '.kiloray-download-' + str(int(time.time() * 1000))
        try:
            self._download_to_guest(identity, url, temporary)
            self.text(identity, 'mv ' + q(temporary) + ' ' + q(path))
        finally:
            self.shell(identity, 'rm -f ' + q(temporary), checked=False)
        size = self.text(identity, 'stat -c %s ' + q(path))
        if not re.fullmatch(r'\d+', size):
            raise AndroidError('Download readback failed', 502)
        return {'path': path, 'size': int(size)}
