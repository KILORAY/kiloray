"""Bounded streaming pass-through for the desktop client's backup endpoints."""
import http.client
from urllib.parse import urlsplit

MAX_UPLOAD = 16 * 1024**3
BACKUP_PATHS = {'/backup/export', '/backup/import', '/backup/cancel'}


def forward_backup(handler, upstream, length):
    endpoint = urlsplit(upstream)
    if endpoint.scheme != 'http' or endpoint.hostname not in ('127.0.0.1', 'localhost'):
        raise ValueError('Backups require the local independent controller')
    connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=900)
    sent = False
    try:
        headers = {'Host': endpoint.netloc, 'Connection': 'close'}
        for key in ('Content-Type', 'Content-Length', 'Idempotency-Key'):
            if handler.headers.get(key):
                headers[key] = handler.headers[key]
        connection.putrequest(handler.command, handler.path, skip_host=True)
        for key, value in headers.items():
            connection.putheader(key, value)
        connection.endheaders()
        remaining = length
        while remaining:
            chunk = handler.rfile.read(min(256 * 1024, remaining))
            if not chunk:
                raise ConnectionError('Backup upload was interrupted')
            connection.send(chunk)
            remaining -= len(chunk)
        response = connection.getresponse()
        expected = int(response.getheader('Content-Length', '-1'))
        if expected < 0 or expected > MAX_UPLOAD:
            raise ValueError('Invalid backup response length')
        handler.send_response(response.status)
        for key in ('Content-Type', 'Content-Length', 'Content-Disposition'):
            value = response.getheader(key)
            if value:
                handler.send_header(key, value)
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('Connection', 'close')
        handler.end_headers()
        sent = True
        while expected:
            chunk = response.read(min(256 * 1024, expected))
            if not chunk:
                raise ConnectionError('Backup response was interrupted')
            handler.wfile.write(chunk)
            expected -= len(chunk)
    except Exception:
        if sent:
            # Never append JSON to a partially streamed archive or let the client
            # mistake truncation for a successful HTTP response.
            handler.close_connection = True
            return
        raise
    finally:
        connection.close()
        handler.close_connection = True
