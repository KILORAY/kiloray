// SPDX-License-Identifier: Apache-2.0
// Adapter for the pinned ReDroid Android 16 x86_64 GBM gralloc 0.1 HAL.
// Layout follows AOSP libhardware hardware.h and gralloc.h (LP64).
#include <android/log.h>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <dlfcn.h>
#include <mutex>

struct Module;
struct Device;
struct Methods { int (*open)(const Module*, const char*, Device**); };
struct Module {
    uint32_t tag;
    uint16_t majorMinor, api;
    const char *id, *name, *author;
    Methods* methods;
    void* dso;
    uint64_t reserved[25];
    void* mapper[18];
};
struct Device {
    uint32_t tag, version;
    Module* module;
    uint64_t reserved[12];
    int (*close)(Device*);
};
struct Allocator;
using Allocate = int (*)(Allocator*,int,int,int,int,const void**,int*);
struct Allocator { Device common; Allocate alloc; };
static_assert(sizeof(Module)==392 && offsetof(Allocator,alloc)==120);
static Module* vendor;
static Allocate allocate;
static std::mutex mutex;
extern "C" { Module HMI = {}; }

static int guarded(Allocator* a,int width,int height,int format,int usage,const void** out,int* stride) {
    // HAL_PIXEL_FORMAT_YCBCR_P010 has no bytes-per-pixel entry in this GBM implementation.
    if (format == 54) return -EINVAL;
    return allocate(a,width,height,format,usage,out,stride);
}

static int openDevice(const Module*, const char* name, Device** out) {
    std::lock_guard<std::mutex> lock(mutex);
    int result=vendor->methods->open(vendor,name,out);
    if (result==0 && *out && !strcmp(name,"gpu0")) {
        auto* a=reinterpret_cast<Allocator*>(*out);
        if (!allocate) allocate=a->alloc;
        if (allocate && a->alloc==allocate) a->alloc=guarded;
    }
    return result;
}
static Methods methods{openDevice};

__attribute__((constructor)) static void load() {
    void* lib=dlopen("/vendor/lib64/hw/gralloc.gbm.so",RTLD_NOW|RTLD_LOCAL);
    if (!lib) return;
    vendor=static_cast<Module*>(dlsym(lib,"HMI"));
    if (!vendor || vendor->majorMinor!=1 || !vendor->methods || !vendor->methods->open ||
        !vendor->id || strcmp(vendor->id,"gralloc")) return;
    HMI=*vendor;
    HMI.methods=&methods;
}
