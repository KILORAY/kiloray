"""Offline tests of release pinning and the generated Linux bootstrap."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

TEMPLATE = Path(__file__).with_name('bootstrap.sh')
URL = 'https://github.com/KILORAY/kiloray/releases/download/v1.0.0/kiloray-linux.run'
PACKAGE = b'''#!/bin/bash
set -eu
printf '%s\\n' "$@" > "$LAB/arguments"
[[ ${KILORAY_HIDE_PAIR:-} == 1 ]] || exit 90
if [[ ${READ_INPUT:-} == yes ]]; then
  read -r line
  printf '%s' "$line" > "$LAB/stdin"
fi
exit "${INSTALL_EXIT:-0}"
'''


class BootstrapTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.template = self.root / 'deploy/linux/bootstrap.sh'
        self.template.parent.mkdir(parents=True)
        shutil.copyfile(TEMPLATE, self.template)
        release = self.root / 'desktop/artifacts/linux'
        release.mkdir(parents=True)
        self.package = release / 'kiloray-linux.run'
        self.package.write_bytes(PACKAGE)
        self.bootstrap = release / 'bootstrap.sh'
        self.build()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        # Restrict PATH to the fixtures and local utilities. No network clients.
        for name in ('awk', 'sha256sum', 'shasum', 'mktemp', 'rm', 'cp'):
            if shutil.which(name):
                (self.bin / name).symlink_to(shutil.which(name))
        self.stub('uname', 'case "$1" in -s) echo "${OS:-Linux}";; -m) echo "${ARCH:-x86_64}";; esac')
        self.stub('curl', '''
printf '%s\\n' "$@" >> "$LAB/download"
while [[ $# -gt 0 && $1 != --output ]]; do shift; done
cp "$LAB/desktop/artifacts/linux/kiloray-linux.run" "$2"
case "${DOWNLOAD:-}" in
  failed) exit 22 ;;
  empty) : > "$2" ;;
  changed) printf 'unexpected' >> "$2" ;;
esac''')
        self.stub('ip', 'printf "%s\\n" "${ADDRESSES:-}"')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/bash\nset -eu\n' + body + '\n')
        path.chmod(0o755)

    def build(self, tag='v1.0.0', success=True):
        result = subprocess.run(['/bin/bash', str(self.template), '--build', tag], cwd=self.root,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def launch(self, *args, line='', interactive=False, **settings):
        # Keep the release itself free of runtime environment overrides for
        # paths, URLs, platform detection and root checks.
        script = self.bootstrap.read_text()
        for source, target in (
            ('export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin', 'export PATH="$LAB/bin"'),
            ('/tmp/kiloray-bootstrap.', '"$LAB"/kiloray-bootstrap.'),
            ('/etc/centos-release', '"$LAB"/centos-release'),
            ('/opt/kiloray/current', '"$LAB"/current'),
            ('/etc/kiloray/public.json', '"$LAB"/public.json'),
            ('EUID != 0', 'TEST_UID != 0')
        ):
            self.assertIn(source, script)
            script = script.replace(source, target)
        for name in ('download', 'arguments', 'stdin'):
            (self.root / name).unlink(missing_ok=True)
        command = ['/bin/bash', '-c', script, '--', *args]
        env = dict(LAB=str(self.root), TEST_UID='0')
        env.update(settings)
        if interactive:
            master, slave = os.openpty()
            try:
                os.write(master, line.encode())
                result = subprocess.run(command, env=env, cwd=self.root, stdin=slave, stdout=slave,
                                        stderr=subprocess.PIPE, text=True, timeout=10)
            finally:
                os.close(master)
                os.close(slave)
        else:
            result = subprocess.run(command, env=env, cwd=self.root, input=line, capture_output=True,
                                    text=True, timeout=10)
        self.assertFalse(list(self.root.glob('kiloray-bootstrap.*')))
        return result

    def accepted(self, *args, **settings):
        result = self.launch(*args, **settings)
        self.assertEqual(result.returncode, 0, result.stderr)
        return (self.root / 'arguments').read_text().splitlines()

    def test_release_is_reproducible_and_requires_a_safe_tag_and_local_package(self):
        first = self.bootstrap.read_bytes()
        self.assertIn(hashlib.sha256(PACKAGE).hexdigest().encode(), first)
        self.assertNotIn(str(self.root).encode(), first)
        self.build()
        self.assertEqual(self.bootstrap.read_bytes(), first)
        for bad in ('../fixture', 'release; echo ignored', 'x\nnext', 'v1?query'):
            self.build(bad, success=False)
        self.package.unlink()
        self.build(success=False)
        self.assertEqual(self.bootstrap.read_bytes(), first)

    def test_only_pinned_asset_downloaded_with_https_redirects_and_no_interactive_input_loss(self):
        flags = ['--check', '--host', 'example.invalid', '--port', '17444', '--no-pull']
        self.assertEqual(self.accepted(*flags, TEST_UID='1000', READ_INPUT='yes', line='fixture\n'), flags)
        self.assertEqual((self.root / 'stdin').read_text(), 'fixture')
        options = (self.root / 'download').read_text().splitlines()
        self.assertEqual(options[0], '-q')
        self.assertEqual([x for x in options if '://' in x], [URL])
        self.assertIn('--fail', options)
        self.assertIn('--location', options)
        self.assertNotIn('--insecure', options)
        for name in ('--proto', '--proto-redir'):
            self.assertEqual(options[options.index(name) + 1], '=https')

    def test_failed_download_empty_or_corrupt_package_never_executes_even_on_check(self):
        for mode in ('failed', 'empty', 'changed'):
            with self.subTest(mode=mode):
                result = self.launch('--check', DOWNLOAD=mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / 'arguments').exists())

    def test_unsupported_architecture_os_missing_privileges_and_management_refused_before_download(self):
        for args, env in [([], {'ARCH': 'riscv64'}), ([], {'OS': 'Darwin'}),
                          ([], {'TEST_UID': '1000'}), (['--admin', 'pair'], {}), (['--admin=pair'], {})]:
            self.assertNotEqual(self.launch(*args, **env).returncode, 0)
            self.assertFalse((self.root / 'download').exists())

    def test_stream9_detects_el9_without_implicitly_rebooting_or_exposing_secrets(self):
        (self.root / 'centos-release').write_text('CentOS Stream release 9\n')
        self.assertEqual(self.accepted('--check'), ['--check', '--el9'])
        self.assertEqual(self.accepted('--check', ARCH='aarch64'), ['--check'])
        self.assertEqual(self.accepted(), ['--arm-translation', 'auto', '--el9'])
        flags = ['--el9', '--reboot-if-needed', '--host', '192.168.42.7', '--allow-client', '192.168.42.8']
        self.assertEqual(self.accepted(*flags), flags)

    def test_upgrades_do_not_replace_address_pairing_or_force_a_new_android_image(self):
        (self.root / 'current').mkdir()
        (self.root / 'centos-release').write_text('CentOS Stream release 9\n')
        self.assertEqual(self.accepted(interactive=True, line='ignored\n'), ['--arm-translation', 'auto'])
        self.assertEqual(self.accepted('--no-deps'), ['--no-deps'])
        (self.root / 'current').rmdir()
        (self.root / 'public.json').touch()
        self.assertEqual(self.accepted(), ['--arm-translation', 'auto'])

    def test_interactive_private_address_choice_skips_containers_public_ips_and_duplicates(self):
        addresses = '''1: docker0 inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0
2: eth0 inet 192.0.2.8/24 brd 192.0.2.255 scope global eth0
3: eth1 inet 10.3.1.3/24 brd 10.3.1.255 scope global eth1
3: eth1 inet 10.3.1.3/24 brd 10.3.1.255 scope global eth1
4: tun0 inet 10.2.1.3/24 scope global tun0
5: eth2 inet 192.168.42.7/24 brd 192.168.42.255 scope global eth2'''
        opts = {'interactive': True, 'ADDRESSES': addresses}
        self.assertEqual(self.accepted(line='2\n', **opts)[-2:], ['--host', '192.168.42.7'])
        self.assertEqual(self.accepted(line='\n', **opts), ['--arm-translation', 'auto'])
        self.assertEqual(self.accepted(line='example.invalid\n', **opts)[-2:], ['--host', 'example.invalid'])
        self.assertNotEqual(self.launch(line='3\n', **opts).returncode, 0)
        self.assertFalse((self.root / 'arguments').exists())

    def test_installer_failure_propagates_and_temporary_download_is_cleaned(self):
        self.assertEqual(self.launch('--check', INSTALL_EXIT='23').returncode, 23)


if __name__ == '__main__':
    unittest.main()
