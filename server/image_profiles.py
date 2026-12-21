"""Stable image names understood by the desktop client's Android-version parser."""
import re

ARM_TRANSLATION_LIBRARIES = {
    'digitalis': 'libberberis_arm64.so',
    'ndk': 'libndk_translation.so',
    'houdini': 'libhoudini.so',
}
ARM64_PROBE_SHA256 = '94d547ca814b614627fb73492d862fdacd60e5f98e8859c3a3fccf2aed3bc2ba'


def translation_supported(mode, android):
    """The probe targets API 31+ and the Digitalis overlay targets Android 16."""
    if mode == 'digitalis':
        return str(android) == '16'
    return mode in ('ndk', 'houdini') and str(android) in ('12', '13', '14', '15', '16', '17')


def verified_translation_id(profile):
    """Return the exact image ID exercised by the ARM64 JNI probe."""
    if (not isinstance(profile, dict) or profile.get('disabled') or profile.get('validated') is not True
            or profile.get('architecture') not in ('x86_64', 'amd64')):
        return None
    mode = profile.get('arm_translation')
    android = str(profile.get('android'))
    pinned = profile.get('image_id')
    receipt = profile.get('arm_translation_check')
    # Older receipts only existed for SDK 36. Never reuse them on other releases.
    if (not translation_supported(mode, android)
            or not isinstance(pinned, str) or not re.fullmatch(r'sha256:[a-f0-9]{64}', pinned)
            or not isinstance(receipt, dict) or receipt.get('image_id') != pinned
            or str(receipt.get('android', '16')) != android
            or receipt.get('bridge') != mode or receipt.get('bridge_library') != ARM_TRANSLATION_LIBRARIES[mode]
            or receipt.get('guest_abi') != 'x86_64' or receipt.get('apk_abi') != 'arm64-v8a'
            or receipt.get('apk_sha256') != ARM64_PROBE_SHA256 or receipt.get('jni_result_verified') is not True
            or type(receipt.get('checked_at')) is not int or receipt['checked_at'] <= 0):
        return None
    return pinned


def selectable_profile(profile):
    """Native runtime and translation each require their own acceptance check."""
    if (not isinstance(profile, dict) or profile.get('disabled')
            or (profile.get('native_runtime') and not profile.get('validated'))):
        return False
    return (profile.get('arm_translation') in (None, '') and 'arm_translation_check' not in profile
            or verified_translation_id(profile) is not None)


def client_repository(profile):
    name, version = str(profile['name']), str(profile['android'])
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', name) or not re.fullmatch(r'\d{1,2}', version):
        raise ValueError('Invalid local image profile identity')
    return 'kiloray_android' + version + '_' + name


GMS_PACKAGES = ('com.google.android.gms', 'com.google.android.gsf', 'com.android.vending')


def verified_gms_id(profile):
    """Return only the ID covered by a complete, image-specific static check."""
    if not selectable_profile(profile):
        return None
    image_id = profile.get('image_id')
    if not isinstance(image_id, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', image_id):
        return None
    if 'gms_check' in profile:
        receipt = profile['gms_check']
        if not isinstance(receipt, dict) or receipt.get('complete') is not True or receipt.get('missing') != []:
            return None
    else:
        receipt = profile.get('gms_system_apks')
    if not isinstance(receipt, dict) or receipt.get('image_id') != image_id:
        return None
    packages = receipt.get('packages')
    if not isinstance(packages, dict) or set(packages) != set(GMS_PACKAGES):
        return None
    for path in packages.values():
        if (not isinstance(path, str) or '..' in path.split('/') or '.' in path.split('/')
                or not re.fullmatch(r'/(?:system|(?:system/)?(?:product|system_ext))/priv-app/'
                                    r'(?:[^/\x00-\x1f]+/)?[^/\x00-\x1f]+\.apk', path)):
            return None
    return image_id if len(set(packages.values())) == len(GMS_PACKAGES) else None
