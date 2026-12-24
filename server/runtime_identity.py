"""Identify the source loaded by each service, independently of Android readiness."""
import hashlib
import json
import os
import time
from project_layout import PROJECT, source_path

ROOT = PROJECT
COMPONENT_FILES = {
    'control': ('resources/graphics/gralloc.kiloray.so', 'android_images.py', 'digitalis.py', 'resources/redroid-images.json',
                'build-x86-arm-image.py', 'x86-arm-translation.Dockerfile', 'verify-x86-translation.py', 'server.py', 'engine.py', 'ios_engine.py', 'device_authenticity.py', 'host_resources.py', 'watchdog.py', 'image_builder.py', 'image_capabilities.py', 'gms_image.py', 'gms_bundle.py',
                'resources/gms/KiloraySafetyCenter.apk', 'resources/gms/LICENSE', 'image_profiles.py', 'image_defaults.py',
                'adi_api.py', 'adi_zip.cjs', 'backup_api.py', 'backup_http.py', 'backup_transport.py', 'runtime_identity.py', 'project_layout.py',
                'runtime_paths.py', 'multipart_form.py'),
    'gateway': ('kiloray_gateway.py', 'device_authenticity.py', 'host_resources.py', 'android_api.py', 'android_packages.py', 'android_probe.py', 'legacy_api.py', 'gms_runtime.py', 'guest_network.py', 'camera_api.py', 'relay_control.py', 'image_defaults.py', 'proxy_api.py',
                'distribution.py', 'ops_api.py', 'android_system.py', 'android_app.py', 'android_ai.py',
                'android_content.py', 'android_input.py', 'android_ui.py', 'android_workflow.py', 'automation.py', 'automation_device.py', 'hosted_jobs.py',
                'automation-runner.cjs', 'project-root.cjs', 'plugin_format.py', 'plugin_registry.py', 'plugin-sdk/signature.cjs',
                'resources/automation/quickjs.cjs', 'resources/automation/quickjs.wasm',
                'resources/automation/LICENSE.quickjs', 'resources/automation/page-reader.dex', 'android_errors.py',
                'sim_api.py', 'initialization.py', 'adi_api.py', 'adi_zip.cjs', 'creation.py', 'image_profiles.py', 'backup_transport.py', 'runtime_identity.py', 'project_layout.py',
                'runtime_paths.py', 'multipart_form.py', 'cert_api.py'),
    'manager': ('host_services.py', 'project-root.cjs', 'vaapi-stream.cjs', 'host-video.cjs', 'resources/screen-capture/screen.jar', 'resources/screen-capture/manifest.json', 'stream-relay.cjs', 'desktop/electron/secure-transport.cjs', 'ios-stream-relay.cjs', 'preview-relay.cjs', 'proxy_keeper.py',
                'initialization_keeper.py', 'gms_runtime.py', 'initialization.py', 'runtime_identity.py', 'project_layout.py'),
}


def capture_runtime(component, root=ROOT):
    files = {name: hashlib.sha256(source_path(name, root).read_bytes()).hexdigest()
             for name in COMPONENT_FILES[component]}
    fingerprint = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {'component': component, 'revision': '20261217.7', 'source_sha256': fingerprint,
            'source_files': files, 'pid': os.getpid(), 'loaded_at': time.time()}


if __name__ == '__main__':
    print(json.dumps({name: capture_runtime(name) for name in COMPONENT_FILES}, indent=2))
