# Build an x86_64 ReDroid Android image with ARM64/ARM32 binary translation
# (libndk_translation or libhoudini). Overlay must contain system/lib*, system/etc/init/*.rc,
# and system/etc/binfmt_misc/* verified by tools/build-x86-arm-image.py.
ARG BASE
FROM ${BASE}
ARG BRIDGE
LABEL kiloray.x86-arm-bridge="${BRIDGE}"
COPY system/ /system/
