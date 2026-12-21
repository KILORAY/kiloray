#!/usr/bin/env python3
"""Read-only checks for the desktop client's image and random-template selectors."""
import json
import pathlib
import re
import urllib.request
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'server'))
from creation import atomic_json
from runtime_identity import capture_runtime

ROOT = pathlib.Path(__file__).resolve().parents[1]


def verify_contract(images, templates, local_templates):
    if images.get('code') != 200 or not isinstance(images.get('data'), list) or not images['data']:
        raise RuntimeError('Image API must return a non-empty data array')
    data = templates.get('data')
    if (templates.get('code') != 200 or not isinstance(data, dict)
            or not isinstance(data.get('list'), list)):
        raise RuntimeError('Template API must return data.list; the old empty data array is incompatible')
    checks = []
    for image in images['data']:
        repository = image.get('repository', '')
        # These are the exact patterns used by ImageSelect and RandomDeviceTemplate.
        picker = re.search(r'android(\d+)', repository, re.I)
        workflow = re.search(r'(?:^|[\/_-])android[_-]?(\d+)(?:[\/_:.-]|$)', repository, re.I)
        if not picker or not workflow or picker[1] != workflow[1]:
            raise RuntimeError('Image name is unrecognizable to the desktop client: ' + repository)
        version = picker[1]
        if version != str(image.get('android', image.get('android_version'))):
            raise RuntimeError('Image name and declared Android version differ')
        # The renderer uses strict string equality with the local resource catalog.
        if local_templates is None:
            checks.append(dict(repository=repository, android_version=version, matching_template_count=None, catalog="optional"))
            continue
        local = [r for r in local_templates if r.get('asopVersion') == version]
        remote = [r for r in data['list'] if str(r.get('aosp_version')) == version and
                  isinstance(r.get('adiName'), str) and r['adiName']]
        if not local or not remote:
            raise RuntimeError('No compatible local/host template exists for Android ' + version)
        local_names = {r['name'] for r in local}
        common = local_names & {r['adiName'] for r in remote}
        if not common:
            raise RuntimeError('Local and host templates do not match for Android ' + version)
        checks.append(dict(repository=repository, android_version=version,
            local_template_count=len(local), host_template_count=len(remote), matching_template_count=len(common)))
    return checks


def request(path):
    with urllib.request.urlopen('http://127.0.0.1:18182' + path, timeout=10) as response:
        return json.load(response)


def main():
    report = dict(success=False, read_only=True, cloud_created=False, complete_replica=False)
    output = ROOT / 'state/creation-config-verification.json'
    try:
        version = request('/replica/version')
        if version.get('code') != 200:
            raise RuntimeError('Actual runtime identity is unavailable')
        for field, component in [('runtime', 'gateway'), ('upstream_runtime', 'control')]:
            loaded = version.get('data', {}).get(field) or {}
            if loaded.get('source_sha256') != capture_runtime(component)['source_sha256']:
                raise RuntimeError('Actual ' + component + ' still uses earlier source; reload the owned services')
        catalog = ROOT / 'resources/adi/template.json'
        local = json.loads(catalog.read_text()) if catalog.exists() else None
        report['images'] = verify_contract(request('/v1/get_img_list'), request('/v1/get_adi_list'), local)
        report['success'] = True
        for image in report['images']:
            print('PASS: ' + image['repository'] + ' / Android ' + image['android_version'] +
                  ' / matching templates=' + str(image['matching_template_count']), flush=True)
        print('创建选项核验通过。请关闭旧创建窗口后重新打开，让客户端重新读取镜像与机型。', flush=True)
    except Exception as error:
        report['error_type'] = type(error).__name__
        raise
    finally:
        atomic_json(output, report)


if __name__ == '__main__':
    main()
