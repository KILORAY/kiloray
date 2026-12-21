"""Versioned KILORAY Docker label. Never accept commands or paths in defaults."""
import base64
import binascii
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LABEL = 'app.kiloray.defaults'
WALLPAPER = '/system/etc/kiloray/wallpaper'
PACKAGE = r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+'


def validate_defaults(data, android):
    if (not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1
            or type(data.get('android')) is not int or str(data['android']) != str(android)
            or set(data) - {'version', 'android', 'wallpaper', 'launcher', 'locale', 'country', 'timezone'}):
        raise ValueError('Unsupported image defaults or incorrect Android version')
    if 'wallpaper' in data and type(data['wallpaper']) is not bool:
        raise ValueError('Invalid wallpaper option')
    for field, pattern in (
            ('launcher', PACKAGE + r'(?:/\.?[a-zA-Z_][a-zA-Z0-9_$.]*)?'),
            ('locale', r'[a-zA-Z]{2,3}(?:[-_][a-zA-Z0-9]{2,8})*'),
            ('country', r'[a-zA-Z]{2}'),
            ('timezone', r'[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*')):
        if field not in data:
            continue
        if not isinstance(data[field], str) or len(data[field]) > 255 or not re.fullmatch(pattern, data[field]):
            raise ValueError('Invalid image setting: ' + field)
    if 'timezone' in data:
        try:
            ZoneInfo(data['timezone'])
        except ZoneInfoNotFoundError as error:
            raise ValueError('Unknown image timezone') from error
    return data


def read_image_defaults(info, android):
    from engine import Fault
    labels = (info.get('Config') or {}).get('Labels') or {}
    if LABEL not in labels:
        return None
    encoded = labels[LABEL]
    try:
        if not isinstance(encoded, str) or len(encoded) > 4096:
            raise ValueError('Invalid label')
        return validate_defaults(json.loads(base64.b64decode(encoded, validate=True)), android)
    except (binascii.Error, ValueError, RecursionError) as error:
        raise Fault('Invalid KILORAY defaults or mismatched Android version', 400) from error


def apply_desktop(android, identity, config, record):
    from android_errors import AndroidError
    if config.get('launcher'):
        record['stage'] = 'launcher'
        package, _, expected = config['launcher'].partition('/')
        if not re.fullmatch(PACKAGE, package):
            raise AndroidError('Invalid launcher package', 400)
        android.text(identity, 'cmd package set-home-activity --user 0 ' + android.quote(package))
        resolved = android.text(identity, 'cmd package resolve-activity --brief --user 0 '
                                          '-a android.intent.action.MAIN -c android.intent.category.HOME')
        components = [line.strip().partition('/')[2] for line in resolved.splitlines()
                      if line.strip().startswith(package + '/')]
        if not any(components):
            raise AndroidError('Launcher package readback mismatch', 502)
        if expected:
            # Android may shorten com.example.Home to .Home in a resolved component.
            def full_name(name):
                return package + name if name.startswith('.') else name
            if full_name(expected) not in {full_name(name) for name in components}:
                raise AndroidError('Launcher component readback mismatch', 502)
    if config.get('wallpaper'):
        record['stage'] = 'wallpaper'
        content = android.execute(identity, ['exec-out', 'cat', WALLPAPER], timeout=60, binary=True)
        if not content or len(content) > 8 * 1024**2 or not content.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')):
            raise AndroidError('Unsupported image wallpaper', 400)
        receipt = android.framework(identity, 'wallpaper.set', {'image_base64': base64.b64encode(content).decode()})
        if not all(type(receipt.get(k)) is int and receipt[k] > 0 for k in ('wallpaper_id', 'width', 'height')):
            raise AndroidError('Wallpaper service did not confirm the change', 502)
