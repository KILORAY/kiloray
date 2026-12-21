"""Controller-side streaming HTTP contract used by the KILORAY desktop client."""
import json
import shutil
from urllib.parse import parse_qs, urlsplit
from backup_transport import MAX_UPLOAD
from engine import Fault
from multipart_form import MultipartForm


def handle_backup(handler, service):
    path = urlsplit(handler.path).path
    expected = 'GET' if path == '/backup/export' else 'POST'
    if handler.command != expected:
        raise Fault('Incorrect HTTP method', 405)
    if handler.headers.get('Transfer-Encoding'):
        raise Fault('Chunked backup uploads are not accepted', 400)
    length = int(handler.headers.get('Content-Length', '0'))
    if not 0 <= length <= MAX_UPLOAD:
        raise Fault('Backup request exceeds limit', 413)
    handler.connection.settimeout(900)
    if path == '/backup/export':
        ids = parse_qs(urlsplit(handler.path).query).get('db_id', [])
        if len(ids) != 1:
            raise Fault('A single db_id is required', 400)
        file, temporary, name = service.export(ids[0])
        try:
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/octet-stream')
            handler.send_header('Content-Length', str(file.stat().st_size))
            handler.send_header('Content-Disposition', 'attachment; filename="' + name + '"')
            handler.send_header('Cache-Control', 'no-store')
            handler.send_header('Connection', 'close')
            handler.end_headers()
            try:
                with file.open('rb') as stream:
                    shutil.copyfileobj(stream, handler.wfile, 256 * 1024)
            except OSError:
                # Headers already sent: terminate rather than append an error to the tar.
                pass
        finally:
            handler.close_connection = True
            temporary.cleanup()
        return
    if path == '/backup/cancel':
        if length > 1024**2:
            raise Fault('Cancel request exceeds limit', 413)
        body = json.loads(handler.rfile.read(length))
        if not isinstance(body, dict) or set(body) != {'db_id'}:
            raise Fault('db_id is required', 400)
        handler.answer(200, service.cancel(body['db_id']))
        return
    if not handler.headers.get('Content-Type', '').startswith('multipart/form-data') or length == 0:
        raise Fault('Multipart backup file is required', 400)
    if shutil.disk_usage(service.directory).free < length * 4 + 256 * 1024**2:
        raise Fault('Insufficient local space for backup upload and validation', 507)
    fields = MultipartForm(handler.rfile, handler.headers['Content-Type'], length, max_fields=1)
    try:
        if len(fields.list) != 1 or fields.list[0].name != 'file' or not fields.list[0].filename:
            raise Fault('Exactly one backup file is required', 400)
        result = service.import_backup(fields.list[0].file)
        handler.answer(200, result)
    finally:
        fields.close()
