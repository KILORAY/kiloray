"""Bounded, flat multipart/form-data for gateway files and streamed backups.

Only accepts the form subset sent by the supported clients. The full request
and binary attachments never need to reside in RAM, including on Python 3.13+
where the stdlib cgi module is no longer present.
"""
import io
import re
import tempfile
from email.message import Message
from email.parser import BytesHeaderParser
from email.policy import default
from types import SimpleNamespace


class _Reader:
    def __init__(self, source, length):
        self.source, self.remaining, self.buffer = source, length, b''

    def fill(self, minimum):
        while len(self.buffer) < minimum:
            if self.remaining <= 0:
                raise ValueError('Truncated multipart body')
            chunk = self.source.read(min(self.remaining, 128 * 1024))
            if not chunk:
                raise ValueError('Interrupted multipart body')
            self.remaining -= len(chunk)
            self.buffer += chunk

    def take(self, n):
        self.fill(n)
        data, self.buffer = self.buffer[:n], self.buffer[n:]
        return data

    def copy_until(self, marker, output, limit=None, boundary=False):
        while True:
            self.fill(len(marker))
            offset = self.buffer.find(marker)
            size = offset if offset >= 0 else len(self.buffer) - len(marker) + 1
            if offset >= 0 and boundary:
                # A prefix match alone is possible in opaque APK/tar bytes.
                end = offset + len(marker)
                self.fill(end + 2)
                suffix = self.buffer[end:end + 2]
                left = len(self.buffer) + self.remaining - end - 2
                if suffix != b'\r\n' and not (suffix == b'--' and left in (0, 2)):
                    offset = -1
                    size = end
            if limit is not None and output.tell() + size > limit:
                raise ValueError('Multipart value exceeds limit')
            output.write(self.buffer[:size])
            if offset >= 0:
                self.buffer = self.buffer[size + len(marker):]
                return
            self.buffer = self.buffer[size:]


class MultipartForm(dict):
    def __init__(self, source, content_type, length, max_fields=66):
        super().__init__()
        self.list = []
        header = Message()
        header['Content-Type'] = content_type
        token = header.get_boundary()
        if header.get_content_type() != 'multipart/form-data' or not token or not re.fullmatch(
                r"[a-zA-Z0-9'()+_,./:=? -]{1,70}", token):
            raise ValueError('Invalid multipart boundary')
        marker = b'--' + token.encode('ascii')
        reader = _Reader(source, length)
        if reader.take(len(marker)) != marker:
            raise ValueError('Missing initial boundary')
        try:
            text_remaining = 1024**2
            while True:
                separator = reader.take(2)
                if separator == b'--':
                    rest = len(reader.buffer) + reader.remaining
                    if rest and (rest != 2 or reader.take(2) != b'\r\n'):
                        raise ValueError('Invalid multipart trailer')
                    return
                if separator != b'\r\n' or len(self.list) >= max_fields:
                    raise ValueError('Invalid multipart sequence')
                raw = io.BytesIO()
                reader.copy_until(b'\r\n\r\n', raw, 16384)
                part = BytesHeaderParser(policy=default).parsebytes(raw.getvalue() + b'\r\n\r\n')
                name = part.get_param('name', header='Content-Disposition')
                filename = part.get_filename()
                if (part.defects or part.get_content_disposition() != 'form-data'
                        or not name or len(part.get_all('Content-Disposition')) != 1
                        or name in ('file', 'adiZip') and not filename
                        or part.get('Content-Transfer-Encoding') or part.get_content_maintype() == 'multipart'):
                    raise ValueError('Invalid form field')
                field = SimpleNamespace(name=name, filename=filename, file=None, done=0)
                self.list.append(field)
                if filename is not None:
                    field.file = tempfile.TemporaryFile()
                    reader.copy_until(b'\r\n' + marker, field.file, boundary=True)
                    field.file.seek(0)
                else:
                    data = io.BytesIO()
                    reader.copy_until(b'\r\n' + marker, data, text_remaining, boundary=True)
                    text_remaining -= data.tell()
                    field.value = data.getvalue().decode('utf-8')
                if name not in self:
                    self[name] = field
                else:
                    if not isinstance(self[name], list):
                        self[name] = [self[name]]
                    self[name].append(field)
        except BaseException:
            self.close()
            raise

    def getfirst(self, name, fallback=None):
        if name not in self:
            return fallback
        field = self[name][0] if isinstance(self[name], list) else self[name]
        if field.file is not None:
            raise ValueError('Expected form text')
        return field.value

    def close(self):
        for field in self.list:
            if field.file is not None:
                field.file.close()
