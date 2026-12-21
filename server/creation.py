"""Persist the desktop client's batch intent before starting any new guest."""
import fcntl
import hashlib
import json
import os
import re
import tempfile
from android_api import AndroidError


def atomic_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix=path.stem + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Creation:
    def __init__(self, gateway):
        self.gateway = gateway
        self.directory = gateway.identity_file.parent / 'creation'
        self.directory.mkdir(mode=0o700, exist_ok=True)

    def create(self, translated, initialization, scd, count, start, intent):
        if not isinstance(intent, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,110}', intent):
            raise AndroidError('Invalid creation idempotency key', 400)
        signature = hashlib.sha256(json.dumps(dict(parameters=translated, initialization=initialization,
            scd=scd, count=count, start=start), sort_keys=True).encode()).hexdigest()
        path = self.directory / (hashlib.sha256(intent.encode()).hexdigest() + '.json')
        with path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            previous = path.exists()
            record = json.loads(path.read_text()) if previous else dict(fingerprint=signature, items={})
            if record['fingerprint'] != signature:
                raise AndroidError('Repeated creation changed request parameters', 409)
            atomic_json(path, record)
            rows = []
            for index in range(count):
                item = record['items'].get(str(index))
                if item is None:
                    params = dict(translated, bool_start=False)
                    if start:
                        # Admission precedes creation, even though the container must
                        # stay stopped until its initialization request is durable.
                        params['reserve_start'] = count - index
                    if count > 1:
                        params['name'] = str(params['name']) + '-' + str(index + 1)
                    result = self.gateway.call('/container_api/v1/create', params, intent + '-' + str(index))
                    if result.get('code') != 200:
                        return dict(result, data=dict(result.get('data') or {}, created_list=rows,
                            creation_intent=intent, failed_index=index))
                    received = result.get('data', {}).get('list', [])
                    if len(received) != 1 or not received[0].get('created'):
                        raise AndroidError('Creation receipt incomplete; reconcile the original request', 502)
                    row = received[0]
                    item = dict(db_id=row['db_id'], created=row['created'], complete=False, start_sent=False)
                    record['items'][str(index)] = item
                    atomic_json(path, record)
                row = self.gateway.legacy.detail(item['db_id'])
                if row.get('created') != item['created'] or row.get('state') in ('deleted', 'missing', 'creating'):
                    raise AndroidError('Original creation generation is unavailable; no new guest was submitted', 409)
                if not item['complete']:
                    if scd:
                        self.gateway.legacy.scd(row['db_id'], scd)
                    # A failed queue write leaves the guest stopped. ROM ready can
                    # never race ahead of the requested settings being durable.
                    self.gateway.initialization.queue(row, initialization)
                    if start and row['state'] != 'running':
                        if item['start_sent']:
                            raise AndroidError('Original start is unconfirmed; inspect that guest before retrying', 409)
                        item['start_sent'] = True
                        atomic_json(path, record)
                        result = self.gateway.call('/container_api/v1/run', {'db_ids': [row['db_id']]})
                        if result.get('code') != 200:
                            if result.get('code') == 429:
                                # An explicit refusal before launch is retryable. A
                                # timeout or lost receipt remains unconfirmed.
                                item['start_sent'] = False
                                atomic_json(path, record)
                            return dict(result, data=dict(result.get('data') or {}, created_list=rows,
                                creation_intent=intent, db_id=row['db_id'], failed_index=index))
                        row = self.gateway.legacy.detail(row['db_id'])
                        if row.get('created') != item['created'] or row.get('state') != 'running':
                            raise AndroidError('Original start was not confirmed', 502)
                    item['complete'] = True
                    atomic_json(path, record)
                row['initialization'] = self.gateway.initialization.status(row['db_id'], row)
                rows.append(row)
            return {'code': 200, 'data': {'count': len(rows), 'list': rows,
                'db_ids': [row['db_id'] for row in rows], 'creation_intent': intent, 'replayed': previous}, 'msg': 'success'}
