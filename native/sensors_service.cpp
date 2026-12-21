// SPDX-License-Identifier: Apache-2.0
// Independent virtual Sensors HAL. Framework clients receive real AIDL FMQ events.
#include <aidl/android/hardware/sensors/BnSensors.h>
#include <android/binder_manager.h>
#include <android/binder_process.h>
#include <android/binder_ibinder.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cmath>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <iomanip>
#include <linux/futex.h>
#include <map>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <sys/mman.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/un.h>
#include <thread>
#include <time.h>
#include <unistd.h>
#include <vector>

namespace sensors = aidl::android::hardware::sensors;
namespace fmq = aidl::android::hardware::common::fmq;
using sensors::Event;
using sensors::SensorInfo;
using sensors::SensorType;
using Status = ndk::ScopedAStatus;
using EventQueue = fmq::MQDescriptor<Event, fmq::SynchronizedReadWrite>;
using WakeQueue = fmq::MQDescriptor<int32_t, fmq::SynchronizedReadWrite>;

static int64_t nowNs() {
    timespec value{};
    clock_gettime(CLOCK_BOOTTIME, &value);
    return int64_t(value.tv_sec) * 1000000000LL + value.tv_nsec;
}
static bool trustedUid(uid_t uid) { return uid == 0 || uid == 1000 || uid == 2000; }
static bool trustedCaller() { return trustedUid(AIBinder_getCallingUid()); }
static Status bad() { return Status::fromExceptionCode(EX_ILLEGAL_ARGUMENT); }
static Status denied() { return Status::fromExceptionCode(EX_SECURITY); }
static Status unsupported() { return Status::fromExceptionCode(EX_UNSUPPORTED_OPERATION); }

// The synchronized FMQ's counters are byte positions, not element indices.
// Grantor layout and acquire/release ordering follow AOSP libfmq MessageQueueBase.
class EventWriter {
    struct Mapping { void* base; size_t size; void* pointer; };
    std::vector<Mapping> maps;
    std::atomic<uint64_t>* readCounter = nullptr;
    std::atomic<uint64_t>* writeCounter = nullptr;
    std::atomic<uint32_t>* eventFlag = nullptr;
    unsigned char* ring = nullptr;
    size_t capacity = 0;

    void* map(const EventQueue& descriptor, size_t index, size_t minimum) {
        if (index >= descriptor.grantors.size()) return nullptr;
        const auto& grant = descriptor.grantors[index];
        if (grant.fdIndex < 0 || size_t(grant.fdIndex) >= descriptor.handle.fds.size() ||
            grant.offset < 0 || grant.extent < int64_t(minimum) || grant.extent > 32 * 1024 * 1024) return nullptr;
        int fd = descriptor.handle.fds[grant.fdIndex].get();
        long page = sysconf(_SC_PAGESIZE);
        off_t offset = grant.offset & ~(off_t(page) - 1);
        size_t delta = size_t(grant.offset - offset), bytes = size_t(grant.extent) + delta;
        struct stat info{};
        if (fstat(fd, &info) != 0) return nullptr;
        int64_t actualSize = info.st_size;
        if (actualSize <= 0) actualSize = ioctl(fd, _IO(0x77, 4), 0); // legacy ASHMEM_GET_SIZE
        if (actualSize <= 0 || uint64_t(grant.offset) + uint64_t(grant.extent) > uint64_t(actualSize)) return nullptr;
        void* base = mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, offset);
        if (base == MAP_FAILED) return nullptr;
        void* pointer = static_cast<unsigned char*>(base) + delta;
        maps.push_back({base, bytes, pointer});
        return pointer;
    }
public:
    ~EventWriter() { clear(); }
    void clear() {
        for (auto& item : maps) munmap(item.base, item.size);
        maps.clear(); readCounter = nullptr; writeCounter = nullptr; eventFlag = nullptr; ring = nullptr; capacity = 0;
    }
    bool initialize(const EventQueue& descriptor) {
        clear();
        if (descriptor.quantum != sizeof(Event) || descriptor.grantors.size() != 4) return false;
        readCounter = static_cast<std::atomic<uint64_t>*>(map(descriptor, 0, sizeof(uint64_t)));
        writeCounter = static_cast<std::atomic<uint64_t>*>(map(descriptor, 1, sizeof(uint64_t)));
        ring = static_cast<unsigned char*>(map(descriptor, 2, sizeof(Event)));
        eventFlag = static_cast<std::atomic<uint32_t>*>(map(descriptor, 3, sizeof(uint32_t)));
        if (!readCounter || !writeCounter || !ring || !eventFlag ||
            uintptr_t(readCounter) % alignof(std::atomic<uint64_t>) ||
            uintptr_t(writeCounter) % alignof(std::atomic<uint64_t>) ||
            uintptr_t(eventFlag) % alignof(std::atomic<uint32_t>)) { clear(); return false; }
        capacity = descriptor.grantors[2].extent;
        if (capacity % sizeof(Event)) { clear(); return false; }
        readCounter->store(0, std::memory_order_release);
        writeCounter->store(0, std::memory_order_release);
        return true;
    }
    bool write(const Event& event) {
        if (!ring) return false;
        uint64_t read = readCounter->load(std::memory_order_acquire);
        uint64_t write = writeCounter->load(std::memory_order_relaxed);
        if (write - read > capacity || capacity - (write - read) < sizeof(Event)) return false;
        size_t offset = write % capacity, first = std::min(sizeof(Event), capacity - offset);
        memcpy(ring + offset, &event, first);
        if (first < sizeof(Event)) memcpy(ring, reinterpret_cast<const unsigned char*>(&event) + first, sizeof(Event) - first);
        writeCounter->store(write + sizeof(Event), std::memory_order_release);
        eventFlag->fetch_or(uint32_t(sensors::ISensors::EVENT_QUEUE_FLAG_BITS_READ_AND_PROCESS), std::memory_order_acq_rel);
        syscall(SYS_futex, reinterpret_cast<uint32_t*>(eventFlag), FUTEX_WAKE, INT32_MAX, nullptr, nullptr, 0);
        return true;
    }
};

class KiloraySensors final : public sensors::BnSensors {
    struct Sample {
        SensorInfo info;
        std::array<float, 6> values{};
        bool active = false, sent = false;
        uint64_t generation = 1, lastGeneration = 0;
        int64_t period = 50000000, lastTime = 0;
        int dimensions = 1;
    };
    std::map<int, Sample> samples;
    std::mutex mutex;
    std::condition_variable changed;
    EventWriter queue;
    std::atomic<bool> stopping{false};
    OperationMode mode = OperationMode::NORMAL;
    std::thread producer;

    void add(int type, const char* label, const char* stringType, int dimensions, float range, bool onChange = false) {
        Sample sample;
        sample.info.sensorHandle = type;
        sample.info.type = SensorType(type);
        sample.info.name = std::string("KILORAY Virtual ") + label;
        sample.info.vendor = "KILORAY";
        sample.info.version = 1;
        sample.info.typeAsString = std::string("android.sensor.") + stringType;
        sample.info.maxRange = range;
        sample.info.resolution = 0.001f;
        sample.info.power = 0;
        sample.info.minDelayUs = onChange ? 0 : 10000;
        sample.info.maxDelayUs = 1000000;
        sample.info.flags = SensorInfo::SENSOR_FLAG_BITS_DATA_INJECTION |
            (onChange ? SensorInfo::SENSOR_FLAG_BITS_ON_CHANGE_MODE : SensorInfo::SENSOR_FLAG_BITS_CONTINUOUS_MODE);
        sample.dimensions = dimensions;
        if (type == 1 || type == 9) sample.values[2] = 9.80665f;
        if (type == 5) sample.values[0] = 300;
        if (type == 6) sample.values[0] = 1013.25f;
        if (type == 8) sample.values[0] = 5;
        if (type == 12) sample.values[0] = 50;
        if (type == 13) sample.values[0] = 24;
        samples.emplace(type, sample);
    }
    Event eventFor(const Sample& sample, int64_t time) {
        Event event;
        event.timestamp = time; event.sensorHandle = sample.info.sensorHandle; event.sensorType = sample.info.type;
        using Payload = Event::EventPayload;
        int type = int(sample.info.type);
        const auto& v = sample.values;
        if (type == 14 || type == 16) {
            Payload::Uncal uncal; uncal.x = v[0]; uncal.y = v[1]; uncal.z = v[2];
            uncal.xBias = v[3]; uncal.yBias = v[4]; uncal.zBias = v[5]; event.payload.set<Payload::Tag::uncal>(uncal);
        } else if (type == 11 || type == 15 || type == 20) {
            const float w = std::sqrt(std::max(0.f, 1.f - v[0]*v[0] - v[1]*v[1] - v[2]*v[2]));
            // AIDL convert.cpp reads a different union tag for GAME_ROTATION_VECTOR.
            if (type == 15) {
                Payload::Vec4 rotation; rotation.x = v[0]; rotation.y = v[1]; rotation.z = v[2]; rotation.w = w;
                event.payload.set<Payload::Tag::vec4>(rotation);
            } else {
                Payload::Data rotation;
                rotation.values = {v[0], v[1], v[2], w, -1.f};
                event.payload.set<Payload::Tag::data>(rotation);
            }
        } else if (type == 19) event.payload.set<Payload::Tag::stepCount>(int64_t(v[0]));
        else if (sample.dimensions == 3) {
            Payload::Vec3 vec; vec.x = v[0]; vec.y = v[1]; vec.z = v[2]; vec.status = sensors::SensorStatus::ACCURACY_HIGH;
            event.payload.set<Payload::Tag::vec3>(vec);
        } else event.payload.set<Payload::Tag::scalar>(v[0]);
        return event;
    }
    void produce() {
        std::unique_lock<std::mutex> lock(mutex);
        while (!stopping) {
            int64_t time = nowNs();
            bool active = false;
            for (auto& [type, sample] : samples) {
                if (mode != OperationMode::NORMAL || !sample.active) continue;
                active = true;
                bool onChange = (sample.info.flags & SensorInfo::SENSOR_FLAG_BITS_MASK_REPORTING_MODE) == SensorInfo::SENSOR_FLAG_BITS_ON_CHANGE_MODE;
                if ((onChange && sample.sent && sample.generation == sample.lastGeneration) ||
                    (!onChange && sample.sent && time - sample.lastTime < sample.period)) continue;
                if (queue.write(eventFor(sample, time))) {
                    sample.sent = true; sample.lastGeneration = sample.generation; sample.lastTime = time;
                }
            }
            changed.wait_for(lock, std::chrono::milliseconds(active ? 10 : 500));
        }
    }
public:
    KiloraySensors() {
        add(1,"Accelerometer","accelerometer",3,80); add(2,"Magnetic Field","magnetic_field",3,3000);
        add(3,"Orientation","orientation",3,360); add(4,"Gyroscope","gyroscope",3,40);
        add(5,"Light","light",1,1000000,true); add(6,"Pressure","pressure",1,1500);
        add(8,"Proximity","proximity",1,10,true); add(9,"Gravity","gravity",3,80);
        add(10,"Linear Acceleration","linear_acceleration",3,80); add(11,"Rotation Vector","rotation_vector",3,1);
        add(12,"Relative Humidity","relative_humidity",1,100,true); add(13,"Ambient Temperature","ambient_temperature",1,100,true);
        add(14,"Magnetic Field Uncalibrated","magnetic_field_uncalibrated",6,3000);
        add(15,"Game Rotation Vector","game_rotation_vector",3,1); add(16,"Gyroscope Uncalibrated","gyroscope_uncalibrated",6,40);
        add(19,"Step Counter","step_counter",1,100000000,true); add(20,"Geomagnetic Rotation Vector","geomagnetic_rotation_vector",3,1);
        add(36,"Hinge Angle","hinge_angle",1,360,true);
        std::ifstream saved("/data/vendor/kiloray-sensors/values.conf");
        if (saved) {
            std::string content((std::istreambuf_iterator<char>(saved)), std::istreambuf_iterator<char>());
            if (content.size() <= 8192 && control(content, false).rfind("OK ", 0) != 0)
                fprintf(stderr, "Saved sensor values are invalid; using defaults\n");
        }
        producer = std::thread([this]{ produce(); });
    }
    ~KiloraySensors() override { stopping = true; changed.notify_all(); if (producer.joinable()) producer.join(); }
    Status activate(int32_t handle, bool enabled) override {
        if (!trustedCaller()) return denied();
        std::lock_guard<std::mutex> lock(mutex);
        auto found = samples.find(handle); if (found == samples.end()) return bad();
        found->second.active = enabled; found->second.sent = false; changed.notify_all(); return Status::ok();
    }
    Status batch(int32_t handle, int64_t period, int64_t latency) override {
        if (!trustedCaller()) return denied();
        std::lock_guard<std::mutex> lock(mutex);
        auto found = samples.find(handle); if (found == samples.end() || period < 0 || latency < 0) return bad();
        found->second.period = std::clamp<int64_t>(period, 10000000LL, 1000000000LL); changed.notify_all(); return Status::ok();
    }
    Status getSensorsList(std::vector<SensorInfo>* output) override {
        std::lock_guard<std::mutex> lock(mutex); output->clear();
        for (const auto& [type, sample] : samples) output->push_back(sample.info);
        return Status::ok();
    }
    Status initialize(const EventQueue& events, const WakeQueue&, const std::shared_ptr<sensors::ISensorsCallback>& callback) override {
        if (!trustedCaller()) return denied();
        std::lock_guard<std::mutex> lock(mutex);
        if (!callback || !queue.initialize(events)) return bad();
        for (auto& [type, sample] : samples) { sample.active = false; sample.sent = false; }
        return Status::ok();
    }
    Status flush(int32_t handle) override {
        if (!trustedCaller()) return denied();
        std::lock_guard<std::mutex> lock(mutex); auto found = samples.find(handle);
        if (found == samples.end() || !found->second.active) return bad();
        Event event; event.timestamp = nowNs(); event.sensorHandle = handle; event.sensorType = SensorType::META_DATA;
        Event::EventPayload::MetaData metadata; metadata.what = Event::EventPayload::MetaData::MetaDataEventType::META_DATA_FLUSH_COMPLETE;
        event.payload.set<Event::EventPayload::Tag::meta>(metadata);
        return queue.write(event) ? Status::ok() : Status::fromExceptionCode(EX_ILLEGAL_STATE);
    }
    Status setOperationMode(OperationMode requested) override {
        if (!trustedCaller()) return denied();
        if (requested != OperationMode::NORMAL && requested != OperationMode::DATA_INJECTION) return bad();
        std::lock_guard<std::mutex> lock(mutex); mode = requested; changed.notify_all(); return Status::ok();
    }
    Status injectSensorData(const Event& event) override {
        if (!trustedCaller()) return denied();
        std::lock_guard<std::mutex> lock(mutex);
        if (mode != OperationMode::DATA_INJECTION || !samples.count(event.sensorHandle)) return bad();
        return queue.write(event) ? Status::ok() : Status::fromExceptionCode(EX_ILLEGAL_STATE);
    }
    Status configDirectReport(int32_t, int32_t, RateLevel, int32_t*) override { return unsupported(); }
    Status registerDirectChannel(const SharedMemInfo&, int32_t*) override { return unsupported(); }
    Status unregisterDirectChannel(int32_t) override { return unsupported(); }

    std::string control(const std::string& message, bool persist = true) {
        std::istringstream input(message); std::string verb; input >> verb;
        if (verb == "WHO") return "KILORAY_SENSOR_HAL 1 18\n";
        int count; if (verb != "SET" || !(input >> count) || count < 1 || count > 64) return "ERROR request\n";
        struct Update { int type; std::array<float,6> values{}; };
        std::vector<Update> updates; std::set<int> unique;
        std::lock_guard<std::mutex> lock(mutex);
        for (int i=0;i<count;i++) {
            Update update; int dimensions;
            if (!(input >> update.type >> dimensions) || !samples.count(update.type) || !unique.insert(update.type).second ||
                dimensions != samples.at(update.type).dimensions) return "ERROR dimensions\n";
            for (int j=0;j<dimensions;j++) {
                if (!(input >> update.values[j]) || !std::isfinite(update.values[j]) ||
                    std::abs(update.values[j]) > samples.at(update.type).info.maxRange) return "ERROR value\n";
            }
            const auto& v = update.values;
            if (update.type == 19 && (v[0] < 0 || std::floor(v[0]) != v[0])) return "ERROR steps\n";
            if ((update.type == 11 || update.type == 15 || update.type == 20) &&
                v[0]*v[0]+v[1]*v[1]+v[2]*v[2] > 1.000001f) return "ERROR rotation\n";
            updates.push_back(update);
        }
        std::string extra; if (input >> extra) return "ERROR trailing\n";
        if (persist) {
            std::map<int, std::array<float,6>> next;
            for (const auto& [type, sample] : samples) next[type] = sample.values;
            for (const auto& update : updates) next[update.type] = update.values;
            std::ostringstream output; output << std::setprecision(9) << "SET " << samples.size();
            for (const auto& [type, sample] : samples) {
                output << ' ' << type << ' ' << sample.dimensions;
                for (int j=0;j<sample.dimensions;j++) output << ' ' << next[type][j];
            }
            output << '\n'; std::string bytes=output.str();
            const char* temporary="/data/vendor/kiloray-sensors/values.conf.new";
            int fd=open(temporary,O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC|O_NOFOLLOW,0600);
            if(fd<0)return "ERROR persistence\n";
            size_t written=0; bool ok=true;
            while(written<bytes.size()) {
                ssize_t count=write(fd,bytes.data()+written,bytes.size()-written);
                if(count<0&&errno==EINTR)continue;
                if(count<=0){ok=false;break;}written+=count;
            }
            if(fsync(fd)!=0)ok=false;
            close(fd);
            if(!ok||rename(temporary,"/data/vendor/kiloray-sensors/values.conf")!=0) {
                unlink(temporary);return "ERROR persistence\n";
            }
        }
        for (const auto& update : updates) { auto& sample = samples.at(update.type); sample.values = update.values; sample.generation++; }
        changed.notify_all(); return "OK " + std::to_string(count) + "\n";
    }
};

static int controlSocket() {
    const char* inherited = getenv("ANDROID_SOCKET_kiloray_sensors");
    if (inherited && *inherited) return atoi(inherited);
    if (getuid() != 0) return -1;
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    sockaddr_un address{}; address.sun_family = AF_UNIX; strcpy(address.sun_path, "/dev/socket/kiloray_sensors");
    // A manual launch refuses to replace a pre-existing listener.
    if (bind(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0) { close(fd); return -1; }
    chown(address.sun_path, 1000, 1000); chmod(address.sun_path, 0660); return fd;
}

static int queueSelfTest() {
    int fd = syscall(SYS_memfd_create, "kiloray-fmq-validation", 1);
    if (fd < 0 || ftruncate(fd, 4096) != 0) return 10;
    EventQueue descriptor; descriptor.quantum = sizeof(Event); descriptor.flags = 1;
    descriptor.handle.fds.emplace_back(fd); descriptor.grantors.resize(4);
    int offsets[] = {0,8,64,int(64+4*sizeof(Event))};
    int sizes[] = {8,8,int(4*sizeof(Event)),4};
    for (int n=0;n<4;n++) { descriptor.grantors[n].fdIndex=0; descriptor.grantors[n].offset=offsets[n]; descriptor.grantors[n].extent=sizes[n]; }
    void* memory=mmap(nullptr,4096,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0); if(memory==MAP_FAILED)return 11;
    EventWriter writer;
    bool ok=writer.initialize(descriptor);
    for(int n=1;n<=4;n++) {Event event;event.timestamp=n;ok=ok&&writer.write(event);}
    Event extra;extra.timestamp=5;ok=ok&&!writer.write(extra);
    static_cast<std::atomic<uint64_t>*>(memory)->store(2*sizeof(Event),std::memory_order_release);
    ok=ok&&writer.write(extra);extra.timestamp=6;ok=ok&&writer.write(extra);
    const Event* ring=reinterpret_cast<const Event*>(static_cast<unsigned char*>(memory)+64);
    ok=ok&&ring[0].timestamp==5&&ring[1].timestamp==6&&ring[2].timestamp==3&&ring[3].timestamp==4;
    auto* flag=reinterpret_cast<std::atomic<uint32_t>*>(static_cast<unsigned char*>(memory)+offsets[3]);
    ok=ok&&((flag->load()&sensors::ISensors::EVENT_QUEUE_FLAG_BITS_READ_AND_PROCESS)!=0);
    descriptor.quantum--;ok=ok&&!writer.initialize(descriptor);
    munmap(memory,4096);
    printf("{\"fmq_roundtrip_full_wrap_and_invalid_descriptor\":%s,\"event_bytes\":%zu}\n",ok?"true":"false",sizeof(Event));
    return ok?0:12;
}

int main(int argc, char** argv) {
    // AIDL fixed-size tagged unions have generated copy constructors. Their
    // fixed_size contract, used by AidlMessageQueue, guarantees the FMQ layout.
    static_assert(Event::fixed_size::value, "FMQ event must satisfy the AIDL fixed-size contract");
    if(argc==2&&strcmp(argv[1],"--self-test")==0)return queueSelfTest();
    ABinderProcess_setThreadPoolMaxThreadCount(4);
    auto service = ndk::SharedRefBase::make<KiloraySensors>();
    std::string name = std::string(sensors::ISensors::descriptor) + "/default";
    if (AServiceManager_addService(service->asBinder().get(), name.c_str()) != STATUS_OK) {
        fprintf(stderr, "Sensors AIDL registration failed; VINTF declaration is required\n"); return 2;
    }
    ABinderProcess_startThreadPool();
    int listener = controlSocket();
    if (listener < 0 || listen(listener, 8) != 0) { fprintf(stderr, "Sensor control socket unavailable\n"); return 3; }
    for (;;) {
        int client = accept4(listener, nullptr, nullptr, SOCK_CLOEXEC);
        if (client < 0) { if (errno == EINTR) continue; break; }
        ucred credential{}; socklen_t length = sizeof(credential);
        timeval timeout{3,0}; setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
        if (getsockopt(client, SOL_SOCKET, SO_PEERCRED, &credential, &length) == 0 && trustedUid(credential.uid)) {
            std::string request; char data[1024];
            while (request.size() < 8192) {
                ssize_t count = read(client, data, std::min(sizeof(data), 8192-request.size()));
                if (count <= 0) break;
                request.append(data, count);
                if (request.find('\n') != std::string::npos) break;
            }
            std::string response = service->control(request);
            send(client, response.data(), response.size(), MSG_NOSIGNAL);
        }
        close(client);
    }
    close(listener); return 0;
}
