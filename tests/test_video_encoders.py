"""Offline host H.264 diagnostics. No system GPU, service, or ffmpeg required."""
import argparse
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'probe-video-encoders.py'
SPEC = importlib.util.spec_from_file_location('probe_video_encoders', SCRIPT)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)

LISTING = b'''Encoders:
 V..... = Video
 V....D h264_vaapi  H.264 (VAAPI)
 V..... h264_qsv    H.264 (QSV)
 V....D h264_nvenc  NVIDIA NVENC
 V....D libx264     software
 A..... h264_videotoolbox invalid audio entry
'''
ANNEX_B = b'\0\0\0\1\x67aa\0\0\1\x68bb\0\0\1\x65cc'
NODES = [
    {'path': '/dev/dri/renderD128', 'kind': 'drm', 'vendor': 'Intel', 'accessible': True},
    {'path': '/dev/dri/renderD129', 'kind': 'drm', 'vendor': 'AMD', 'accessible': True},
    {'path': '/dev/dri/renderD130', 'kind': 'drm', 'vendor': 'unknown', 'accessible': False},
    {'path': '/dev/nvidia3', 'kind': 'cuda', 'vendor': 'NVIDIA', 'accessible': True},
]


def rows(report, codec):
    return [row for row in report['results'] if row['encoder'] == codec]


class VideoEncoders(unittest.TestCase):
    def setUp(self):
        for obj in [patch.object(probe.platform, 'system', return_value='Linux'),
                    patch.object(probe, 'gpu_nodes', return_value=NODES),
                    patch.object(probe.shutil, 'which', side_effect=lambda n: '/mock/ffmpeg' if n == 'ffmpeg' else None)]:
            obj.start()
            self.addCleanup(obj.stop)
        self.ffmpeg = patch.object(probe.subprocess, 'run')
        self.cmd = self.ffmpeg.start()
        self.addCleanup(self.ffmpeg.stop)
        self.cmd.side_effect = lambda args, **kw: subprocess.CompletedProcess(args, 0, LISTING if '-encoders' in args else ANNEX_B, b'')

    def test_default_only_lists_build_support(self):
        report = probe.probe()
        self.cmd.assert_called_once()
        self.assertEqual(self.cmd.call_args.args[0][-1], '-encoders')
        self.assertFalse(report['test_requested'])
        self.assertTrue(rows(report, 'h264_vaapi')[0]['compiled'])
        self.assertEqual(rows(report, 'h264_qsv')[0]['status'], 'not_tested')
        self.assertEqual(rows(report, 'h264_vaapi')[-1]['status'], 'no_access')
        self.assertFalse(rows(report, 'h264_videotoolbox'))
        self.assertNotIn('ok', [r['status'] for r in report['results']])

    def test_synthetic_probe_selects_nodes_and_never_reports_android(self):
        with patch.object(probe, 'nvidia_uuids', return_value={'/dev/nvidia3': 'GPU-fixture'}):
            report = probe.probe(test=True, timeout=2)
        self.assertEqual(report['scope'], 'host_ffmpeg')
        self.assertIsNone(report['android_encoder_in_use'])
        self.assertNotIn('GPU-fixture', json.dumps(report))
        self.assertEqual([r['status'] for r in rows(report, 'h264_vaapi')], ['ok', 'ok', 'no_access'])
        cmds = [call.args[0] for call in self.cmd.call_args_list[1:]]
        self.assertEqual(len(cmds), 5)
        self.assertEqual(cmds[0][cmds[0].index('-vaapi_device') + 1], '/dev/dri/renderD128')
        self.assertEqual(cmds[1][cmds[1].index('-vaapi_device') + 1], '/dev/dri/renderD129')
        self.assertIn('qsv=hw:hw,child_device=/dev/dri/renderD128', cmds[2])
        self.assertIn('h264_nvenc', cmds[3])
        self.assertEqual(self.cmd.call_args_list[4].kwargs['env']['CUDA_VISIBLE_DEVICES'], 'GPU-fixture')
        self.assertTrue(rows(report, 'libx264')[0]['software'])
        for call in self.cmd.call_args_list[1:]:
            self.assertEqual(len(call.kwargs['input']), 320 * 240 * 3 // 2 * 3)
            self.assertEqual(call.kwargs['timeout'], 2)
            self.assertEqual(call.args[0][-1], 'pipe:1')
            self.assertIn('pipe:0', call.args[0])

    def test_empty_or_incomplete_bitstream_is_not_success(self):
        for data in (b'', b'garbage', ANNEX_B[:11]):
            self.cmd.side_effect = [subprocess.CompletedProcess([], 0, b' V....D libx264\n', b''),
                                    subprocess.CompletedProcess([], 0, data, b'')]
            report = probe.probe(test=True)
            self.assertEqual(rows(report, 'libx264')[0]['status'], 'invalid_stream')
            self.assertFalse(rows(report, 'h264_vaapi')[0]['compiled'])

    def test_no_device_and_unmapped_cuda_are_not_assumed_usable(self):
        with patch.object(probe, 'gpu_nodes', return_value=[NODES[-1]]), patch.object(probe, 'nvidia_uuids', return_value={}):
            report = probe.probe(test=True)
        self.assertEqual(rows(report, 'h264_vaapi')[0]['status'], 'no_device')
        self.assertEqual(rows(report, 'h264_nvenc')[0]['status'], 'unmapped')
        self.assertEqual(self.cmd.call_count, 2)

    def test_installation_failures_and_timeout_do_not_leak_details(self):
        for error, status in [(OSError('fixture-secret'), 'launch_failed'),
                              (subprocess.TimeoutExpired(['fixture-secret'], 2), 'timeout'),
                              (subprocess.CompletedProcess([], 1, b'', b'driver /fixture-secret'), 'driver'),
                              (subprocess.CompletedProcess([], 0, b'fixture-secret', b''), 'bad_listing')]:
            self.cmd.side_effect = [error]
            with patch.dict(os.environ, {'FFREPORT': 'file=fixture-secret', 'LIBVA_TRACE': 'fixture-secret'}):
                report = probe.probe(test=True)
            self.assertNotIn('fixture-secret', json.dumps(report))
            self.assertNotIn('FFREPORT', self.cmd.call_args.kwargs['env'])
            self.assertNotIn('LIBVA_TRACE', self.cmd.call_args.kwargs['env'])
            self.assertEqual(report['encoder_listing'], status)
            self.assertIsNone(rows(report, 'libx264')[0]['compiled'])

    def test_missing_ffmpeg_does_not_execute_any_command(self):
        with patch.object(probe.shutil, 'which', return_value=None):
            report = probe.probe(test=True)
        self.cmd.assert_not_called()
        self.assertEqual(report['encoder_listing'], 'no_ffmpeg')

    def test_timeout_budget_bounds_many_cards(self):
        with patch.object(probe.time, 'monotonic', side_effect=[0] + [31] * 12), \
                patch.object(probe, 'nvidia_uuids', return_value={}):
            report = probe.probe(test=True)
        self.cmd.assert_called_once()
        self.assertEqual(rows(report, 'h264_vaapi')[0]['status'], 'budget')


class Devices(unittest.TestCase):
    def test_cuda_mask_is_not_overridden_by_a_minor_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp) / '0000:00:00.0'
            dev.mkdir()
            uuid = 'GPU-00000000-0000-0000-0000-000000000000'
            (dev / 'information').write_text(f'Device Minor: 3\nGPU UUID: {uuid}\n')
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(probe.nvidia_uuids(Path(tmp)), {'/dev/nvidia3': uuid})
                os.environ['CUDA_VISIBLE_DEVICES'] = '0'
                self.assertEqual(probe.nvidia_uuids(Path(tmp)), {})

    def test_ignore_symlinks_files_and_malformed_node_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp)
            (dev / 'dri').mkdir()
            (dev / 'dri/renderD123').touch()
            (dev / 'nvidia3').symlink_to('/dev/null')
            (dev / 'nvidia-uvm').touch()
            self.assertEqual(probe.gpu_nodes(dev), [])


class AndroidDeclarations(unittest.TestCase):
    identity = 'KILO' + 'A' * 20
    xml = '''<MediaCodecs>
        <Decoders><MediaCodec name="c2.foo.avc.decoder" type="video/avc"/></Decoders>
        <Encoders>
            <MediaCodec name="c2.android.avc.encoder" type="video/avc" />
            <MediaCodec name="c2.foo.avc.encoder"><Type name="video/avc"/></MediaCodec>
            <MediaCodec name="OMX.missing.encoder" update="true" type="video/avc" />
            <MediaCodec name="OMX.other.encoder" type="video/hevc" />
            <MediaCodec name="OMX.disabled.encoder" enabled="false" type="video/avc" />
            <MediaCodec name="/secret" type="video/avc" />
        </Encoders>
    </MediaCodecs>'''

    def setUp(self):
        transport = patch.object(probe.http.client, 'HTTPConnection')
        self.http = transport.start()
        self.addCleanup(transport.stop)
        self.conn = self.http.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200

    def cli(self, *args):
        with patch('sys.argv', ['probe', '--json', *args]), patch('sys.stdout', new_callable=io.StringIO) as output, \
                patch.object(probe.shutil, 'which', return_value=None), patch.object(probe, 'gpu_nodes', return_value=[]):
            probe.main()
            return json.loads(output.getvalue())

    def reply(self, stdout='', **fields):
        data = {'exit_code': 0, 'stdout': stdout, 'stderr': '', 'truncated': False, **fields}
        self.response.read.return_value = json.dumps({'code': 200, 'data': data}).encode()

    def test_no_guest_access_by_default_or_with_invalid_id(self):
        self.assertNotIn('android', self.cli('--test'))
        for value in ('*', 'KILO', self.identity + '/..', self.identity.lower(), self.identity + '\n'):
            with self.assertRaises(argparse.ArgumentTypeError):
                probe.android_declarations(value, 1)
        self.http.assert_not_called()

    def test_live_stream_only_reports_known_active_encoders(self):
        data = dict(db_id=self.identity, state='running', stream_encoder='h264_vaapi',
                    main_active=True, stream_ready=True)
        for changes, expected in [({}, 'active'), ({'db_id': 'wrong'}, 'unavailable'),
                                  ({'main_active': False}, 'idle'), ({'stream_ready': False}, 'starting'),
                                  ({'stream_encoder': 'arbitrary'}, 'unknown')]:
            self.response.read.return_value = json.dumps({'code': 200, 'data': {**data, **changes}}).encode()
            result = self.cli('--live', self.identity)['live_stream']
            self.assertEqual(result['status'], expected)
            self.assertEqual(result.get('encoder'), 'h264_vaapi' if expected == 'active' else None)
        self.conn.request.assert_called_with('GET', '/container_api/v1/get_android_detail/' + self.identity)

    def test_transport_and_auto_policy_are_allowlisted(self):
        for transport, policy in [('local', 'local'), ('android', 'low_memory'), ('adb', None),
                                  ('android', 'no_mount'), ('android', 'pixel_budget'), ('android', 'cooldown'),
                                  ('/private/file', 'unexpected')]:
            data = dict(db_id=self.identity, state='running', stream_encoder='android' if transport == 'android' else 'h264_vaapi',
                        main_active=True, stream_ready=True, stream_transport=transport, stream_policy=policy)
            self.response.read.return_value = json.dumps({'code': 200, 'data': data}).encode()
            result = self.cli('--live', self.identity)['live_stream']
            self.assertEqual(result.get('transport'), None if transport.startswith('/') else transport)
            self.assertEqual(result.get('policy'), None if policy == 'unexpected' else policy)

    def test_fixed_single_request_even_when_ffmpeg_is_missing(self):
        self.reply('__KILO_XML__' + self.xml + '\n__KILO_XML__\n' + self.xml)
        report = self.cli('--android', self.identity, '--timeout', '2')
        self.assertEqual(report['encoder_listing'], 'no_ffmpeg')
        self.http.assert_called_once_with('127.0.0.1', 18182, timeout=2)
        self.conn.request.assert_called_once_with('POST', '/android_api/v2/' + self.identity + '/system/shell',
            json.dumps({'command': probe.ANDROID_QUERY}), {'Content-Type': 'application/json'})
        self.conn.close.assert_called_once()
        self.assertNotIn(self.identity, probe.ANDROID_QUERY)
        self.assertNotIn(self.identity, json.dumps(report))
        self.assertIsNone(report['android_encoder_in_use'])
        self.assertIsNone(report['android']['hardware_verified'])
        self.assertEqual(report['android']['status'], 'declared')
        self.assertEqual(report['android']['declared_avc_encoders'], [
            {'name': 'c2.android.avc.encoder', 'kind': 'known_software'},
            {'name': 'c2.foo.avc.encoder', 'kind': 'unverified'}])

    def test_api_status_and_timeouts_are_redacted(self):
        for code, status in [(201, 'not_running'), (403, 'denied'), (404, 'not_found'), (409, 'conflict'),
                             (413, 'too_large'), (503, 'unavailable'), (504, 'timeout')]:
            self.response.read.return_value = json.dumps({'code': code, 'msg': 'secret'}).encode()
            self.assertEqual(probe.android_declarations(self.identity, 1), (status, []))
        for error, status in [(OSError('secret'), 'unavailable'), (TimeoutError('secret'), 'timeout')]:
            self.conn.request.side_effect = error
            self.assertEqual(probe.android_declarations(self.identity, 1), (status, []))

    def test_invalid_or_missing_xml_does_not_claim_capabilities(self):
        for output, status in [('', 'no_output'), ('__KILO_UNREADABLE__', 'denied'),
                               ('<Included><Encoders/></Included>', 'no_entries'),
                               ('<MediaCodecs', 'invalid_xml'),
                               ('<!DOCTYPE a>' + self.xml, 'invalid_xml'), ('x' * 524289, 'too_large')]:
            self.reply(output)
            self.assertEqual(probe.android_declarations(self.identity, 1), (status, []))
        self.reply(self.xml, truncated=True)
        self.assertEqual(probe.android_declarations(self.identity, 1), ('too_large', []))
        self.reply(self.xml, exit_code=1, stderr='secret Permission denied')
        self.assertEqual(probe.android_declarations(self.identity, 1), ('denied', []))
        self.reply(self.xml + '\n__KILO_XML__\n__KILO_UNREADABLE__')
        self.assertEqual(probe.android_declarations(self.identity, 1)[0], 'partial')

    def test_response_size_and_format_limits_and_no_redirect(self):
        self.response.status = 302
        self.assertEqual(probe.android_declarations(self.identity, 1), ('unavailable', []))
        self.response.read.assert_not_called()
        self.conn.request.assert_called_once()
        self.response.status = 200
        for value, status in [(b'x' * 1048577, 'too_large'), (b'invalid', 'bad_response'),
                              (b'{"code":200,"data":null}', 'bad_response')]:
            self.response.read.return_value = value
            self.assertEqual(probe.android_declarations(self.identity, 1), (status, []))
            self.response.read.assert_called_with(1048577)
