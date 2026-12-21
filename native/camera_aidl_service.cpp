// SPDX-License-Identifier: Apache-2.0
// Independent Android 16 Virtual Camera AIDL HAL (ICameraProvider V2).
// Exposes realistic Back (0) and Front (1) camera devices to Android cameraserver.
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <android/log.h>
#include <camera/NdkCameraMetadataTags.h>
#include <linux/dma-buf.h>
#include <sys/ioctl.h>
#include <poll.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <dlfcn.h>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace {

constexpr const char* kProviderDesc = "android.hardware.camera.provider.ICameraProvider";
constexpr const char* kProviderInst = "android.hardware.camera.provider.ICameraProvider/internal/0";
constexpr const char* kProviderHash = "5c3de5da344a2cf7f68e1078a9ed9d6770e59136";
constexpr int32_t kProviderVersion = 2;

constexpr const char* kDeviceDesc = "android.hardware.camera.device.ICameraDevice";
constexpr const char* kDeviceHash = "888b264e36236404a7d0230a181f29b9f6e595e5";
constexpr int32_t kDeviceVersion = 2;

constexpr const char* kSessionDesc = "android.hardware.camera.device.ICameraDeviceSession";
constexpr const char* kSessionHash = "888b264e36236404a7d0230a181f29b9f6e595e5";
constexpr int32_t kSessionVersion = 2;

constexpr const char* kCallbackDesc = "android.hardware.camera.device.ICameraDeviceCallback";

constexpr transaction_code_t kTxGetVersion = FIRST_CALL_TRANSACTION + 16777214;
constexpr transaction_code_t kTxGetHash = FIRST_CALL_TRANSACTION + 16777213;

// Frozen AOSP camera_metadata_t binary layout (system/media/camera/src/camera_metadata.c).
struct CameraMetadataHeader {
    uint32_t size;
    uint32_t version;
    uint32_t flags;
    uint32_t entry_count;
    uint32_t entry_capacity;
    uint32_t entries_start;
    uint32_t data_count;
    uint32_t data_capacity;
    uint32_t data_start;
    uint32_t padding;
    uint64_t vendor_id;
};
static_assert(sizeof(CameraMetadataHeader) == 48, "camera_metadata header must be 48 bytes");

struct CameraMetadataEntry {
    uint32_t tag;
    uint32_t count;
    union {
        uint32_t offset;
        uint8_t value[4];
    } data;
    uint8_t type;
    uint8_t reserved[3];
};
static_assert(sizeof(CameraMetadataEntry) == 16, "camera_metadata entry must be 16 bytes");

enum MetaType : uint8_t {
    TYPE_BYTE = 0,
    TYPE_INT32 = 1,
    TYPE_FLOAT = 2,
    TYPE_INT64 = 3,
    TYPE_DOUBLE = 4,
    TYPE_RATIONAL = 5,
};

struct RawEntry {
    uint32_t tag;
    MetaType type;
    uint32_t count;
    std::vector<uint8_t> bytes;
};

class MetadataBuilder {
public:
    void addBytes(uint32_t tag, const std::vector<uint8_t>& v) {
        entries_.push_back({tag, TYPE_BYTE, uint32_t(v.size()), v});
    }
    void addInt32(uint32_t tag, const std::vector<int32_t>& v) {
        std::vector<uint8_t> b(v.size() * 4);
        std::memcpy(b.data(), v.data(), b.size());
        entries_.push_back({tag, TYPE_INT32, uint32_t(v.size()), std::move(b)});
    }
    void addInt64(uint32_t tag, const std::vector<int64_t>& v) {
        std::vector<uint8_t> b(v.size() * 8);
        std::memcpy(b.data(), v.data(), b.size());
        entries_.push_back({tag, TYPE_INT64, uint32_t(v.size()), std::move(b)});
    }
    void addFloat(uint32_t tag, const std::vector<float>& v) {
        std::vector<uint8_t> b(v.size() * 4);
        std::memcpy(b.data(), v.data(), b.size());
        entries_.push_back({tag, TYPE_FLOAT, uint32_t(v.size()), std::move(b)});
    }
    void addRational(uint32_t tag, int32_t num, int32_t den) {
        int32_t pair[2] = {num, den};
        std::vector<uint8_t> b(8);
        std::memcpy(b.data(), pair, 8);
        entries_.push_back({tag, TYPE_RATIONAL, 1, std::move(b)});
    }

    std::vector<uint8_t> build() {
        std::sort(entries_.begin(), entries_.end(),
                  [](const RawEntry& a, const RawEntry& b) { return a.tag < b.tag; });
        std::vector<CameraMetadataEntry> table;
        std::vector<uint8_t> data;
        table.reserve(entries_.size());
        for (const auto& e : entries_) {
            CameraMetadataEntry rec{};
            rec.tag = e.tag;
            rec.count = e.count;
            rec.type = e.type;
            if (e.bytes.size() <= 4) {
                if (!e.bytes.empty()) std::memcpy(rec.data.value, e.bytes.data(), e.bytes.size());
            } else {
                while (data.size() % 8 != 0) data.push_back(0);
                rec.data.offset = uint32_t(data.size());
                data.insert(data.end(), e.bytes.begin(), e.bytes.end());
            }
            table.push_back(rec);
        }
        while (data.size() % 8 != 0) data.push_back(0);

        uint32_t entriesStart = sizeof(CameraMetadataHeader);
        uint32_t dataStart = entriesStart + uint32_t(table.size() * sizeof(CameraMetadataEntry));
        while (dataStart % 8 != 0) dataStart++;
        uint32_t totalSize = dataStart + uint32_t(data.size());
        while (totalSize % 8 != 0) totalSize++;

        std::vector<uint8_t> out(totalSize, 0);
        CameraMetadataHeader hdr{};
        hdr.size = totalSize;
        hdr.version = 1;
        hdr.flags = 1; // FLAG_SORTED
        hdr.entry_count = uint32_t(table.size());
        hdr.entry_capacity = uint32_t(table.size());
        hdr.entries_start = entriesStart;
        hdr.data_count = uint32_t(data.size());
        hdr.data_capacity = uint32_t(data.size());
        hdr.data_start = dataStart;
        hdr.vendor_id = UINT64_MAX; // CAMERA_METADATA_INVALID_VENDOR_ID
        std::memcpy(out.data(), &hdr, sizeof(hdr));
        if (!table.empty()) {
            std::memcpy(out.data() + entriesStart, table.data(), table.size() * sizeof(CameraMetadataEntry));
        }
        if (!data.empty()) {
            std::memcpy(out.data() + dataStart, data.data(), data.size());
        }
        return out;
    }

private:
    std::vector<RawEntry> entries_;
};

// Official AOSP camera_metadata_tag_t values via <camera/NdkCameraMetadataTags.h>
std::vector<uint8_t> buildCameraCharacteristics(bool isFront) {
    MetadataBuilder b;
    b.addBytes(ACAMERA_COLOR_CORRECTION_AVAILABLE_ABERRATION_MODES, {0});
    b.addBytes(ACAMERA_CONTROL_AE_AVAILABLE_ANTIBANDING_MODES, {0, 1, 2, 3});
    b.addBytes(ACAMERA_CONTROL_AE_AVAILABLE_MODES, {0, 1});
    b.addInt32(ACAMERA_CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES, {15, 30, 30, 30});
    b.addInt32(ACAMERA_CONTROL_AE_COMPENSATION_RANGE, {-6, 6});
    b.addRational(ACAMERA_CONTROL_AE_COMPENSATION_STEP, 1, 2);
    b.addBytes(ACAMERA_CONTROL_AE_LOCK_AVAILABLE, {1});
    b.addBytes(ACAMERA_CONTROL_AF_AVAILABLE_MODES, {0, 1, 4});
    b.addBytes(ACAMERA_CONTROL_AVAILABLE_EFFECTS, {0});
    b.addBytes(ACAMERA_CONTROL_AVAILABLE_MODES, {0, 1});
    b.addBytes(ACAMERA_CONTROL_AVAILABLE_SCENE_MODES, {0});
    b.addBytes(ACAMERA_CONTROL_AVAILABLE_VIDEO_STABILIZATION_MODES, {0});
    b.addBytes(ACAMERA_CONTROL_AWB_AVAILABLE_MODES, {0, 1});
    b.addBytes(ACAMERA_CONTROL_AWB_LOCK_AVAILABLE, {1});
    b.addInt32(ACAMERA_CONTROL_MAX_REGIONS, {1, 0, 1});
    b.addBytes(ACAMERA_DISTORTION_CORRECTION_AVAILABLE_MODES, {0});
    b.addBytes(ACAMERA_FLASH_INFO_AVAILABLE, {uint8_t(isFront ? 0 : 1)});
    b.addBytes(ACAMERA_INFO_SUPPORTED_HARDWARE_LEVEL, {0}); // LIMITED
    b.addInt32(ACAMERA_JPEG_AVAILABLE_THUMBNAIL_SIZES, {0, 0, 320, 240});
    b.addInt32(0x00070008, {4 * 1024 * 1024}); // ANDROID_JPEG_MAX_SIZE
    b.addBytes(ACAMERA_LENS_FACING, {uint8_t(isFront ? 0 : 1)}); // 0=FRONT, 1=BACK
    b.addFloat(ACAMERA_LENS_INFO_AVAILABLE_APERTURES, {isFront ? 2.0f : 1.8f});
    b.addFloat(ACAMERA_LENS_INFO_AVAILABLE_FOCAL_LENGTHS, {isFront ? 3.2f : 5.4f});
    b.addBytes(ACAMERA_LENS_INFO_AVAILABLE_OPTICAL_STABILIZATION, {0});
    b.addFloat(ACAMERA_LENS_INFO_HYPERFOCAL_DISTANCE, {0.5f});
    b.addFloat(ACAMERA_LENS_INFO_MINIMUM_FOCUS_DISTANCE, {isFront ? 0.0f : 10.0f});
    b.addBytes(ACAMERA_NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES, {0, 1});
    b.addBytes(ACAMERA_REQUEST_AVAILABLE_CAPABILITIES, {0}); // BACKWARD_COMPATIBLE
    b.addInt32(0x000c0008, {0}); // ANDROID_REQUEST_MAX_NUM_INPUT_STREAMS
    b.addInt32(ACAMERA_REQUEST_MAX_NUM_OUTPUT_STREAMS, {0, 2, 1});
    b.addInt32(ACAMERA_REQUEST_PARTIAL_RESULT_COUNT, {1});
    b.addBytes(ACAMERA_REQUEST_PIPELINE_MAX_DEPTH, {4});
    b.addInt32(ACAMERA_REQUEST_AVAILABLE_REQUEST_KEYS, {
        ACAMERA_CONTROL_AE_MODE,
        ACAMERA_CONTROL_AE_TARGET_FPS_RANGE,
        ACAMERA_CONTROL_AF_MODE,
        ACAMERA_CONTROL_AWB_MODE,
        ACAMERA_CONTROL_CAPTURE_INTENT,
        ACAMERA_CONTROL_MODE,
    });
    b.addInt32(ACAMERA_REQUEST_AVAILABLE_RESULT_KEYS, {
        ACAMERA_CONTROL_AE_MODE,
        ACAMERA_CONTROL_AE_STATE,
        ACAMERA_CONTROL_AF_MODE,
        ACAMERA_CONTROL_AF_STATE,
        ACAMERA_CONTROL_AWB_MODE,
        ACAMERA_CONTROL_AWB_STATE,
        ACAMERA_CONTROL_MODE,
        ACAMERA_SENSOR_TIMESTAMP,
    });
    b.addFloat(ACAMERA_SCALER_AVAILABLE_MAX_DIGITAL_ZOOM, {4.0f});
    // Formats: 34=IMPLEMENTATION_DEFINED, 35=YUV_420_888, 33=BLOB(JPEG), 0=OUTPUT
    static const int32_t kSizes[][2] = {
        {1280, 720}, {640, 480}, {480, 360}, {352, 288}, {320, 240}, {176, 144}
    };
    std::vector<int32_t> streamCfgs;
    std::vector<int64_t> minDurs;
    std::vector<int64_t> stallDurs;
    for (int32_t fmt : {34, 35, 33}) {
        for (const auto& sz : kSizes) {
            streamCfgs.insert(streamCfgs.end(), {fmt, sz[0], sz[1], 0});
            minDurs.insert(minDurs.end(), {int64_t(fmt), int64_t(sz[0]), int64_t(sz[1]), 33333333LL});
            stallDurs.insert(stallDurs.end(), {int64_t(fmt), int64_t(sz[0]), int64_t(sz[1]), fmt == 33 ? 50000000LL : 0LL});
        }
    }
    b.addInt32(ACAMERA_SCALER_AVAILABLE_STREAM_CONFIGURATIONS, streamCfgs);
    b.addInt64(ACAMERA_SCALER_AVAILABLE_MIN_FRAME_DURATIONS, minDurs);
    b.addInt64(ACAMERA_SCALER_AVAILABLE_STALL_DURATIONS, stallDurs);
    b.addBytes(ACAMERA_SCALER_CROPPING_TYPE, {0}); // CENTER_ONLY
    b.addInt32(ACAMERA_SENSOR_INFO_ACTIVE_ARRAY_SIZE, {0, 0, 1280, 720});
    b.addInt64(ACAMERA_SENSOR_INFO_EXPOSURE_TIME_RANGE, {100000LL, 100000000LL});
    b.addInt64(ACAMERA_SENSOR_INFO_MAX_FRAME_DURATION, {100000000LL});
    b.addFloat(ACAMERA_SENSOR_INFO_PHYSICAL_SIZE, {4.8f, 3.6f});
    b.addInt32(ACAMERA_SENSOR_INFO_PIXEL_ARRAY_SIZE, {1280, 720});
    b.addInt32(ACAMERA_SENSOR_INFO_SENSITIVITY_RANGE, {100, 1600});
    b.addBytes(ACAMERA_SENSOR_INFO_TIMESTAMP_SOURCE, {0}); // UNKNOWN
    b.addInt32(ACAMERA_SENSOR_MAX_ANALOG_SENSITIVITY, {800});
    b.addInt32(ACAMERA_SENSOR_ORIENTATION, {isFront ? 270 : 90});
    b.addBytes(ACAMERA_STATISTICS_INFO_AVAILABLE_FACE_DETECT_MODES, {0});
    b.addInt32(ACAMERA_STATISTICS_INFO_MAX_FACE_COUNT, {0});
    b.addInt32(ACAMERA_SYNC_MAX_LATENCY, {-1}); // UNKNOWN
    return b.build();
}

void writeOk(AParcel* out) {
    AParcel_writeInt32(out, EX_NONE);
}

void writeServiceError(AParcel* out, int32_t err) {
    AParcel_writeInt32(out, EX_SERVICE_SPECIFIC);
    AParcel_writeString(out, "unsupported", 11);
    AParcel_writeInt32(out, err);
}

void writeCameraMetadataParcelable(AParcel* out, const std::vector<uint8_t>& blob) {
    AParcel_writeInt32(out, 1); // non-null parcelable
    int32_t start = AParcel_getDataPosition(out);
    AParcel_writeInt32(out, 0); // size placeholder
    AParcel_writeByteArray(out, reinterpret_cast<const int8_t*>(blob.data()), int32_t(blob.size()));
    int32_t end = AParcel_getDataPosition(out);
    AParcel_setDataPosition(out, start);
    AParcel_writeInt32(out, end - start);
    AParcel_setDataPosition(out, end);
}

void writeEmptyNativeHandle(AParcel* out) {
    AParcel_writeInt32(out, 1); // non-null parcelable
    int32_t start = AParcel_getDataPosition(out);
    AParcel_writeInt32(out, 0);
    AParcel_writeInt32(out, 0); // fds[] empty
    AParcel_writeInt32(out, 0); // ints[] empty
    int32_t end = AParcel_getDataPosition(out);
    AParcel_setDataPosition(out, start);
    AParcel_writeInt32(out, end - start);
    AParcel_setDataPosition(out, end);
}

void writeEmptyMQDescriptor(AParcel* out) {
    AParcel_writeInt32(out, 1); // non-null parcelable
    int32_t start = AParcel_getDataPosition(out);
    AParcel_writeInt32(out, 0);
    AParcel_writeInt32(out, 0); // grantors[] empty
    writeEmptyNativeHandle(out); // handle
    AParcel_writeInt32(out, 0); // quantum = 0 (inline metadata fallback)
    AParcel_writeInt32(out, 0); // flags = 0
    int32_t end = AParcel_getDataPosition(out);
    AParcel_setDataPosition(out, start);
    AParcel_writeInt32(out, end - start);
    AParcel_setDataPosition(out, end);
}

void writeStreamBufferParcelable(AParcel* out, int32_t streamId, int64_t bufferId, int32_t status) {
    AParcel_writeInt32(out, 1);
    int32_t start = AParcel_getDataPosition(out);
    AParcel_writeInt32(out, 0);
    AParcel_writeInt32(out, streamId);
    AParcel_writeInt64(out, bufferId);
    writeEmptyNativeHandle(out); // buffer (already known by bufferId)
    AParcel_writeInt32(out, status); // 0 = OK
    writeEmptyNativeHandle(out); // acquireFence
    writeEmptyNativeHandle(out); // releaseFence
    int32_t end = AParcel_getDataPosition(out);
    AParcel_setDataPosition(out, start);
    AParcel_writeInt32(out, end - start);
    AParcel_setDataPosition(out, end);
}

void skipParcelable(const AParcel* in) {
    int32_t nonNull = 0;
    if (AParcel_readInt32(in, &nonNull) != STATUS_OK || nonNull == 0) return;
    int32_t start = AParcel_getDataPosition(in);
    int32_t size = 0;
    if (AParcel_readInt32(in, &size) != STATUS_OK || size < 4) return;
    AParcel_setDataPosition(in, start + size);
}

// Read NativeHandle parcelable; returns first FD (caller must close) or -1, and closes any extras.
int readNativeHandleFirstFd(const AParcel* in, bool closeAll) {
    int32_t nonNull = 0;
    if (AParcel_readInt32(in, &nonNull) != STATUS_OK || nonNull == 0) return -1;
    int32_t start = AParcel_getDataPosition(in);
    int32_t size = 0;
    if (AParcel_readInt32(in, &size) != STATUS_OK || size < 4) return -1;
    int32_t fdCount = 0;
    int firstFd = -1;
    if (AParcel_readInt32(in, &fdCount) == STATUS_OK && fdCount > 0 && fdCount < 64) {
        for (int32_t i = 0; i < fdCount; ++i) {
            // The NDK reader consumes the presence marker as part of each PFD.
            int fd = -1;
            if (AParcel_readParcelFileDescriptor(in, &fd) != STATUS_OK) break;
            if (fd < 0) continue;
            if (!closeAll && firstFd < 0) firstFd = fd;
            else close(fd);
        }
    }
    AParcel_setDataPosition(in, start + size);
    return firstFd;
}

int64_t monotonicNowNs() {
    struct timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return int64_t(ts.tv_sec) * 1000000000LL + int64_t(ts.tv_nsec);
}

// Paint a clean animated color-bar frame into a linear CPU-writable DMA-BUF if mappable.
bool paintFrameToDmabuf(int fd, int32_t width, int32_t height, int32_t format,
                        int32_t frameNumber, bool isFront) {
    if (fd < 0 || width <= 0 || height <= 0) return false;
    struct stat st{};
    if (fstat(fd, &st) != 0 || st.st_size <= 0) return false;
    size_t mapSize = size_t(st.st_size);
    void* ptr = mmap(nullptr, mapSize, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (ptr == MAP_FAILED) return false;

    struct dma_buf_sync syncStart{DMA_BUF_SYNC_START | DMA_BUF_SYNC_WRITE};
    if (ioctl(fd, DMA_BUF_IOCTL_SYNC, &syncStart) < 0) {
        munmap(ptr, mapSize);
        return false;
    }
    bool painted = false;

    auto* dst = static_cast<uint8_t*>(ptr);
    if (format == 1) { // RGBA_8888
        size_t rowBytes = size_t(width) * 4;
        size_t need = rowBytes * size_t(height);
        if (mapSize >= need) {
            static const uint8_t kBars[8][3] = {
                {235, 235, 235}, {235, 235, 16}, {16, 235, 235}, {16, 235, 16},
                {235, 16, 235},  {235, 16, 16},  {16, 16, 235},  {24, 28, 36},
            };
            painted = true;
            int barShift = (frameNumber * 4) % width;
            for (int y = 0; y < height; ++y) {
                uint8_t* row = dst + size_t(y) * rowBytes;
                bool isScan = (y >= (frameNumber * 6) % height) && (y < ((frameNumber * 6) % height) + 6);
                for (int x = 0; x < width; ++x) {
                    int idx = (((x + barShift) * 8) / width) & 7;
                    if (isFront) idx = 7 - idx;
                    uint8_t r = isScan ? 255 : kBars[idx][0];
                    uint8_t g = isScan ? 255 : kBars[idx][1];
                    uint8_t b = isScan ? 255 : kBars[idx][2];
                    row[x * 4 + 0] = r;
                    row[x * 4 + 1] = g;
                    row[x * 4 + 2] = b;
                    row[x * 4 + 3] = 255;
                }
            }
        }
    } else if (format == 35 || format == 17) { // YCBCR_420_888 / NV21
        size_t ySize = size_t(width) * size_t(height);
        size_t uvSize = ySize / 2;
        if (mapSize >= ySize + uvSize) {
            static const uint8_t kY[8] = {235, 210, 170, 145, 106, 81, 41, 20};
            painted = true;
            int barShift = (frameNumber * 4) % width;
            for (int y = 0; y < height; ++y) {
                uint8_t* row = dst + size_t(y) * size_t(width);
                for (int x = 0; x < width; ++x) {
                    int idx = (((x + barShift) * 8) / width) & 7;
                    if (isFront) idx = 7 - idx;
                    row[x] = kY[idx];
                }
            }
            std::memset(dst + ySize, 128, uvSize);
        }
    }

    struct dma_buf_sync syncEnd{DMA_BUF_SYNC_END | DMA_BUF_SYNC_WRITE};
    const bool synced = ioctl(fd, DMA_BUF_IOCTL_SYNC, &syncEnd) == 0;
    munmap(ptr, mapSize);
    return painted && synced;
}

struct StreamInfo {
    int32_t id = 0;
    int32_t width = 640;
    int32_t height = 480;
    int32_t format = 1;
    int32_t dataSpace = 0;
};

struct DeviceCtx {
    bool isFront;
    std::vector<uint8_t> characteristics;
};

struct OutputBuffer {
    int32_t streamId;
    int64_t bufferId;
    // A missing cached handle or failed write must not be reported as a valid frame.
    int32_t status = 1;
    bool writable = false;
};

struct PendingReq {
    int32_t frameNumber = 0;
    std::vector<OutputBuffer> outBufs;
};

void sendCaptureCallback(AIBinder* cb, int32_t frameNumber, int64_t tsNs,
                         const std::vector<OutputBuffer>& outBufs);

struct SessionCtx {
    bool isFront = false;
    AIBinder* callback = nullptr;
    std::mutex mu;
    std::condition_variable cv;
    std::map<int32_t, StreamInfo> streams;
    std::map<std::pair<int32_t, int64_t>, int> bufferFds; // (streamId, bufferId) -> dup fd
    std::deque<PendingReq> queue;
    std::thread worker;
    bool stopWorker = false;
    std::atomic<bool> closed{false};

    void startWorker() {
        worker = std::thread([this]() {
            while (true) {
                PendingReq pr;
                AIBinder* cbRef = nullptr;
                {
                    std::unique_lock<std::mutex> lk(mu);
                    cv.wait(lk, [this]() { return stopWorker || !queue.empty(); });
                    if (stopWorker && queue.empty()) break;
                    pr = std::move(queue.front());
                    queue.pop_front();
                    if (!closed.load()) {
                        for (auto& ob : pr.outBufs) {
                            auto sit = streams.find(ob.streamId);
                            auto fit = bufferFds.find({ob.streamId, ob.bufferId});
                            if (ob.writable && sit != streams.end() && fit != bufferFds.end()) {
                                ob.status = paintFrameToDmabuf(fit->second, sit->second.width, sit->second.height,
                                                   sit->second.format, pr.frameNumber, isFront) ? 0 : 1;
                            }
                        }
                        if (callback) {
                            cbRef = callback;
                            AIBinder_incStrong(cbRef);
                        }
                    }
                }
                if (cbRef) {
                    usleep(33000); // smooth 30fps ordered delivery
                    sendCaptureCallback(cbRef, pr.frameNumber, monotonicNowNs(), pr.outBufs);
                    AIBinder_decStrong(cbRef);
                }
            }
        });
    }

    void shutdown() {
        closed.store(true);
        {
            std::lock_guard<std::mutex> lk(mu);
            stopWorker = true;
            queue.clear();
        }
        cv.notify_all();
        if (worker.joinable()) worker.join();
        std::lock_guard<std::mutex> lk(mu);
        for (auto& kv : bufferFds) {
            if (kv.second >= 0) close(kv.second);
        }
        bufferFds.clear();
    }

    ~SessionCtx() {
        shutdown();
        if (callback) {
            AIBinder_decStrong(callback);
            callback = nullptr;
        }
    }
};

AIBinder_Class* gCallbackClass = nullptr;
AIBinder_Class* gSessionClass = nullptr;
AIBinder_Class* gDeviceClass = nullptr;
AIBinder_Class* gProviderClass = nullptr;

std::vector<uint8_t> buildCaptureResultMetadata(int64_t timestampNs) {
    MetadataBuilder b;
    b.addBytes(ACAMERA_CONTROL_AE_MODE, {1});
    b.addBytes(ACAMERA_CONTROL_AE_STATE, {2}); // CONVERGED
    b.addBytes(ACAMERA_CONTROL_AF_MODE, {1});
    b.addBytes(ACAMERA_CONTROL_AF_STATE, {2}); // PASSIVE_FOCUSED
    b.addBytes(ACAMERA_CONTROL_AWB_MODE, {1});
    b.addBytes(ACAMERA_CONTROL_AWB_STATE, {2}); // CONVERGED
    b.addBytes(ACAMERA_CONTROL_MODE, {1});
    b.addInt64(ACAMERA_SENSOR_TIMESTAMP, {timestampNs});
    return b.build();
}

#define KLOG(fmt, ...) __android_log_print(ANDROID_LOG_INFO, "kiloray-camera", fmt, ##__VA_ARGS__)

void sendCaptureCallback(AIBinder* cb, int32_t frameNumber, int64_t tsNs,
                         const std::vector<OutputBuffer>& outBufs) {
    if (!cb) return;
    // 1. ICameraDeviceCallback::notify([NotifyMsg{SHUTTER}]) -> tx 1
    {
        AParcel* in = nullptr;
        AParcel* out = nullptr;
        binder_status_t pst = AIBinder_prepareTransaction(cb, &in);
        if (pst == STATUS_OK) {
            AParcel_writeInt32(in, 1); // NotifyMsg[1]
            AParcel_writeInt32(in, 1); // non-null union
            AParcel_writeInt32(in, 1); // tag = 1 (shutter)
            AParcel_writeInt32(in, 1); // non-null ShutterMsg parcelable
            int32_t sStart = AParcel_getDataPosition(in);
            AParcel_writeInt32(in, 0);
            AParcel_writeInt32(in, frameNumber);
            AParcel_writeInt64(in, tsNs);
            AParcel_writeInt64(in, tsNs); // readoutTimestamp
            int32_t sEnd = AParcel_getDataPosition(in);
            AParcel_setDataPosition(in, sStart);
            AParcel_writeInt32(in, sEnd - sStart);
            AParcel_setDataPosition(in, sEnd);
            binder_status_t st = AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 0, &in, &out, 0);
            int32_t ex = -999;
            if (out) { AParcel_readInt32(out, &ex); AParcel_delete(out); }
            if (frameNumber < 3) KLOG("notify frame=%d st=%d ex=%d", frameNumber, st, ex);
        } else if (frameNumber < 3) {
            KLOG("notify prepare failed pst=%d", pst);
        }
    }
    // 2. ICameraDeviceCallback::processCaptureResult([CaptureResult]) -> tx 2
    {
        AParcel* in = nullptr;
        AParcel* out = nullptr;
        binder_status_t pst = AIBinder_prepareTransaction(cb, &in);
        if (pst == STATUS_OK) {
            AParcel_writeInt32(in, 1); // CaptureResult[1]
            AParcel_writeInt32(in, 1); // non-null CaptureResult
            int32_t rStart = AParcel_getDataPosition(in);
            AParcel_writeInt32(in, 0);
            AParcel_writeInt32(in, frameNumber);
            AParcel_writeInt64(in, 0); // fmqResultSize = 0 (inline)
            writeCameraMetadataParcelable(in, buildCaptureResultMetadata(tsNs));
            AParcel_writeInt32(in, int32_t(outBufs.size()));
            for (const auto& ob : outBufs) {
                writeStreamBufferParcelable(in, ob.streamId, ob.bufferId, ob.status);
            }
            writeStreamBufferParcelable(in, -1, 0, 0); // inputBuffer (none)
            AParcel_writeInt32(in, 1); // partialResult = 1
            AParcel_writeInt32(in, 0); // physicalCameraMetadata[] empty
            int32_t rEnd = AParcel_getDataPosition(in);
            AParcel_setDataPosition(in, rStart);
            AParcel_writeInt32(in, rEnd - rStart);
            AParcel_setDataPosition(in, rEnd);
            binder_status_t st = AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 1, &in, &out, 0);
            int32_t ex = -999;
            if (out) { AParcel_readInt32(out, &ex); AParcel_delete(out); }
            if (frameNumber < 3) KLOG("result frame=%d bufs=%zu st=%d ex=%d", frameNumber, outBufs.size(), st, ex);
        } else if (frameNumber < 3) {
            KLOG("result prepare failed pst=%d", pst);
        }
    }
}

binder_status_t onSessionTransact(AIBinder* binder, transaction_code_t code,
                                  const AParcel* in, AParcel* out) {
    auto* ctx = static_cast<SessionCtx*>(AIBinder_getUserData(binder));
    if (code == kTxGetVersion) {
        writeOk(out);
        AParcel_writeInt32(out, kSessionVersion);
        return STATUS_OK;
    }
    if (code == kTxGetHash) {
        writeOk(out);
        AParcel_writeString(out, kSessionHash, int32_t(std::strlen(kSessionHash)));
        return STATUS_OK;
    }
    switch (code) {
        case FIRST_CALL_TRANSACTION + 0: { // close
            ctx->shutdown();
            writeOk(out);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 1: { // configureStreams
            std::vector<StreamInfo> configured;
            int32_t cfgNonNull = 0;
            if (AParcel_readInt32(in, &cfgNonNull) == STATUS_OK && cfgNonNull != 0) {
                int32_t cfgStart = AParcel_getDataPosition(in);
                int32_t cfgSize = 0;
                AParcel_readInt32(in, &cfgSize);
                int32_t streamCount = 0;
                if (AParcel_readInt32(in, &streamCount) == STATUS_OK && streamCount > 0 && streamCount < 16) {
                    for (int32_t i = 0; i < streamCount; ++i) {
                        int32_t sNonNull = 0;
                        if (AParcel_readInt32(in, &sNonNull) != STATUS_OK || sNonNull == 0) continue;
                        int32_t sStart = AParcel_getDataPosition(in);
                        int32_t sSize = 0;
                        AParcel_readInt32(in, &sSize);
                        StreamInfo info{};
                        int32_t streamType = 0, rotation = 0;
                        int64_t usage = 0;
                        AParcel_readInt32(in, &info.id);
                        AParcel_readInt32(in, &streamType);
                        AParcel_readInt32(in, &info.width);
                        AParcel_readInt32(in, &info.height);
                        AParcel_readInt32(in, &info.format);
                        AParcel_readInt64(in, &usage);
                        AParcel_readInt32(in, &info.dataSpace);
                        AParcel_readInt32(in, &rotation);
                        if (info.format == 34) info.format = 1; // IMPLEMENTATION_DEFINED -> RGBA_8888
                        configured.push_back(info);
                        if (sSize >= 4) AParcel_setDataPosition(in, sStart + sSize);
                    }
                }
                if (cfgSize >= 4) AParcel_setDataPosition(in, cfgStart + cfgSize);
            }
            {
                std::lock_guard<std::mutex> lk(ctx->mu);
                ctx->streams.clear();
                for (auto& kv : ctx->bufferFds) {
                    if (kv.second >= 0) close(kv.second);
                }
                ctx->bufferFds.clear();
                for (const auto& s : configured) ctx->streams[s.id] = s;
            }
            writeOk(out);
            AParcel_writeInt32(out, int32_t(configured.size()));
            for (const auto& s : configured) {
                AParcel_writeInt32(out, 1); // non-null HalStream
                int32_t hStart = AParcel_getDataPosition(out);
                AParcel_writeInt32(out, 0);
                AParcel_writeInt32(out, s.id);
                AParcel_writeInt32(out, s.format); // overrideFormat
                AParcel_writeInt64(out, 0x30LL);   // producerUsage = CPU_WRITE_OFTEN
                AParcel_writeInt64(out, 0LL);      // consumerUsage
                AParcel_writeInt32(out, 4);        // maxBuffers
                AParcel_writeInt32(out, s.dataSpace); // overrideDataSpace
                AParcel_writeString(out, "", 0);   // physicalCameraId
                AParcel_writeBool(out, false);     // supportOffline
                int32_t hEnd = AParcel_getDataPosition(out);
                AParcel_setDataPosition(out, hStart);
                AParcel_writeInt32(out, hEnd - hStart);
                AParcel_setDataPosition(out, hEnd);
            }
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 2: { // constructDefaultRequestSettings
            writeOk(out);
            MetadataBuilder b;
            b.addBytes(ACAMERA_CONTROL_AE_MODE, {1}); // ON
            b.addInt32(ACAMERA_CONTROL_AE_TARGET_FPS_RANGE, {15, 30});
            b.addBytes(ACAMERA_CONTROL_AF_MODE, {1}); // AUTO
            b.addBytes(ACAMERA_CONTROL_AWB_MODE, {1}); // AUTO
            b.addBytes(ACAMERA_CONTROL_CAPTURE_INTENT, {1}); // PREVIEW
            b.addBytes(ACAMERA_CONTROL_MODE, {1}); // AUTO
            writeCameraMetadataParcelable(out, b.build());
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 3: // flush
        case FIRST_CALL_TRANSACTION + 8: // signalStreamFlush
        case FIRST_CALL_TRANSACTION + 10: // repeatingRequestEnd
            writeOk(out);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 4: // getCaptureRequestMetadataQueue
        case FIRST_CALL_TRANSACTION + 5: // getCaptureResultMetadataQueue
            writeOk(out);
            writeEmptyMQDescriptor(out);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 6: // isReconfigurationRequired
            writeOk(out);
            AParcel_writeBool(out, false);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 7: { // processCaptureRequest
            std::vector<PendingReq> pending;
            int32_t reqCount = 0;
            if (AParcel_readInt32(in, &reqCount) == STATUS_OK && reqCount > 0 && reqCount < 32) {
                for (int32_t i = 0; i < reqCount; ++i) {
                    int32_t rNonNull = 0;
                    if (AParcel_readInt32(in, &rNonNull) != STATUS_OK || rNonNull == 0) continue;
                    int32_t rStart = AParcel_getDataPosition(in);
                    int32_t rSize = 0;
                    AParcel_readInt32(in, &rSize);
                    PendingReq pr{};
                    int64_t fmqSettingsSize = 0;
                    AParcel_readInt32(in, &pr.frameNumber);
                    AParcel_readInt64(in, &fmqSettingsSize);
                    skipParcelable(in); // settings
                    skipParcelable(in); // inputBuffer
                    int32_t inputWidth = 0, inputHeight = 0;
                    AParcel_readInt32(in, &inputWidth);
                    AParcel_readInt32(in, &inputHeight);
                    int32_t obCount = 0;
                    if (AParcel_readInt32(in, &obCount) == STATUS_OK && obCount > 0 && obCount < 16) {
                        for (int32_t j = 0; j < obCount; ++j) {
                            int32_t bNonNull = 0;
                            if (AParcel_readInt32(in, &bNonNull) != STATUS_OK || bNonNull == 0) continue;
                            int32_t bStart = AParcel_getDataPosition(in);
                            int32_t bSize = 0;
                            AParcel_readInt32(in, &bSize);
                            int32_t streamId = -1;
                            int64_t bufferId = 0;
                            AParcel_readInt32(in, &streamId);
                            AParcel_readInt64(in, &bufferId);
                            int fd = readNativeHandleFirstFd(in, false);
                            int32_t bStatus = 0;
                            AParcel_readInt32(in, &bStatus);
                            int fence = readNativeHandleFirstFd(in, false);
                            bool writable = bStatus == 0;
                            if (fence >= 0) {
                                pollfd waiting{fence, POLLIN, 0};
                                writable = writable && poll(&waiting, 1, 500) == 1 &&
                                           (waiting.revents & POLLIN) && !(waiting.revents & POLLERR);
                                close(fence);
                            }
                            readNativeHandleFirstFd(in, true); // releaseFence
                            if (bSize >= 4) AParcel_setDataPosition(in, bStart + bSize);

                            if (fd >= 0) {
                                std::lock_guard<std::mutex> lk(ctx->mu);
                                auto key = std::make_pair(streamId, bufferId);
                                auto it = ctx->bufferFds.find(key);
                                if (it != ctx->bufferFds.end() && it->second >= 0) close(it->second);
                                ctx->bufferFds[key] = fd;
                            }
                            pr.outBufs.push_back({streamId, bufferId, 1, writable});
                        }
                    }
                    if (rSize >= 4) AParcel_setDataPosition(in, rStart + rSize);
                    pending.push_back(std::move(pr));
                }
            }
            // Also read cachesToRemove[] and close evicted FDs
            int32_t rmCount = 0;
            if (AParcel_readInt32(in, &rmCount) == STATUS_OK && rmCount > 0 && rmCount < 128) {
                std::lock_guard<std::mutex> lk(ctx->mu);
                for (int32_t i = 0; i < rmCount; ++i) {
                    int32_t cNonNull = 0;
                    if (AParcel_readInt32(in, &cNonNull) != STATUS_OK || cNonNull == 0) continue;
                    int32_t cStart = AParcel_getDataPosition(in);
                    int32_t cSize = 0;
                    AParcel_readInt32(in, &cSize);
                    int32_t sid = -1;
                    int64_t bid = 0;
                    AParcel_readInt32(in, &sid);
                    AParcel_readInt64(in, &bid);
                    auto it = ctx->bufferFds.find({sid, bid});
                    if (it != ctx->bufferFds.end()) {
                        if (it->second >= 0) close(it->second);
                        ctx->bufferFds.erase(it);
                    }
                    if (cSize >= 4) AParcel_setDataPosition(in, cStart + cSize);
                }
            }

            // Enqueue frames for strictly ordered single-thread 30fps delivery
            int32_t processedCount = int32_t(pending.size());
            if (!pending.empty()) {
                {
                    std::lock_guard<std::mutex> lk(ctx->mu);
                    for (auto& pr : pending) {
                        ctx->queue.push_back(std::move(pr));
                    }
                }
                ctx->cv.notify_one();
            }

            writeOk(out);
            AParcel_writeInt32(out, processedCount);
            return STATUS_OK;
        }
        default:
            writeServiceError(out, 2);
            return STATUS_OK;
    }
}

binder_status_t onDeviceTransact(AIBinder* binder, transaction_code_t code,
                                 const AParcel* in, AParcel* out) {
    auto* ctx = static_cast<DeviceCtx*>(AIBinder_getUserData(binder));
    if (code == kTxGetVersion) {
        writeOk(out);
        AParcel_writeInt32(out, kDeviceVersion);
        return STATUS_OK;
    }
    if (code == kTxGetHash) {
        writeOk(out);
        AParcel_writeString(out, kDeviceHash, int32_t(std::strlen(kDeviceHash)));
        return STATUS_OK;
    }
    switch (code) {
        case FIRST_CALL_TRANSACTION + 0: // getCameraCharacteristics
            writeOk(out);
            writeCameraMetadataParcelable(out, ctx->characteristics);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 1: // getPhysicalCameraCharacteristics
            writeServiceError(out, 1); // ILLEGAL_ARGUMENT
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 2: { // getResourceCost
            writeOk(out);
            AParcel_writeInt32(out, 1);
            int32_t start = AParcel_getDataPosition(out);
            AParcel_writeInt32(out, 0);
            AParcel_writeInt32(out, 100); // resourceCost
            AParcel_writeInt32(out, 0);   // conflictingDevices[] empty
            int32_t end = AParcel_getDataPosition(out);
            AParcel_setDataPosition(out, start);
            AParcel_writeInt32(out, end - start);
            AParcel_setDataPosition(out, end);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 3: // isStreamCombinationSupported
            writeOk(out);
            AParcel_writeBool(out, true);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 4: { // open(in ICameraDeviceCallback callback)
            AIBinder* cb = nullptr;
            if (AParcel_readStrongBinder(in, &cb) == STATUS_OK && cb != nullptr) {
                AIBinder_associateClass(cb, gCallbackClass);
            }
            auto* sctx = new SessionCtx();
            sctx->isFront = ctx->isFront;
            sctx->callback = cb; // owns strong ref from readStrongBinder
            sctx->startWorker();
            AIBinder* session = AIBinder_new(gSessionClass, sctx);
            writeOk(out);
            AParcel_writeStrongBinder(out, session);
            AIBinder_decStrong(session);
            return STATUS_OK;
        }
        default:
            writeServiceError(out, 2); // OPERATION_NOT_SUPPORTED
            return STATUS_OK;
    }
}

binder_status_t onProviderTransact(AIBinder* /*binder*/, transaction_code_t code,
                                   const AParcel* in, AParcel* out) {
    if (code == kTxGetVersion) {
        writeOk(out);
        AParcel_writeInt32(out, kProviderVersion);
        return STATUS_OK;
    }
    if (code == kTxGetHash) {
        writeOk(out);
        AParcel_writeString(out, kProviderHash, int32_t(std::strlen(kProviderHash)));
        return STATUS_OK;
    }
    switch (code) {
        case FIRST_CALL_TRANSACTION + 0: // setCallback
        case FIRST_CALL_TRANSACTION + 4: // notifyDeviceStateChange
            writeOk(out);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 1: // getVendorTags
        case FIRST_CALL_TRANSACTION + 5: // getConcurrentCameraIds
            writeOk(out);
            AParcel_writeInt32(out, 0);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 2: { // getCameraIdList
            writeOk(out);
            AParcel_writeInt32(out, 2);
            const char* back = "device@1.1/internal/0";
            const char* front = "device@1.1/internal/1";
            AParcel_writeString(out, back, int32_t(std::strlen(back)));
            AParcel_writeString(out, front, int32_t(std::strlen(front)));
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 3: { // getCameraDeviceInterface
            std::string name;
            auto alloc = [](void* data, int32_t len, char** buf) -> bool {
                if (len < 0) return false;
                auto* s = static_cast<std::string*>(data);
                s->resize(size_t(len));
                *buf = s->data();
                return true;
            };
            if (AParcel_readString(in, &name, alloc) != STATUS_OK) {
                writeServiceError(out, 1);
                return STATUS_OK;
            }
            if (!name.empty() && name.back() == '\0') name.pop_back();
            bool isFront = (name == "device@1.1/internal/1");
            bool isBack = (name == "device@1.1/internal/0");
            if (!isFront && !isBack) {
                writeServiceError(out, 1); // ILLEGAL_ARGUMENT
                return STATUS_OK;
            }
            auto* dctx = new DeviceCtx{isFront, buildCameraCharacteristics(isFront)};
            AIBinder* dev = AIBinder_new(gDeviceClass, dctx);
            writeOk(out);
            AParcel_writeStrongBinder(out, dev);
            AIBinder_decStrong(dev);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 6: // isConcurrentStreamCombinationSupported
            writeOk(out);
            AParcel_writeBool(out, false);
            return STATUS_OK;
        default:
            writeServiceError(out, 2);
            return STATUS_OK;
    }
}

} // namespace

int main() {
    void* lib = dlopen("libbinder_ndk.so", RTLD_NOW | RTLD_GLOBAL);
    if (!lib) {
        std::fprintf(stderr, "kiloray-camera-service: dlopen libbinder_ndk.so failed: %s\n", dlerror());
        return 1;
    }
    using SetMaxFn = bool (*)(uint32_t);
    using VoidFn = void (*)();
    using AddSvcFn = binder_status_t (*)(AIBinder*, const char*);
    auto setMax = reinterpret_cast<SetMaxFn>(dlsym(lib, "ABinderProcess_setThreadPoolMaxThreadCount"));
    auto startPool = reinterpret_cast<VoidFn>(dlsym(lib, "ABinderProcess_startThreadPool"));
    auto joinPool = reinterpret_cast<VoidFn>(dlsym(lib, "ABinderProcess_joinThreadPool"));
    auto addSvc = reinterpret_cast<AddSvcFn>(dlsym(lib, "AServiceManager_addService"));
    if (!setMax || !startPool || !joinPool || !addSvc) {
        std::fprintf(stderr, "kiloray-camera-service: missing libbinder_ndk symbols\n");
        return 1;
    }
    setMax(4);
    startPool();

    gCallbackClass = AIBinder_Class_define(
        kCallbackDesc,
        [](void* args) { return args; },
        [](void* /*data*/) {},
        [](AIBinder*, transaction_code_t, const AParcel*, AParcel*) -> binder_status_t {
            return STATUS_UNKNOWN_TRANSACTION;
        });
    gSessionClass = AIBinder_Class_define(
        kSessionDesc,
        [](void* args) { return args; },
        [](void* data) { delete static_cast<SessionCtx*>(data); },
        onSessionTransact);
    gDeviceClass = AIBinder_Class_define(
        kDeviceDesc,
        [](void* args) { return args; },
        [](void* data) { delete static_cast<DeviceCtx*>(data); },
        onDeviceTransact);
    gProviderClass = AIBinder_Class_define(
        kProviderDesc,
        [](void* args) { return args; },
        [](void* /*data*/) {},
        onProviderTransact);

    AIBinder* provider = AIBinder_new(gProviderClass, nullptr);
    binder_status_t st = addSvc(provider, kProviderInst);
    if (st != STATUS_OK) {
        std::fprintf(stderr, "kiloray-camera-service: addService failed (%d)\n", st);
        return 1;
    }
    joinPool();
    return 0;
}
