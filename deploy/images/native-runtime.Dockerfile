ARG BASE
FROM ${BASE}
LABEL kiloray.native-runtime="1"
COPY --chmod=0644 vendor/build.prop /vendor/build.prop
COPY --chmod=0755 vendor/bin/ /vendor/bin/
COPY vendor/etc/ /vendor/etc/
COPY --chmod=0755 system/bin/ /system/bin/
COPY system/etc/ /system/etc/
COPY system/app/ /system/app/
