"""Real Electron upload transport + loopback gateway, no Docker or Android."""
import json
import pathlib
import subprocess
import tempfile
import threading
import unittest
import urllib.request

from kiloray_gateway import Gateway, make_gateway


class BuildTransport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name).resolve()
        self.adapter = Gateway('http://127.0.0.1:18193', self.root / 'id')
        self.adapter.call = self.control
        self.server = make_gateway(self.adapter, ('127.0.0.1', 0))
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.profile = dict(name='demo-host-v1', reference='demo/host:v1', image_id='sha256:' + 'a' * 64,
                            android='16', imported=True)
        self.builds = []
        self.include = True

    def control(self, path, body=None, *args):
        if path == '/v1/heartbeat':
            data = dict(image_build_version=1)
        elif path == '/api/images/build':
            directory = pathlib.Path(body['kit_dir'])
            self.builds.append((directory, {p.name: p.read_bytes() for p in directory.iterdir()}))
            data = self.profile
        elif path == '/v1/get_img_list':
            data = dict(list=[self.profile] if self.include else [])
        else:
            raise AssertionError(path)
        return {'code': 200, 'data': data}

    def submit(self, require_gms=False):
        fixture = self.root / 'demo.txt'
        fixture.write_bytes(bytes(range(256)) * 512 + b'\r\n')
        code = """
const handlers = {}
const host = { ip: '127.0.0.1', port: Number(process.argv[1]) }
const stages = []
const sender = { mainFrame: {}, send: (key, value) => stages.push(value) }
const ev = { sender, senderFrame: sender.mainFrame }
const win = { webContents: sender, isDestroyed: () => false }
require('./desktop/electron/image-recipe.cjs').registerImageRecipe({
  ipcMain: { handle: (name, action) => { handlers[name] = action } },
  getMainWindow: () => win, getHosts: () => [host],
  dialog: { showOpenDialog: async () => ({ filePaths: [process.argv[2]] }) }
})
;(async () => {
  const [{id}] = await handlers['image:pick-recipe-files'](ev, 'overlay')
  const recipe = { base: 'studio:16', tag: 'demo/host:v1', android: 16, architecture: 'arm64',
    apps: [], overlays: [{ id, target: '/system/etc/demo.txt', executable: false }] }
  if (process.argv[3] === 'gms') recipe.require_gms = true
  const result = await handlers['image:build-recipe'](ev, {recipe,host})
  console.log(JSON.stringify({stages,result}))
})().catch(e => console.log(JSON.stringify({error:e.message})))
"""
        result = subprocess.check_output(['node', '-e', code, str(self.server.server_port), str(fixture),
                                          'gms' if require_gms else 'default'],
                                         cwd=pathlib.Path(__file__).resolve().parents[1], timeout=15)
        return json.loads(result)

    def test_real_upload_preserves_binary_and_checks_catalog(self):
        outcome = self.submit()
        self.assertEqual(outcome.get('stages'), ['preparing', 'uploading', 'building', 'verifying'], outcome)
        self.assertEqual(outcome['result']['image_id'], self.profile['image_id'])
        self.assertEqual(len(self.builds), 1)
        directory, content = self.builds[0]
        self.assertFalse(directory.exists())
        self.assertEqual(set(content), {'kiloray.json', 'asset-0'})
        self.assertEqual(content['asset-0'], (self.root / 'demo.txt').read_bytes())
        self.assertEqual(json.loads(content['kiloray.json'])['assets'][0]['name'], 'demo.txt')
        self.assertNotIn('require_gms', json.loads(content['kiloray.json']))

    def test_gms_request_requires_matching_component_receipt(self):
        self.assertIn('GMS', self.submit(True)['error'])
        self.assertIs(json.loads(self.builds[0][1]['kiloray.json'])['require_gms'], True)
        paths = {package: '/product/priv-app/' + package + '/base.apk' for package in
                 ('com.google.android.gms', 'com.google.android.gsf', 'com.android.vending')}
        self.profile['gms_system_apks'] = dict(image_id='sha256:' + 'b' * 64, packages=paths)
        self.assertIn('GMS', self.submit(True)['error'])
        self.profile['gms_system_apks']['image_id'] = self.profile['image_id']
        self.assertEqual(self.submit(True)['result']['image_id'], self.profile['image_id'])
        paths['com.android.vending'] = '/data/app/base.apk'
        self.assertIn('GMS', self.submit(True)['error'])

    def test_missing_catalog_record_is_not_success_or_retried(self):
        self.include = False
        self.assertIn('未能确认', self.submit()['error'])
        self.assertEqual(len(self.builds), 1)

    def test_no_browser_submission_or_arbitrary_file_names(self):
        self.assertEqual(self.adapter.build_image({'kiloray.json': None, 'Dockerfile': None})['code'], 400)
        url = 'http://127.0.0.1:%s/v1/build_image' % self.server.server_port
        req = urllib.request.Request(url, data=b'{}', headers={'Origin': 'null'})
        with urllib.request.urlopen(req, timeout=5) as response:
            self.assertEqual(json.load(response)['code'], 400)
        self.assertFalse(self.builds)
