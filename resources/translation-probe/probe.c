// A leaf JNI method. The two opaque pointers are unused JNIEnv* and jclass.
// No NDK headers, android-specific system libraries or x86 fallback required.
#if !defined(__aarch64__) || !defined(__ANDROID__)
#error This probe must only be compiled for Android ARM64
#endif
_Static_assert(sizeof(int) == 4, "JNI jint requires 32 bits");

__attribute__((visibility("default")))
int Java_app_kiloray_armprobe_MainActivity_compute(void *env, void *klass, int challenge) {
    unsigned int mixed = ((unsigned int)challenge ^ 0x5a171958u) * 1664525u + 1013904223u;
    return (int)(mixed & 0x7fffffffu);
}
