// SPDX-License-Identifier: Apache-2.0
// Independent Android 16 Virtual Health AIDL HAL (IHealth V4).
// Reports realistic single-cell Li-ion mobile battery telemetry (4.08V, health=GOOD)
// instead of host laptop 12V battery or frozen dumpsys battery overrides.
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <fstream>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <unistd.h>
#include <vector>

namespace {

constexpr const char* kHealthDesc = "android.hardware.health.IHealth";
constexpr const char* kHealthInst = "android.hardware.health.IHealth/default";
constexpr const char* kHealthHash = "8c0d417cbb59a05f8393f6e3a504c9967b9b33c5";
constexpr int32_t kHealthVersion = 4;

constexpr const char* kCbDesc = "android.hardware.health.IHealthInfoCallback";
constexpr const char* kConfPath = "/data/vendor/kiloray-health/battery.conf";

constexpr transaction_code_t kTxGetVersion = FIRST_CALL_TRANSACTION + 16777214;
constexpr transaction_code_t kTxGetHash = FIRST_CALL_TRANSACTION + 16777213;

struct BatteryState {
    bool acOnline = false;
    bool usbOnline = false;
    bool wirelessOnline = false;
    bool dockOnline = false;
    int32_t maxCurrentUa = 0;
    int32_t maxVoltageUv = 0;
    int32_t status = 3;          // DISCHARGING
    int32_t health = 2;          // GOOD
    bool present = true;
    int32_t level = 82;          // 82%
    int32_t voltageMv = 4085;    // 4.085V realistic Li-ion
    int32_t tempTenths = 305;    // 30.5 C
    int32_t currentUa = -320000; // -320 mA discharging
    int32_t currentAvgUa = -310000;
    int32_t cycleCount = 18;
    int32_t fullChargeUah = 5000000;   // 5000 mAh
    int32_t chargeCounterUah = 4100000; // 82% of 5000 mAh
    std::string technology = "Li-ion";
    int32_t capacityLevel = 4;   // HIGH
    int64_t timeToFullSec = -1;
    int32_t designCapacityUah = 5000000;
    int32_t chargingState = 1;   // NORMAL
    int32_t chargingPolicy = 1;  // DEFAULT
};

std::mutex gMu;
BatteryState gState;
std::vector<AIBinder*> gCallbacks;
AIBinder_Class* gCbClass = nullptr;

void reloadConfigLocked() {
    std::ifstream in(kConfPath);
    if (!in.is_open()) return;
    std::string line;
    while (std::getline(in, line)) {
        auto eq = line.find('=');
        if (eq == std::string::npos) continue;
        std::string k = line.substr(0, eq);
        std::string v = line.substr(eq + 1);
        auto toInt = [&](int32_t def) -> int32_t {
            try { return std::stoi(v); } catch (...) { return def; }
        };
        if (k == "level") {
            gState.level = std::clamp(toInt(gState.level), 1, 100);
            gState.chargeCounterUah = (gState.fullChargeUah / 100) * gState.level;
            gState.voltageMv = 3650 + (gState.level * 53) / 10;
            gState.capacityLevel = gState.level >= 95 ? 5 : (gState.level >= 70 ? 4 : (gState.level >= 30 ? 3 : 2));
        } else if (k == "status") {
            gState.status = std::clamp(toInt(gState.status), 1, 5);
            gState.usbOnline = (gState.status == 2 || gState.status == 5);
            gState.acOnline = false;
            gState.currentUa = gState.usbOnline ? 1500000 : -320000;
            gState.currentAvgUa = gState.usbOnline ? 1480000 : -310000;
        } else if (k == "health") {
            gState.health = std::clamp(toInt(gState.health), 1, 7);
        } else if (k == "voltage") {
            gState.voltageMv = std::clamp(toInt(gState.voltageMv), 3000, 4500);
        } else if (k == "temperature") {
            gState.tempTenths = std::clamp(toInt(gState.tempTenths), -200, 800);
        } else if (k == "technology" && !v.empty() && v.size() <= 32) {
            gState.technology = v;
        } else if (k == "present") {
            gState.present = (v != "0" && v != "false");
        }
    }
}

void writeOk(AParcel* out) {
    AParcel_writeInt32(out, EX_NONE);
}

void writeHealthInfoParcelable(AParcel* out, const BatteryState& s) {
    AParcel_writeInt32(out, 1); // non-null HealthInfo
    int32_t start = AParcel_getDataPosition(out);
    AParcel_writeInt32(out, 0); // size placeholder
    AParcel_writeBool(out, s.acOnline);
    AParcel_writeBool(out, s.usbOnline);
    AParcel_writeBool(out, s.wirelessOnline);
    AParcel_writeBool(out, s.dockOnline);
    AParcel_writeInt32(out, s.maxCurrentUa);
    AParcel_writeInt32(out, s.maxVoltageUv);
    AParcel_writeInt32(out, s.status);
    AParcel_writeInt32(out, s.health);
    AParcel_writeBool(out, s.present);
    AParcel_writeInt32(out, s.level);
    AParcel_writeInt32(out, s.voltageMv);
    AParcel_writeInt32(out, s.tempTenths);
    AParcel_writeInt32(out, s.currentUa);
    AParcel_writeInt32(out, s.cycleCount);
    AParcel_writeInt32(out, s.fullChargeUah);
    AParcel_writeInt32(out, s.chargeCounterUah);
    AParcel_writeString(out, s.technology.c_str(), int32_t(s.technology.size()));
    AParcel_writeInt32(out, s.currentAvgUa);
    AParcel_writeInt32(out, 0); // diskStats[] empty
    AParcel_writeInt32(out, 0); // storageInfos[] empty
    AParcel_writeInt32(out, s.capacityLevel);
    AParcel_writeInt64(out, s.timeToFullSec);
    AParcel_writeInt32(out, s.designCapacityUah);
    AParcel_writeInt32(out, s.chargingState);
    AParcel_writeInt32(out, s.chargingPolicy);
    AParcel_writeInt32(out, 0); // batteryHealthData null parcelable
    AParcel_writeInt32(out, -1); // chargingStatus unknown/default
    int32_t end = AParcel_getDataPosition(out);
    AParcel_setDataPosition(out, start);
    AParcel_writeInt32(out, end - start);
    AParcel_setDataPosition(out, end);
}

void notifyCallback(AIBinder* cb, const BatteryState& snap) {
    if (!cb) return;
    if (gCbClass) AIBinder_associateClass(cb, gCbClass);
    AParcel* in = nullptr;
    if (AIBinder_prepareTransaction(cb, &in) != STATUS_OK || !in) return;
    writeHealthInfoParcelable(in, snap);
    AParcel* out = nullptr;
    AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 0, &in, &out, FLAG_ONEWAY);
    if (out) AParcel_delete(out);
}

void notifyAllCallbacks() {
    std::vector<AIBinder*> cbs;
    BatteryState snap;
    {
        std::lock_guard<std::mutex> lk(gMu);
        reloadConfigLocked();
        snap = gState;
        for (auto* b : gCallbacks) {
            AIBinder_incStrong(b);
            cbs.push_back(b);
        }
    }
    for (auto* b : cbs) {
        notifyCallback(b, snap);
        AIBinder_decStrong(b);
    }
}

binder_status_t onHealthTransact(AIBinder* /*binder*/, transaction_code_t code,
                                 const AParcel* in, AParcel* out) {
    if (code == kTxGetVersion) {
        writeOk(out);
        AParcel_writeInt32(out, kHealthVersion);
        return STATUS_OK;
    }
    if (code == kTxGetHash) {
        writeOk(out);
        AParcel_writeString(out, kHealthHash, int32_t(std::strlen(kHealthHash)));
        return STATUS_OK;
    }
    switch (code) {
        case FIRST_CALL_TRANSACTION + 0: { // registerCallback (tx 1)
            AIBinder* cb = nullptr;
            if (AParcel_readStrongBinder(in, &cb) == STATUS_OK && cb) {
                BatteryState snap;
                {
                    std::lock_guard<std::mutex> lk(gMu);
                    reloadConfigLocked();
                    snap = gState;
                    gCallbacks.push_back(cb); // takes ref from readStrongBinder
                }
                notifyCallback(cb, snap);
            }
            writeOk(out);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 1: { // unregisterCallback (tx 2)
            AIBinder* cb = nullptr;
            if (AParcel_readStrongBinder(in, &cb) == STATUS_OK && cb) {
                std::lock_guard<std::mutex> lk(gMu);
                auto it = std::remove(gCallbacks.begin(), gCallbacks.end(), cb);
                for (auto p = it; p != gCallbacks.end(); ++p) AIBinder_decStrong(*p);
                gCallbacks.erase(it, gCallbacks.end());
                AIBinder_decStrong(cb);
            }
            writeOk(out);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 2: { // update (tx 3)
            notifyAllCallbacks();
            writeOk(out);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 3: { // getChargeCounterUah (tx 4)
            std::lock_guard<std::mutex> lk(gMu);
            reloadConfigLocked();
            writeOk(out);
            AParcel_writeInt32(out, gState.chargeCounterUah);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 4: { // getCurrentNowMicroamps (tx 5)
            std::lock_guard<std::mutex> lk(gMu);
            reloadConfigLocked();
            writeOk(out);
            AParcel_writeInt32(out, gState.currentUa);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 5: { // getCurrentAverageMicroamps (tx 6)
            std::lock_guard<std::mutex> lk(gMu);
            reloadConfigLocked();
            writeOk(out);
            AParcel_writeInt32(out, gState.currentAvgUa);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 6: { // getCapacity (tx 7)
            std::lock_guard<std::mutex> lk(gMu);
            reloadConfigLocked();
            writeOk(out);
            AParcel_writeInt32(out, gState.level);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 7: { // getEnergyCounterNwh (tx 8)
            std::lock_guard<std::mutex> lk(gMu);
            reloadConfigLocked();
            writeOk(out);
            AParcel_writeInt64(out, int64_t(gState.chargeCounterUah) * int64_t(gState.voltageMv));
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 8: { // getChargeStatus (tx 9)
            std::lock_guard<std::mutex> lk(gMu);
            reloadConfigLocked();
            writeOk(out);
            AParcel_writeInt32(out, gState.status);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 9:  // getStorageInfo (tx 10)
        case FIRST_CALL_TRANSACTION + 10: // getDiskStats (tx 11)
        case FIRST_CALL_TRANSACTION + 15: // getHingeInfo (tx 16)
            writeOk(out);
            AParcel_writeInt32(out, 0);
            return STATUS_OK;
        case FIRST_CALL_TRANSACTION + 11: { // getHealthInfo (tx 12)
            std::lock_guard<std::mutex> lk(gMu);
            reloadConfigLocked();
            writeOk(out);
            writeHealthInfoParcelable(out, gState);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 12: { // setChargingPolicy (tx 13)
            int32_t policy = 1;
            AParcel_readInt32(in, &policy);
            {
                std::lock_guard<std::mutex> lk(gMu);
                gState.chargingPolicy = policy;
            }
            writeOk(out);
            return STATUS_OK;
        }
        case FIRST_CALL_TRANSACTION + 13: { // getChargingPolicy (tx 14)
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeInt32(out, gState.chargingPolicy);
            return STATUS_OK;
        }
        default:
            AParcel_writeInt32(out, EX_UNSUPPORTED_OPERATION);
            AParcel_writeString(out, "unsupported", 11);
            return STATUS_OK;
    }
}

} // namespace

int main() {
    void* lib = dlopen("libbinder_ndk.so", RTLD_NOW | RTLD_GLOBAL);
    if (!lib) {
        std::fprintf(stderr, "kiloray-health-service: dlopen libbinder_ndk.so failed: %s\n", dlerror());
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
        std::fprintf(stderr, "kiloray-health-service: missing libbinder_ndk symbols\n");
        return 1;
    }
    setMax(4);
    startPool();

    gCbClass = AIBinder_Class_define(
        kCbDesc,
        [](void* args) { return args; },
        [](void* /*data*/) {},
        [](AIBinder*, transaction_code_t, const AParcel*, AParcel*) -> binder_status_t { return STATUS_OK; });

    AIBinder_Class* cls = AIBinder_Class_define(
        kHealthDesc,
        [](void* args) { return args; },
        [](void* /*data*/) {},
        onHealthTransact);
    AIBinder* svc = AIBinder_new(cls, nullptr);
    binder_status_t st = addSvc(svc, kHealthInst);
    if (st != STATUS_OK) {
        std::fprintf(stderr, "kiloray-health-service: addService failed (%d)\n", st);
        return 1;
    }

    std::thread([] {
        for (;;) {
            sleep(30);
            notifyAllCallbacks();
        }
    }).detach();

    joinPool();
    return 0;
}
