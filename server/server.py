#!/usr/bin/env python3
"""KILORAY control API and dashboard for independently managed Android containers."""
import argparse
import hmac
import ipaddress
import json
import pathlib
import re
import threading
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit, unquote
from engine import Platform, Docker, Fault
from runtime_identity import capture_runtime
from backup_transport import BACKUP_PATHS
from project_layout import PROJECT, SERVER

# Capture once at import. Editing files must never make an old process claim an upgrade.
CONTROL_RUNTIME = capture_runtime('control')


def make_server(app, address=('127.0.0.1', 18192), token=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_):
            pass  # Never log commands, bearer tokens, or device data.

        def answer(self, status, data, message='success', code=200):
            raw = json.dumps({'code': code, 'data': data, 'msg': message}, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(raw)
            self.close_connection = True

        def handle_request(self):
            self.connection.settimeout(35)
            try:
                if token and not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                    raise Fault('Authentication required', 401)
                origin = self.headers.get('Origin')
                host = self.headers.get('Host', '')
                if origin and origin != 'http://' + host:
                    raise Fault('Cross-origin requests are refused', 403)
                # Protect loopback control APIs from browser DNS rebinding.
                expected = {address[0], 'localhost', '127.0.0.1', '[::1]'}
                if not token and host.split(':')[0] not in expected:
                    raise Fault('Unexpected Host header', 403)
                path = urlsplit(self.path).path
                if path in BACKUP_PATHS:
                    from backup_api import BackupService
                    from backup_http import handle_backup
                    with self.server.backup_lock:
                        if self.server.backup_service is None:
                            self.server.backup_service = BackupService(app)
                    handle_backup(self, self.server.backup_service)
                    return
                body = {}
                if self.command == 'POST':
                    if self.headers.get('Transfer-Encoding'):
                        raise Fault('Chunked request bodies are not accepted', 400)
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 <= size <= 1024**2:
                        raise Fault('Request body too large', 413)
                    raw = self.rfile.read(size)
                    body = json.loads(raw or b'{}')
                    if not isinstance(body, dict):
                        raise Fault('JSON object required', 400)
                if path == '/' and self.command == 'GET':
                    raw = (SERVER / 'dashboard.html').read_bytes()
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(raw)))
                    self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'")
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                data = self.dispatch(path, body)
                self.answer(200, data)
            except Fault as e:
                self.answer(200 if e.code == 201 else e.code, {}, str(e), e.code)
            except (ValueError, TypeError, KeyError):
                self.answer(400, {}, 'Invalid request or incomplete engine response', 400)
            except (OSError, RuntimeError):
                self.answer(503, {}, 'Docker or local storage unavailable; inspect diagnostics', 503)

        def dispatch(self, path, body):
            get = self.command == 'GET'
            if path == '/api/runtime' and get:
                return dict(CONTROL_RUNTIME, lifecycle={
                    'owned_running_delete': True, 'deleted_receipt_idempotent': True,
                    'data_volume_retained': True}, complete_replica=False)
            if path == '/api/diagnostics' and get:
                return app.diagnostics()
            if path == '/api/storage' and get:
                return app.storage_info()
            if path == '/api/host_metrics' and get:
                return app.host_metrics()
            activate = re.fullmatch(r'/api/stream/activate/(KILO[A-F0-9]{20})', path)
            if activate and not get:
                return app.activate_stream(activate[1], body.get('created'), body.get('adb_port'),
                                           stagger=body.get('stagger') is True, preview=body.get('preview') is True)
            if path == '/v1/prune_images' and get:
                qs = parse_qs(urlsplit(self.path).query)
                raw_imgs = qs.get('image', [''])[0]
                imgs = [x.strip() for x in raw_imgs.split(',') if x.strip()] if raw_imgs else None
                return app.prune_images(imgs)
            if path == '/v1/heartbeat' and get:
                d = app.diagnostics()
                return {'version': 'kiloray/1.0.0', 'http_status': True,
                        'runtime': CONTROL_RUNTIME, 'image_build_version': 1,
                        'framework_watchdog': bool(getattr(app,'recovery_active', False)),
                        'auto_recovery_version': 1 if getattr(app, 'recovery_active', False) else 0,
                        'docker_status': d['docker']['available'], 'ping_status': True,
                        'capabilities': ['inventory', 'lifecycle', 'android-shell', 'ios-container'],
                        'complete_api_coverage': False}
            if path == '/ios_api/v1/capabilities' and get:
                return app.ios.capabilities()
            if path == '/ios_api/v1/list' and get:
                qs = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                return app.ios.inventory(identity=qs.get('id', [None])[0], probe=qs.get('probe') != ['0'])
            if path == '/ios_api/v1/create' and not get:
                return app.ios.create(body)
            if path in ['/ios_api/v1/' + a for a in ['run', 'stop', 'reboot', 'delete']] and not get:
                return app.ios.action(path.rsplit('/', 1)[1], body.get('ids') or body.get('db_ids'))
            if path == '/ios_api/v1/clone' and not get:
                return app.ios.clone(body)
            if path == '/ios_api/v1/install_ipa' and not get:
                return app.ios.install_ipa(body)
            if path == '/ios_api/v1/reset' and not get:
                return app.ios.reset(body)
            if path == '/ios_api/v1/disk/reclaim' and not get:
                return app.ios.reclaim_disk()
            if path == '/container_api/v1/disk/reclaim' and not get:
                return app.reclaim_disk()
            if path == '/ios_api/v1/snapshots' and get:
                qs = parse_qs(urlsplit(self.path).query)
                return app.ios.list_snapshots(qs.get('id', [None])[0])
            if path == '/ios_api/v1/snapshots/create' and not get:
                return app.ios.create_snapshot(body)
            if path == '/ios_api/v1/snapshots/restore' and not get:
                return app.ios.restore_snapshot(body)
            if path == '/ios_api/v1/snapshots/delete' and not get:
                return app.ios.delete_snapshot(body)
            if path == '/ios_api/v1/proxy/apply' and not get:
                return app.ios_workflow.apply_proxy(body)
            if path == '/ios_api/v1/proxy/clear' and not get:
                return app.ios_workflow.clear_proxy(body)
            if path == '/ios_api/v1/proxy/status' and not get:
                return app.ios_workflow.proxy_status(body)
            if path == '/ios_api/v1/env/set' and not get:
                return app.ios_workflow.set_env(body)
            if path == '/ios_api/v1/input/text' and not get:
                return app.ios_workflow.input_text(body)
            if path == '/ios_api/v1/accounts/backups' and get:
                qs = parse_qs(urlsplit(self.path).query)
                return app.ios_workflow.list_backups(qs.get('appId', [None])[0])
            if path == '/ios_api/v1/accounts/export' and not get:
                return app.ios_workflow.export_backup(body)
            if path == '/ios_api/v1/accounts/restore' and not get:
                return app.ios_workflow.restore_backup(body)
            if path == '/ios_api/v1/accounts/delete' and not get:
                return app.ios_workflow.delete_backup(body)
            if path == '/ios_api/v1/pools' and get:
                return app.ios_workflow.get_pools()
            if path == '/ios_api/v1/pools/save' and not get:
                return app.ios_workflow.save_pools(body)
            if path == '/ios_api/v1/pools/assign_proxy' and not get:
                return app.ios_workflow.assign_pool_proxy(body)
            if path == '/ios_api/v1/workflows/run' and not get:
                return app.ios_workflow.start_workflow(body)
            if path == '/ios_api/v1/workflows/status' and get:
                qs = parse_qs(urlsplit(self.path).query)
                return app.ios_workflow.workflow_status(qs.get('jobId', [None])[0])
            if path == '/ios_api/v1/workflows/stop' and not get:
                return app.ios_workflow.stop_workflow(body)
            if path == '/ios_api/v1/workflows/templates' and get:
                return app.ios_workflow.list_templates()
            if path == '/ios_api/v1/workflows/recipes' and get:
                return app.ios_workflow.list_recipes()
            if path == '/ios_api/v1/workflows/recipes/save' and not get:
                return app.ios_workflow.save_recipe(body)
            if path == '/ios_api/v1/workflows/recipes/delete' and not get:
                return app.ios_workflow.delete_recipe(body)
            if path == '/pool_api/v1/accounts' and get:
                return app.engagement_pool.list_accounts(parse_qs(urlsplit(self.path).query))
            if path == '/pool_api/v1/accounts/export_csv' and get:
                return {'csv': app.engagement_pool.export_csv_text(parse_qs(urlsplit(self.path).query))}
            if path == '/pool_api/v1/config' and get:
                return app.engagement_pool.get_config()
            if path == '/pool_api/v1/config' and not get:
                return app.engagement_pool.save_config(body)
            if path == '/pool_api/v1/dm/import' and not get:
                return app.engagement_pool.import_dm_targets(body)
            if path == '/pool_api/v1/schedule' and not get:
                return app.engagement_pool.save_schedule(body)
            if path == '/pool_api/v1/batch/start' and not get:
                return app.engagement_pool.start_batch(body)
            if path == '/pool_api/v1/batch/status' and get:
                return app.engagement_pool.batch_status()
            if path == '/pool_api/v1/batch/stop' and not get:
                return app.engagement_pool.stop_batch()
            ios_logs = re.fullmatch(r'/ios_api/v1/logs/(IOS[A-F0-9]{20})', path)
            if ios_logs and get:
                qs = parse_qs(urlsplit(self.path).query)
                return app.ios.logs(ios_logs.group(1), tail=qs.get('tail', ['40'])[0])
            if path == '/ios_api/v1/ui_tree' and get:
                qs = parse_qs(urlsplit(self.path).query)
                iid = (qs.get('id') or [''])[0]
                return app.ios.dump_ui_tree(iid, timeout=float((qs.get('timeout') or ['1.5'])[0]))
            if path == '/v1/authenticity/keybox':
                from device_authenticity import DeviceAuthenticityManager
                mgr = DeviceAuthenticityManager(app.root, ios=app.ios)
                if get:
                    return mgr.keybox_status()
                if body.get('action') == 'delete':
                    return mgr.delete_keybox()
                try:
                    return mgr.save_keybox(body.get('xml', ''))
                except ValueError as exc:
                    raise Fault(str(exc), 400) from exc
            if path == '/v1/authenticity/apply' and not get:
                from device_authenticity import DeviceAuthenticityManager
                mgr = DeviceAuthenticityManager(app.root, ios=app.ios)
                iid = str(body.get('id') or body.get('instance_id') or '')
                if iid.startswith('IOS'):
                    return mgr.apply_ios_hardening(
                        iid,
                        model=str(body.get('model') or 'iPhone15,2'),
                        country=str(body.get('country') or 'US'),
                    )
                raise Fault('Android authenticity hardening must be invoked via gateway (18182)', 400)
            if path == '/v1/authenticity/audit' and get:
                from device_authenticity import DeviceAuthenticityManager
                mgr = DeviceAuthenticityManager(app.root, ios=app.ios)
                qs = parse_qs(urlsplit(self.path).query)
                iid = (qs.get('id') or [''])[0]
                if iid.startswith('IOS'):
                    return mgr.audit_ios(iid)
                raise Fault('Android authenticity audit must be invoked via gateway (18182)', 400)
            if path.startswith('/v1/managed_workflows') or path.startswith('/v1/cf_email'):
                if not hasattr(app, 'managed_workflows'):
                    try:
                        from managed_workflow_engine import ManagedWorkflowEngine
                    except ImportError as exc:
                        raise Fault('Managed workflow extension is not installed', 501) from exc
                    app.managed_workflows = ManagedWorkflowEngine(
                        app.root, ios=app.ios, ios_workflow=app.ios_workflow,
                        engagement_pool=app.engagement_pool,
                    )
                mw = app.managed_workflows
                if path == '/v1/managed_workflows' and get:
                    return {'workflows': mw.list_workflows()}
                if path == '/v1/managed_workflows' and not get:
                    return mw.save_workflow(body)
                if path == '/v1/managed_workflows/status' and get:
                    qs = parse_qs(urlsplit(self.path).query)
                    return mw.status((qs.get('id') or [''])[0])
                if path == '/v1/managed_workflows/start' and not get:
                    return mw.start_workflow(str(body.get('id') or ''))
                if path == '/v1/managed_workflows/stop' and not get:
                    return mw.stop_workflow(str(body.get('id') or ''))
                if path == '/v1/managed_workflows/delete' and not get:
                    return mw.delete_workflow(str(body.get('id') or ''))
                if path == '/v1/managed_workflows/export' and not get:
                    from managed_workflow_engine import export_flow_bundle
                    wf = mw.get_workflow(str(body.get('id') or ''))
                    if not wf:
                        raise Fault('工作流不存在', 404)
                    return export_flow_bundle(wf)
                if path == '/v1/managed_workflows/import' and not get:
                    from managed_workflow_engine import import_flow_bundle
                    return mw.save_workflow(import_flow_bundle(body))
                if path == '/v1/cf_email/test' and not get:
                    return mw.cf_email.test_connection(body)
                if path == '/v1/cf_email/pool':
                    return mw.cf_email.load() if get else mw.cf_email.save(body.get('providers') or [], body.get('strategy') or 'round_robin')
            if path == '/v1/get_img_list' and get:
                return {'list': [{'name': k, **v} for k, v in app.profiles().items()]}
            if path == '/container_api/v1/get_db':
                return app.inventory()
            prefix = '/container_api/v1/get_android_detail/'
            if path.startswith(prefix) and get:
                with app.lock:
                    row = app.row(path[len(prefix):])
                    return app.describe(row, app.owned(row))
            if path == '/container_api/v1/create' and not get:
                return app.create(body, self.headers.get('Idempotency-Key'))
            match = re.fullmatch(r'/container_api/v1/rename/(KILO[A-F0-9]{20})/(.+)', path)
            if match and get:
                return app.rename(match.group(1), unquote(match.group(2)))
            if path in ['/container_api/v1/' + a for a in ['run', 'stop', 'reboot', 'delete']] and not get:
                return app.action(path.rsplit('/', 1)[1], body.get('db_ids'))
            if path == '/container_api/v1/reset' and not get:
                return app.reset(body.get('db_ids'))
            if path == '/container_api/v1/recreate' and not get:
                return app.recreate(body.get('db_id'), properties=body.get('properties'),
                                    template=body.get('template'), image=body.get('image'),
                                    wipe_data=bool(body.get('wipe_data', False)),
                                    start=bool(body.get('start', True)),
                                    expected_stopped_generation=body.get('expected_stopped_generation'))
            if path == '/container_api/v1/clone' and not get:
                return app.clone(body)
            if path == '/container_api/v1/clone_status' and get:
                return app.clone_status()
            if path == '/container_api/v1/update_resources' and not get:
                return app.update_resources(
                    body.get('db_id'),
                    memory=body.get('memory'),
                    cpus=body.get('cpus'),
                    power_mode=body.get('power_mode'),
                )
            if path == '/container_api/v1/wake' and not get:
                return app.wake_instance(body.get('db_id'))
            if path == '/container_api/v1/watchdog/status' and get:
                qs = parse_qs(urlsplit(self.path).query)
                try:
                    limit = int(qs.get('limit', ['50'])[0])
                except ValueError:
                    limit = 50
                return app.watchdog_status(limit=limit)
            if path == '/container_api/v1/watchdog/reset' and not get:
                return app.watchdog_reset(body.get('db_id'))
            if path == '/container_api/v1/lease/acquire' and not get:
                lease_id = app.acquire_task_lease(
                    body.get('db_id'),
                    reason=body.get('reason', 'task'),
                    ttl=body.get('ttl', 600.0),
                )
                return {'lease_id': lease_id}
            if path == '/container_api/v1/lease/renew' and not get:
                renewed = app.renew_task_lease(
                    body.get('db_id'),
                    body.get('lease_id'),
                    ttl=body.get('ttl', 600.0),
                )
                return {'renewed': renewed}
            if path == '/container_api/v1/lease/release' and not get:
                app.release_task_lease(body.get('db_id'), body.get('lease_id'))
                return {'released': True}
            prefix = '/android_api/v1/shell/'
            if path.startswith(prefix) and not get:
                return app.shell(path[len(prefix):], body.get('cmd'))
            match = re.fullmatch(r'/android_api/v2/(KILO[A-F0-9]{20})/system/shell', path)
            if match and not get:
                return app.shell(match.group(1), body.get('command'))
            if path == '/api/images/sources' and get:
                from android_images import sources
                return sources(app.docker)
            if path == '/api/images/install' and not get:
                from android_images import pull
                return pull(app, body)
            if path == '/api/images/verify_translation' and not get:
                from android_images import verify_request
                return verify_request(app, body)
            if path == '/api/images/build' and not get:
                directory = body.get('kit_dir')
                if not isinstance(directory, str) or set(body) != {'kit_dir'}:
                    raise Fault('Invalid build request', 400)
                return app.build_image_recipe(directory)
            if path == '/api/images/check_gms':
                if self.command != 'POST':
                    raise Fault('镜像检查仅支持 POST', 405)
                if self.path != path:
                    raise Fault('镜像检查不接受额外参数', 400)
                from gms_image import check_catalog_image
                return check_catalog_image(app, body)
            if path == '/api/images/import' and not get:
                return app.import_image_tar(body.get('tar_path'), name=body.get('name'),
                                            android_version=body.get('android', '16'),
                                            arm_translation=body.get('arm_translation'))
            if path == '/api/images/capabilities' and not get:
                return app.probe_capabilities(body.get('db_id'))
            if path == '/api/images/template/prewarm' and not get:
                return app.prewarm_template(body.get('profile'))
            if path == '/api/images/template/status' and get:
                return app.template_status()
            if path == '/api/images/template/delete' and not get:
                return app.delete_template(body.get('profile'))
            if path == '/api/images/pull' and not get:
                p = app.profiles().get(body.get('image'))
                if p is None:
                    raise Fault('Unknown image profile', 400)
                app.docker.run(['pull', '--platform', 'linux/' + p['architecture'], p['reference']], 600)
                return {'image': p['reference'], 'pulled': True, 'runtime_verified': False}
            raise Fault('Capability not implemented: ' + path, 501)

        do_GET = handle_request
        do_POST = handle_request

    server = ThreadingHTTPServer(address, Handler)
    server.backup_service = None
    server.backup_lock = threading.Lock()
    # Wait for in-flight mutations before a source upgrade closes the database.
    server.daemon_threads = False
    return server


def recovery_loop(app, stop):
    while not stop.wait(12):
        try:
            app.recover_exited()
        except (Fault, OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            print('Recovery deferred:', type(error).__name__, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--state', default=str(PROJECT / 'state'))
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=18192)
    parser.add_argument('--socket', default='/var/run/docker.sock')
    parser.add_argument('--docker', default='docker')
    parser.add_argument('--token-file')
    parser.add_argument('--android-runtime', action='store_true')
    parser.add_argument('--doctor', action='store_true')
    args = parser.parse_args()
    token = pathlib.Path(args.token_file).read_text().strip() if args.token_file else None
    if args.token_file and (not token or len(token) < 32):
        parser.error('Token must contain at least 32 characters')
    if not ipaddress.ip_address(args.bind).is_loopback and not token:
        parser.error('A bearer token is required when listening outside loopback')
    app = Platform(args.state, Docker(args.socket, args.docker), args.android_runtime)
    if args.doctor:
        print(json.dumps(app.diagnostics(), ensure_ascii=False, indent=2))
        return
    server = make_server(app, (args.bind, args.port), token)
    stop = threading.Event()
    worker = threading.Thread(target=recovery_loop, args=(app, stop), name='guest-recovery')
    if args.android_runtime:
        worker.start()
        app.recovery_active = True
    print('KILORAY: http://%s:%d' % server.server_address, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
        if worker.is_alive():
            worker.join()
        app.db.close()


if __name__ == '__main__':
    main()
