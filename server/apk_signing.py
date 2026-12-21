"""Read SDK-specific identities only after apksigner has verified the APK."""
import re


def verified_signer(output, sdk):
    certificates = set()
    pattern = (r'(?:Signer #\d+|V[123](?:\.\d+)? Signer):?'
               r'(?: \(minSdkVersion=(\d+), maxSdkVersion=(\d+)\))?'
               r' certificate SHA-256 digest: ([a-fA-F0-9]{64})')
    for line in output.splitlines():
        match = re.fullmatch(pattern, line)
        if match and (match[1] is None or int(match[1]) <= sdk <= int(match[2])):
            certificates.add(match[3].lower())
    if len(certificates) != 1:
        raise RuntimeError('Expected one verified APK signer for SDK ' + str(sdk))
    return next(iter(certificates))
