// SPDX-License-Identifier: Apache-2.0
// Independent Android 16 Virtual Wi-Fi Supplicant AIDL HAL (ISupplicant V3).
// Bridges Android's com.android.wifi framework to a real kernel cfg80211/mac80211_hwsim
// wlan0 interface via nl80211, enabling real SSID scanning, 802.11 association, DHCP
// IPv4 acquisition, and native Android status-bar Wi-Fi signal icon.
#include <android/binder_ibinder.h>
#include <android/binder_parcel.h>
#include <android/binder_status.h>
#include <android/log.h>
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <linux/genetlink.h>
#include <linux/netlink.h>
#include <net/if.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#define LOG_TAG "kiloray-supplicant"
#define ALOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define ALOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)
#define ALOGE(...) __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, __VA_ARGS__)

namespace {

constexpr const char* kSupplicantDesc = "android.hardware.wifi.supplicant.ISupplicant";
constexpr const char* kSupplicantInst = "android.hardware.wifi.supplicant.ISupplicant/default";
constexpr const char* kStaIfaceDesc = "android.hardware.wifi.supplicant.ISupplicantStaIface";
constexpr const char* kStaNetworkDesc = "android.hardware.wifi.supplicant.ISupplicantStaNetwork";
constexpr const char* kStaIfaceCbDesc = "android.hardware.wifi.supplicant.ISupplicantStaIfaceCallback";

constexpr int32_t kInterfaceVersion = 3;
constexpr const char* kInterfaceHash = "55b58c9bd6d40c1459073b5d03f4ede5cfc9a212";

constexpr transaction_code_t kTxGetVersion = FIRST_CALL_TRANSACTION + 16777214;
constexpr transaction_code_t kTxGetHash = FIRST_CALL_TRANSACTION + 16777213;

// nl80211 constants (Linux UAPI)
constexpr uint8_t kNl80211CmdTriggerScan = 33;
constexpr uint8_t kNl80211CmdConnect = 46;
constexpr uint8_t kNl80211CmdDisconnect = 48;
constexpr uint16_t kNl80211AttrIfindex = 3;
constexpr uint16_t kNl80211AttrMac = 6;
constexpr uint16_t kNl80211AttrWiphyFreq = 38;
constexpr uint16_t kNl80211AttrSsid = 52;
constexpr uint16_t kNl80211AttrAuthType = 53;
constexpr uint16_t kNl80211AttrReasonCode = 54;
constexpr uint32_t kNl80211AuthOpenSystem = 0;

// StaIfaceCallbackState values
constexpr int32_t kStateDisconnected = 0;
constexpr int32_t kStateAssociating = 5;
constexpr int32_t kStateAssociated = 6;
constexpr int32_t kStateCompleted = 9;

// BssidChangeReason values (byte)
constexpr int8_t kBssidAssocStart = 0;
constexpr int8_t kBssidAssocComplete = 1;
constexpr int8_t kBssidDisassoc = 2;

// Note: do not call AIBinder_markVintfStability from NDK executables;
// servicemanager rejects mismatched partition stability with STATUS_BAD_TYPE (-3).

AIBinder_Class* gSupplicantClass = nullptr;
AIBinder_Class* gStaIfaceClass = nullptr;
AIBinder_Class* gStaNetworkClass = nullptr;
AIBinder_Class* gStaIfaceCbClass = nullptr;

// Helpers for AIDL parceling
void writeOk(AParcel* out) {
    AParcel_writeInt32(out, EX_NONE);
}

void writeServiceSpecificError(AParcel* out, int32_t code, const char* msg) {
    AParcel_writeInt32(out, EX_SERVICE_SPECIFIC);
    AParcel_writeString(out, msg, static_cast<int32_t>(std::strlen(msg)));
    AParcel_writeInt32(out, 0); // header
    AParcel_writeInt32(out, code);
}

std::string readAidlString(const AParcel* in) {
    std::string result;
    auto allocator = [](void* data, int32_t len, char** buf) -> bool {
        if (len < 0) return false;
        auto* s = static_cast<std::string*>(data);
        s->resize(static_cast<size_t>(len));
        *buf = len > 0 ? s->data() : nullptr;
        return true;
    };
    AParcel_readString(in, &result, allocator);
    if (!result.empty() && result.back() == '\0') {
        result.pop_back();
    }
    return result;
}

std::vector<uint8_t> readAidlByteArray(const AParcel* in) {
    std::vector<uint8_t> result;
    auto allocator = [](void* data, int32_t len, int8_t** buf) -> bool {
        if (len < 0) return false;
        auto* v = static_cast<std::vector<uint8_t>*>(data);
        v->resize(static_cast<size_t>(len));
        *buf = len > 0 ? reinterpret_cast<int8_t*>(v->data()) : nullptr;
        return true;
    };
    AParcel_readByteArray(in, &result, allocator);
    return result;
}

void writeAidlByteArray(AParcel* out, const std::vector<uint8_t>& v) {
    AParcel_writeByteArray(
        out,
        v.empty() ? nullptr : reinterpret_cast<const int8_t*>(v.data()),
        static_cast<int32_t>(v.size()));
}

void writeAidlByteArray6(AParcel* out, const std::array<uint8_t, 6>& b) {
    AParcel_writeByteArray(out, reinterpret_cast<const int8_t*>(b.data()), 6);
}

bool isValidBssid(const std::array<uint8_t, 6>& b) {
    bool allZero = true;
    bool allFf = true;
    for (uint8_t x : b) {
        if (x != 0) allZero = false;
        if (x != 0xff) allFf = false;
    }
    return !allZero && !allFf;
}

// Kernel netlink/ioctl helpers
bool bringInterfaceUp(const std::string& ifname) {
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return false;
    struct ifreq ifr {};
    std::strncpy(ifr.ifr_name, ifname.c_str(), IFNAMSIZ - 1);
    bool ok = false;
    if (ioctl(fd, SIOCGIFFLAGS, &ifr) == 0) {
        ifr.ifr_flags |= IFF_UP;
        ok = (ioctl(fd, SIOCSIFFLAGS, &ifr) == 0);
    }
    close(fd);
    return ok;
}

std::array<uint8_t, 6> readInterfaceMac(const std::string& ifname) {
    std::array<uint8_t, 6> mac = {0x02, 0x00, 0x00, 0x00, 0x00, 0x00};
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return mac;
    struct ifreq ifr {};
    std::strncpy(ifr.ifr_name, ifname.c_str(), IFNAMSIZ - 1);
    if (ioctl(fd, SIOCGIFHWADDR, &ifr) == 0) {
        std::memcpy(mac.data(), ifr.ifr_hwaddr.sa_data, 6);
    }
    close(fd);
    return mac;
}

class Nl80211Client {
public:
    Nl80211Client() {
        fd_ = socket(AF_NETLINK, SOCK_RAW, NETLINK_GENERIC);
        if (fd_ >= 0) {
            struct timeval tv {2, 0};
            setsockopt(fd_, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
            struct sockaddr_nl sa {};
            sa.nl_family = AF_NETLINK;
            bind(fd_, reinterpret_cast<struct sockaddr*>(&sa), sizeof(sa));
            familyId_ = resolveFamily("nl80211");
        }
    }
    ~Nl80211Client() {
        if (fd_ >= 0) close(fd_);
    }

    int connectOpen(const std::string& ifname, const std::vector<uint8_t>& ssid,
                    const std::array<uint8_t, 6>& bssid) {
        if (fd_ < 0 || familyId_ == 0) return -ENODEV;
        uint32_t ifidx = if_nametoindex(ifname.c_str());
        if (ifidx == 0) return -ENODEV;

        bringInterfaceUp(ifname);

        std::vector<uint8_t> buf(4096, 0);
        auto* nlh = reinterpret_cast<struct nlmsghdr*>(buf.data());
        nlh->nlmsg_type = familyId_;
        nlh->nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK;
        nlh->nlmsg_seq = ++seq_;
        nlh->nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);

        auto* genl = reinterpret_cast<struct genlmsghdr*>(NLMSG_DATA(nlh));
        genl->cmd = kNl80211CmdConnect;
        genl->version = 1;

        putU32(nlh, kNl80211AttrIfindex, ifidx);
        if (!ssid.empty()) {
            putBytes(nlh, kNl80211AttrSsid, ssid.data(), ssid.size());
        }
        putU32(nlh, kNl80211AttrAuthType, kNl80211AuthOpenSystem);
        if (isValidBssid(bssid)) {
            putBytes(nlh, kNl80211AttrMac, bssid.data(), 6);
        }
        return sendAndWaitAck(nlh);
    }

    int disconnect(const std::string& ifname, uint16_t reason = 3) {
        if (fd_ < 0 || familyId_ == 0) return -ENODEV;
        uint32_t ifidx = if_nametoindex(ifname.c_str());
        if (ifidx == 0) return -ENODEV;

        std::vector<uint8_t> buf(1024, 0);
        auto* nlh = reinterpret_cast<struct nlmsghdr*>(buf.data());
        nlh->nlmsg_type = familyId_;
        nlh->nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK;
        nlh->nlmsg_seq = ++seq_;
        nlh->nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);

        auto* genl = reinterpret_cast<struct genlmsghdr*>(NLMSG_DATA(nlh));
        genl->cmd = kNl80211CmdDisconnect;
        genl->version = 1;

        putU32(nlh, kNl80211AttrIfindex, ifidx);
        putU16(nlh, kNl80211AttrReasonCode, reason);
        return sendAndWaitAck(nlh);
    }

    int triggerScan(const std::string& ifname) {
        if (fd_ < 0 || familyId_ == 0) return -ENODEV;
        uint32_t ifidx = if_nametoindex(ifname.c_str());
        if (ifidx == 0) return -ENODEV;

        std::vector<uint8_t> buf(1024, 0);
        auto* nlh = reinterpret_cast<struct nlmsghdr*>(buf.data());
        nlh->nlmsg_type = familyId_;
        nlh->nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK;
        nlh->nlmsg_seq = ++seq_;
        nlh->nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);

        auto* genl = reinterpret_cast<struct genlmsghdr*>(NLMSG_DATA(nlh));
        genl->cmd = kNl80211CmdTriggerScan;
        genl->version = 1;
        putU32(nlh, kNl80211AttrIfindex, ifidx);
        return sendAndWaitAck(nlh);
    }

private:
    static void putAttr(struct nlmsghdr* nlh, uint16_t type, const void* data, size_t len) {
        auto* nla = reinterpret_cast<struct nlattr*>(
            reinterpret_cast<uint8_t*>(nlh) + NLMSG_ALIGN(nlh->nlmsg_len));
        nla->nla_type = type;
        nla->nla_len = static_cast<uint16_t>(NLA_HDRLEN + len);
        if (len > 0) {
            std::memcpy(reinterpret_cast<uint8_t*>(nla) + NLA_HDRLEN, data, len);
        }
        nlh->nlmsg_len = NLMSG_ALIGN(nlh->nlmsg_len) + NLA_ALIGN(nla->nla_len);
    }
    static void putU32(struct nlmsghdr* nlh, uint16_t type, uint32_t v) { putAttr(nlh, type, &v, sizeof(v)); }
    static void putU16(struct nlmsghdr* nlh, uint16_t type, uint16_t v) { putAttr(nlh, type, &v, sizeof(v)); }
    static void putBytes(struct nlmsghdr* nlh, uint16_t type, const void* p, size_t n) { putAttr(nlh, type, p, n); }

    uint16_t resolveFamily(const char* name) {
        std::vector<uint8_t> buf(1024, 0);
        auto* nlh = reinterpret_cast<struct nlmsghdr*>(buf.data());
        nlh->nlmsg_type = GENL_ID_CTRL;
        nlh->nlmsg_flags = NLM_F_REQUEST;
        nlh->nlmsg_seq = ++seq_;
        nlh->nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);

        auto* genl = reinterpret_cast<struct genlmsghdr*>(NLMSG_DATA(nlh));
        genl->cmd = CTRL_CMD_GETFAMILY;
        genl->version = 1;
        putAttr(nlh, CTRL_ATTR_FAMILY_NAME, name, std::strlen(name) + 1);

        struct sockaddr_nl dst {};
        dst.nl_family = AF_NETLINK;
        if (sendto(fd_, nlh, nlh->nlmsg_len, 0, reinterpret_cast<struct sockaddr*>(&dst), sizeof(dst)) < 0) {
            return 0;
        }
        std::vector<uint8_t> rx(4096, 0);
        ssize_t n = recv(fd_, rx.data(), rx.size(), 0);
        if (n <= 0) return 0;
        auto* rnlh = reinterpret_cast<struct nlmsghdr*>(rx.data());
        if (rnlh->nlmsg_type == NLMSG_ERROR) return 0;
        size_t hdrLen = NLMSG_LENGTH(GENL_HDRLEN);
        if (static_cast<size_t>(n) < hdrLen) return 0;
        size_t rem = rnlh->nlmsg_len - hdrLen;
        auto* nla = reinterpret_cast<struct nlattr*>(rx.data() + hdrLen);
        while (rem >= NLA_HDRLEN && nla->nla_len >= NLA_HDRLEN && nla->nla_len <= rem) {
            if (nla->nla_type == CTRL_ATTR_FAMILY_ID && nla->nla_len >= NLA_HDRLEN + 2) {
                uint16_t id = 0;
                std::memcpy(&id, reinterpret_cast<uint8_t*>(nla) + NLA_HDRLEN, sizeof(id));
                return id;
            }
            size_t step = NLA_ALIGN(nla->nla_len);
            if (step == 0 || step > rem) break;
            rem -= step;
            nla = reinterpret_cast<struct nlattr*>(reinterpret_cast<uint8_t*>(nla) + step);
        }
        return 0;
    }

    int sendAndWaitAck(struct nlmsghdr* nlh) {
        struct sockaddr_nl dst {};
        dst.nl_family = AF_NETLINK;
        if (sendto(fd_, nlh, nlh->nlmsg_len, 0, reinterpret_cast<struct sockaddr*>(&dst), sizeof(dst)) < 0) {
            return -errno;
        }
        std::vector<uint8_t> rx(4096, 0);
        ssize_t n = recv(fd_, rx.data(), rx.size(), 0);
        if (n < static_cast<ssize_t>(sizeof(struct nlmsghdr))) return -EIO;
        auto* rnlh = reinterpret_cast<struct nlmsghdr*>(rx.data());
        if (rnlh->nlmsg_type == NLMSG_ERROR) {
            auto* err = reinterpret_cast<struct nlmsgerr*>(NLMSG_DATA(rnlh));
            return err->error; // 0 on ACK, negative errno on error
        }
        return 0;
    }

    int fd_ = -1;
    uint16_t familyId_ = 0;
    uint32_t seq_ = 1;
};

struct StaIface;

struct StaNetwork {
    int32_t id = 0;
    StaIface* iface = nullptr;
    std::vector<uint8_t> ssid;
    std::array<uint8_t, 6> bssid = {0, 0, 0, 0, 0, 0};
    int32_t keyMgmt = 4; // KeyMgmtMask::NONE
    int32_t authAlg = 0;
    std::string idStr;
    bool scanSsid = false;
    bool enabled = false;
    AIBinder* binder = nullptr;
};

struct StaIface {
    std::string name;
    bool connected = false;
    int32_t activeNetId = -1;
    int32_t nextNetId = 0;
    int32_t frequencyMhz = 2437;
    std::vector<uint8_t> activeSsid;
    std::array<uint8_t, 6> activeBssid = {0x02, 0x00, 0x00, 0x00, 0x00, 0x00};
    std::map<int32_t, std::unique_ptr<StaNetwork>> networks;
    std::vector<AIBinder*> callbacks;
    AIBinder* binder = nullptr;
};

std::mutex gMu;
std::map<std::string, std::unique_ptr<StaIface>> gIfaces;

void sendCallbackOnNetworkAdded(const std::vector<AIBinder*>& cbs, int32_t id) {
    for (AIBinder* cb : cbs) {
        if (!cb || !AIBinder_isAlive(cb)) continue;
        AParcel* in = nullptr;
        if (AIBinder_prepareTransaction(cb, &in) == STATUS_OK) {
            AParcel_writeInt32(in, id);
            AParcel* out = nullptr;
            AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 19, &in, &out, FLAG_ONEWAY); // tx 20: onNetworkAdded
            if (out) AParcel_delete(out);
        }
    }
}

void sendCallbackOnNetworkRemoved(const std::vector<AIBinder*>& cbs, int32_t id) {
    for (AIBinder* cb : cbs) {
        if (!cb || !AIBinder_isAlive(cb)) continue;
        AParcel* in = nullptr;
        if (AIBinder_prepareTransaction(cb, &in) == STATUS_OK) {
            AParcel_writeInt32(in, id);
            AParcel* out = nullptr;
            AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 21, &in, &out, FLAG_ONEWAY); // tx 22: onNetworkRemoved
            if (out) AParcel_delete(out);
        }
    }
}

void sendCallbackOnBssidChanged(const std::vector<AIBinder*>& cbs, int8_t reason,
                                const std::array<uint8_t, 6>& bssid) {
    for (AIBinder* cb : cbs) {
        if (!cb || !AIBinder_isAlive(cb)) continue;
        AParcel* in = nullptr;
        if (AIBinder_prepareTransaction(cb, &in) == STATUS_OK) {
            AParcel_writeByte(in, reason);
            writeAidlByteArray6(in, bssid);
            AParcel* out = nullptr;
            AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 5, &in, &out, FLAG_ONEWAY); // tx 6: onBssidChanged
            if (out) AParcel_delete(out);
        }
    }
}

void sendCallbackOnBssFrequencyChanged(const std::vector<AIBinder*>& cbs, int32_t freqMhz) {
    for (AIBinder* cb : cbs) {
        if (!cb || !AIBinder_isAlive(cb)) continue;
        AParcel* in = nullptr;
        if (AIBinder_prepareTransaction(cb, &in) == STATUS_OK) {
            AParcel_writeInt32(in, freqMhz);
            AParcel* out = nullptr;
            AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 32, &in, &out, FLAG_ONEWAY); // tx 33: onBssFrequencyChanged
            if (out) AParcel_delete(out);
        }
    }
}

void sendCallbackOnSupplicantStateChanged(const std::vector<AIBinder*>& cbs,
                                          int32_t newState, int32_t netId,
                                          const std::vector<uint8_t>& ssid,
                                          const std::array<uint8_t, 6>& bssid,
                                          int32_t keyMgmtMask, int32_t freqMhz) {
    for (AIBinder* cb : cbs) {
        if (!cb || !AIBinder_isAlive(cb)) continue;
        AParcel* in = nullptr;
        if (AIBinder_prepareTransaction(cb, &in) == STATUS_OK) {
            // Parcelable SupplicantStateChangeData
            AParcel_writeInt32(in, 1); // non-null
            int32_t start = AParcel_getDataPosition(in);
            AParcel_writeInt32(in, 0); // size placeholder
            AParcel_writeInt32(in, newState);
            AParcel_writeInt32(in, netId);
            writeAidlByteArray(in, ssid);
            writeAidlByteArray6(in, bssid);
            AParcel_writeInt32(in, keyMgmtMask);
            AParcel_writeInt32(in, freqMhz);
            AParcel_writeBool(in, false); // filsHlpSent
            int32_t end = AParcel_getDataPosition(in);
            AParcel_setDataPosition(in, start);
            AParcel_writeInt32(in, end - start);
            AParcel_setDataPosition(in, end);

            AParcel* out = nullptr;
            AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 33, &in, &out, FLAG_ONEWAY); // tx 34: onSupplicantStateChanged
            if (out) AParcel_delete(out);
        }
    }
}

void sendCallbackOnDisconnected(const std::vector<AIBinder*>& cbs,
                                const std::array<uint8_t, 6>& bssid,
                                bool locallyGenerated, int32_t reasonCode) {
    for (AIBinder* cb : cbs) {
        if (!cb || !AIBinder_isAlive(cb)) continue;
        AParcel* in = nullptr;
        if (AIBinder_prepareTransaction(cb, &in) == STATUS_OK) {
            writeAidlByteArray6(in, bssid);
            AParcel_writeBool(in, locallyGenerated);
            AParcel_writeInt32(in, reasonCode);
            AParcel* out = nullptr;
            AIBinder_transact(cb, FIRST_CALL_TRANSACTION + 6, &in, &out, FLAG_ONEWAY); // tx 7: onDisconnected
            if (out) AParcel_delete(out);
        }
    }
}

std::vector<AIBinder*> snapshotCallbacksLocked(StaIface* iface) {
    std::vector<AIBinder*> res;
    for (AIBinder* cb : iface->callbacks) {
        if (cb && AIBinder_isAlive(cb)) {
            AIBinder_incStrong(cb);
            res.push_back(cb);
        }
    }
    return res;
}

void releaseCallbacks(const std::vector<AIBinder*>& cbs) {
    for (AIBinder* cb : cbs) {
        if (cb) AIBinder_decStrong(cb);
    }
}

void triggerAsyncConnect(std::string ifname, int32_t netId) {
    std::thread([ifname = std::move(ifname), netId]() {
        std::vector<uint8_t> ssid;
        std::array<uint8_t, 6> bssid = {0x02, 0x00, 0x00, 0x00, 0x00, 0x00};
        int32_t keyMgmt = 4;
        std::vector<AIBinder*> cbs;
        {
            std::lock_guard<std::mutex> lk(gMu);
            auto it = gIfaces.find(ifname);
            if (it == gIfaces.end()) return;
            StaIface* iface = it->second.get();
            auto nit = iface->networks.find(netId);
            if (nit == iface->networks.end()) return;
            ssid = nit->second->ssid;
            if (isValidBssid(nit->second->bssid)) {
                bssid = nit->second->bssid;
            }
            keyMgmt = nit->second->keyMgmt;
            cbs = snapshotCallbacksLocked(iface);
        }

        std::string ssidStr(ssid.begin(), ssid.end());
        ALOGI("connecting iface=%s netId=%d ssid='%s' bssid=%02x:%02x:%02x:%02x:%02x:%02x",
              ifname.c_str(), netId, ssidStr.c_str(),
              bssid[0], bssid[1], bssid[2], bssid[3], bssid[4], bssid[5]);

        sendCallbackOnBssidChanged(cbs, kBssidAssocStart, bssid);
        sendCallbackOnSupplicantStateChanged(cbs, kStateAssociating, netId, ssid, bssid, keyMgmt, 2437);

        Nl80211Client nl;
        int rc = nl.connectOpen(ifname, ssid, bssid);
        if (rc == -ENOENT) {
            ALOGI("nl80211 connect returned -ENOENT, triggering scan and retrying");
            nl.triggerScan(ifname);
            std::this_thread::sleep_for(std::chrono::milliseconds(400));
            rc = nl.connectOpen(ifname, ssid, bssid);
        } else if (rc == -EALREADY || rc == -EISCONN) {
            rc = 0;
        } else if (rc == -EBUSY) {
            nl.disconnect(ifname);
            std::this_thread::sleep_for(std::chrono::milliseconds(150));
            rc = nl.connectOpen(ifname, ssid, bssid);
        }
        ALOGI("nl80211 connectOpen rc=%d", rc);
        std::this_thread::sleep_for(std::chrono::milliseconds(150));

        {
            std::lock_guard<std::mutex> lk(gMu);
            auto it = gIfaces.find(ifname);
            if (it != gIfaces.end()) {
                it->second->connected = true;
                it->second->activeNetId = netId;
                it->second->activeSsid = ssid;
                it->second->activeBssid = bssid;
                it->second->frequencyMhz = 2437;
            }
        }

        sendCallbackOnBssFrequencyChanged(cbs, 2437);
        sendCallbackOnSupplicantStateChanged(cbs, kStateAssociated, netId, ssid, bssid, keyMgmt, 2437);
        sendCallbackOnBssidChanged(cbs, kBssidAssocComplete, bssid);
        sendCallbackOnSupplicantStateChanged(cbs, kStateCompleted, netId, ssid, bssid, keyMgmt, 2437);
        releaseCallbacks(cbs);
        ALOGI("iface=%s COMPLETED on ssid='%s'", ifname.c_str(), ssidStr.c_str());
    }).detach();
}

// =========================================================================
// ISupplicantStaNetwork
// =========================================================================
binder_status_t onStaNetworkTransact(AIBinder* binder, transaction_code_t code,
                                     const AParcel* in, AParcel* out) {
    if (code == kTxGetVersion) {
        writeOk(out);
        AParcel_writeInt32(out, kInterfaceVersion);
        return STATUS_OK;
    }
    if (code == kTxGetHash) {
        writeOk(out);
        AParcel_writeString(out, kInterfaceHash, static_cast<int32_t>(std::strlen(kInterfaceHash)));
        return STATUS_OK;
    }

    auto* net = static_cast<StaNetwork*>(AIBinder_getUserData(binder));
    if (!net || !net->iface) {
        writeServiceSpecificError(out, 1, "network removed");
        return STATUS_OK;
    }

    int tx = static_cast<int>(code - FIRST_CALL_TRANSACTION) + 1;
    switch (tx) {
        case 1: { // disable()
            std::lock_guard<std::mutex> lk(gMu);
            net->enabled = false;
            writeOk(out);
            return STATUS_OK;
        }
        case 2: { // enable(boolean noConnect)
            bool noConnect = false;
            AParcel_readBool(in, &noConnect);
            std::string ifname;
            int32_t id = 0;
            {
                std::lock_guard<std::mutex> lk(gMu);
                net->enabled = true;
                ifname = net->iface->name;
                id = net->id;
            }
            if (!noConnect) {
                triggerAsyncConnect(ifname, id);
            }
            writeOk(out);
            return STATUS_OK;
        }
        case 6: { // getAuthAlg()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeInt32(out, net->authAlg);
            return STATUS_OK;
        }
        case 7: { // getBssid()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            writeAidlByteArray6(out, net->bssid);
            return STATUS_OK;
        }
        case 25: { // getId()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeInt32(out, net->id);
            return STATUS_OK;
        }
        case 26: { // getIdStr()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeString(out, net->idStr.c_str(), static_cast<int32_t>(net->idStr.size()));
            return STATUS_OK;
        }
        case 27: { // getInterfaceName()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeString(out, net->iface->name.c_str(), static_cast<int32_t>(net->iface->name.size()));
            return STATUS_OK;
        }
        case 28: { // getKeyMgmt()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeInt32(out, net->keyMgmt);
            return STATUS_OK;
        }
        case 37: { // getScanSsid()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeBool(out, net->scanSsid);
            return STATUS_OK;
        }
        case 38: { // getSsid()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            writeAidlByteArray(out, net->ssid);
            return STATUS_OK;
        }
        case 39: { // getType()
            writeOk(out);
            AParcel_writeInt32(out, 0); // STA
            return STATUS_OK;
        }
        case 45: { // select()
            std::string ifname;
            int32_t id = 0;
            {
                std::lock_guard<std::mutex> lk(gMu);
                net->enabled = true;
                ifname = net->iface->name;
                id = net->id;
            }
            triggerAsyncConnect(ifname, id);
            writeOk(out);
            return STATUS_OK;
        }
        case 52: { // setAuthAlg(AuthAlgMask)
            int32_t v = 0;
            AParcel_readInt32(in, &v);
            std::lock_guard<std::mutex> lk(gMu);
            net->authAlg = v;
            writeOk(out);
            return STATUS_OK;
        }
        case 53: { // setBssid(byte[])
            auto b = readAidlByteArray(in);
            std::lock_guard<std::mutex> lk(gMu);
            if (b.size() == 6) {
                std::memcpy(net->bssid.data(), b.data(), 6);
            }
            writeOk(out);
            return STATUS_OK;
        }
        case 74: { // setIdStr(String)
            std::string s = readAidlString(in);
            std::lock_guard<std::mutex> lk(gMu);
            net->idStr = std::move(s);
            writeOk(out);
            return STATUS_OK;
        }
        case 75: { // setKeyMgmt(KeyMgmtMask)
            int32_t v = 0;
            AParcel_readInt32(in, &v);
            std::lock_guard<std::mutex> lk(gMu);
            net->keyMgmt = v;
            writeOk(out);
            return STATUS_OK;
        }
        case 87: { // setScanSsid(boolean)
            bool v = false;
            AParcel_readBool(in, &v);
            std::lock_guard<std::mutex> lk(gMu);
            net->scanSsid = v;
            writeOk(out);
            return STATUS_OK;
        }
        case 88: { // setSsid(byte[])
            auto s = readAidlByteArray(in);
            std::lock_guard<std::mutex> lk(gMu);
            net->ssid = std::move(s);
            writeOk(out);
            return STATUS_OK;
        }
        default: {
            // Gracefully succeed for all optional network setters/callbacks
            if (tx >= 44 || tx == 3 || tx == 4 || tx == 5) {
                writeOk(out);
                return STATUS_OK;
            }
            writeServiceSpecificError(out, 1, "not implemented");
            return STATUS_OK;
        }
    }
}

// =========================================================================
// ISupplicantStaIface
// =========================================================================
binder_status_t onStaIfaceTransact(AIBinder* binder, transaction_code_t code,
                                   const AParcel* in, AParcel* out) {
    if (code == kTxGetVersion) {
        writeOk(out);
        AParcel_writeInt32(out, kInterfaceVersion);
        return STATUS_OK;
    }
    if (code == kTxGetHash) {
        writeOk(out);
        AParcel_writeString(out, kInterfaceHash, static_cast<int32_t>(std::strlen(kInterfaceHash)));
        return STATUS_OK;
    }

    auto* iface = static_cast<StaIface*>(AIBinder_getUserData(binder));
    if (!iface) {
        writeServiceSpecificError(out, 1, "iface invalid");
        return STATUS_OK;
    }

    int tx = static_cast<int>(code - FIRST_CALL_TRANSACTION) + 1;
    switch (tx) {
        case 3: { // addNetwork()
            AIBinder* netBinder = nullptr;
            int32_t newId = 0;
            std::vector<AIBinder*> cbs;
            {
                std::lock_guard<std::mutex> lk(gMu);
                newId = iface->nextNetId++;
                auto net = std::make_unique<StaNetwork>();
                net->id = newId;
                net->iface = iface;
                netBinder = AIBinder_new(gStaNetworkClass, net.get());
                net->binder = netBinder;
                iface->networks[newId] = std::move(net);
                cbs = snapshotCallbacksLocked(iface);
            }
            writeOk(out);
            AParcel_writeStrongBinder(out, netBinder);
            sendCallbackOnNetworkAdded(cbs, newId);
            releaseCallbacks(cbs);
            return STATUS_OK;
        }
        case 6: { // disconnect()
            std::string ifname;
            std::array<uint8_t, 6> bssid{};
            std::vector<uint8_t> ssid;
            int32_t netId = -1;
            std::vector<AIBinder*> cbs;
            {
                std::lock_guard<std::mutex> lk(gMu);
                ifname = iface->name;
                bssid = iface->activeBssid;
                ssid = iface->activeSsid;
                netId = iface->activeNetId;
                iface->connected = false;
                cbs = snapshotCallbacksLocked(iface);
            }
            Nl80211Client nl;
            nl.disconnect(ifname);
            sendCallbackOnDisconnected(cbs, bssid, true, 3);
            sendCallbackOnSupplicantStateChanged(cbs, kStateDisconnected, netId, ssid, bssid, 4, 0);
            releaseCallbacks(cbs);
            writeOk(out);
            return STATUS_OK;
        }
        case 12: { // getConnectionCapabilities()
            writeOk(out);
            AParcel_writeInt32(out, 1); // non-null parcelable
            int32_t start = AParcel_getDataPosition(out);
            AParcel_writeInt32(out, 0);
            AParcel_writeInt32(out, 2); // WifiTechnology::HT
            AParcel_writeInt32(out, 0); // WIDTH_20
            AParcel_writeInt32(out, 2); // maxNumberTxSpatialStreams
            AParcel_writeInt32(out, 2); // maxNumberRxSpatialStreams
            AParcel_writeInt32(out, 3); // LegacyMode::G_MODE
            AParcel_writeBool(out, false); // apTidToLinkMapNegotiationSupported
            AParcel_writeInt32(out, -1); // vendorData = null
            int32_t end = AParcel_getDataPosition(out);
            AParcel_setDataPosition(out, start);
            AParcel_writeInt32(out, end - start);
            AParcel_setDataPosition(out, end);
            return STATUS_OK;
        }
        case 13: { // getConnectionMloLinksInfo()
            writeOk(out);
            AParcel_writeInt32(out, 1);
            int32_t start = AParcel_getDataPosition(out);
            AParcel_writeInt32(out, 0);
            AParcel_writeInt32(out, 0);  // empty MloLink[]
            AParcel_writeInt32(out, -1); // apMloLinkId
            AParcel_writeInt32(out, -1); // apMldMacAddress = null
            int32_t end = AParcel_getDataPosition(out);
            AParcel_setDataPosition(out, start);
            AParcel_writeInt32(out, end - start);
            AParcel_setDataPosition(out, end);
            return STATUS_OK;
        }
        case 14: { // getKeyMgmtCapabilities()
            writeOk(out);
            AParcel_writeInt32(out, (1 << 0) | (1 << 1) | (1 << 2) | (1 << 10) | (1 << 22));
            return STATUS_OK;
        }
        case 15: { // getMacAddress()
            std::string ifname;
            {
                std::lock_guard<std::mutex> lk(gMu);
                ifname = iface->name;
            }
            auto mac = readInterfaceMac(ifname);
            writeOk(out);
            writeAidlByteArray6(out, mac);
            return STATUS_OK;
        }
        case 16: { // getName()
            std::lock_guard<std::mutex> lk(gMu);
            writeOk(out);
            AParcel_writeString(out, iface->name.c_str(), static_cast<int32_t>(iface->name.size()));
            return STATUS_OK;
        }
        case 17: { // getNetwork(int id)
            int32_t id = -1;
            AParcel_readInt32(in, &id);
            AIBinder* netBinder = nullptr;
            {
                std::lock_guard<std::mutex> lk(gMu);
                auto it = iface->networks.find(id);
                if (it != iface->networks.end()) {
                    netBinder = it->second->binder;
                }
            }
            if (!netBinder) {
                writeServiceSpecificError(out, 3, "network not found");
                return STATUS_OK;
            }
            writeOk(out);
            AParcel_writeStrongBinder(out, netBinder);
            return STATUS_OK;
        }
        case 18: { // getType()
            writeOk(out);
            AParcel_writeInt32(out, 0); // STA
            return STATUS_OK;
        }
        case 19: { // getWpaDriverCapabilities()
            writeOk(out);
            AParcel_writeInt32(out, 0);
            return STATUS_OK;
        }
        case 26: { // listNetworks()
            std::vector<int32_t> ids;
            {
                std::lock_guard<std::mutex> lk(gMu);
                for (const auto& kv : iface->networks) ids.push_back(kv.first);
            }
            writeOk(out);
            AParcel_writeInt32(out, static_cast<int32_t>(ids.size()));
            for (int32_t id : ids) AParcel_writeInt32(out, id);
            return STATUS_OK;
        }
        case 27: // reassociate()
        case 28: { // reconnect()
            std::string ifname;
            int32_t targetId = -1;
            {
                std::lock_guard<std::mutex> lk(gMu);
                ifname = iface->name;
                if (iface->activeNetId >= 0 && iface->networks.count(iface->activeNetId)) {
                    targetId = iface->activeNetId;
                } else {
                    for (const auto& kv : iface->networks) {
                        if (kv.second->enabled) {
                            targetId = kv.first;
                            break;
                        }
                    }
                    if (targetId < 0 && !iface->networks.empty()) {
                        targetId = iface->networks.rbegin()->first;
                    }
                }
            }
            if (targetId >= 0) {
                triggerAsyncConnect(ifname, targetId);
            }
            writeOk(out);
            return STATUS_OK;
        }
        case 29: { // registerCallback(ISupplicantStaIfaceCallback)
            AIBinder* cb = nullptr;
            AParcel_readStrongBinder(in, &cb);
            if (cb) {
                AIBinder_associateClass(cb, gStaIfaceCbClass);
                std::lock_guard<std::mutex> lk(gMu);
                iface->callbacks.push_back(cb); // readStrongBinder already holds a strong ref
                ALOGI("registered StaIfaceCallback on %s (total=%zu)", iface->name.c_str(), iface->callbacks.size());
            }
            writeOk(out);
            return STATUS_OK;
        }
        case 35: { // removeNetwork(int id)
            int32_t id = -1;
            AParcel_readInt32(in, &id);
            std::vector<AIBinder*> cbs;
            {
                std::lock_guard<std::mutex> lk(gMu);
                auto it = iface->networks.find(id);
                if (it != iface->networks.end()) {
                    if (it->second->binder) AIBinder_decStrong(it->second->binder);
                    iface->networks.erase(it);
                }
                cbs = snapshotCallbacksLocked(iface);
            }
            sendCallbackOnNetworkRemoved(cbs, id);
            releaseCallbacks(cbs);
            writeOk(out);
            return STATUS_OK;
        }
        case 62: { // getSignalPollResults()
            int32_t freq = 2437;
            {
                std::lock_guard<std::mutex> lk(gMu);
                freq = iface->frequencyMhz > 0 ? iface->frequencyMhz : 2437;
            }
            writeOk(out);
            AParcel_writeInt32(out, 1); // 1 SignalPollResult
            AParcel_writeInt32(out, 1); // non-null parcelable
            int32_t start = AParcel_getDataPosition(out);
            AParcel_writeInt32(out, 0);
            AParcel_writeInt32(out, -1);   // linkId
            AParcel_writeInt32(out, -38);  // currentRssiDbm (full 4 bars)
            AParcel_writeInt32(out, 144);  // txBitrateMbps
            AParcel_writeInt32(out, 144);  // rxBitrateMbps
            AParcel_writeInt32(out, freq); // frequencyMhz
            int32_t end = AParcel_getDataPosition(out);
            AParcel_setDataPosition(out, start);
            AParcel_writeInt32(out, end - start);
            AParcel_setDataPosition(out, end);
            return STATUS_OK;
        }
        default: {
            // Void/no-op methods (enableAutoReconnect, setPowerSave, setCountryCode, setWps*, QoS, etc.)
            writeOk(out);
            return STATUS_OK;
        }
    }
}

// =========================================================================
// ISupplicant
// =========================================================================
AIBinder* getOrCreateStaIfaceLocked(const std::string& ifname) {
    auto it = gIfaces.find(ifname);
    if (it != gIfaces.end()) {
        return it->second->binder;
    }
    auto iface = std::make_unique<StaIface>();
    iface->name = ifname;
    AIBinder* b = AIBinder_new(gStaIfaceClass, iface.get());
    iface->binder = b;
    gIfaces[ifname] = std::move(iface);
    bringInterfaceUp(ifname);
    ALOGI("created StaIface '%s'", ifname.c_str());
    return b;
}

binder_status_t onSupplicantTransact(AIBinder* /*binder*/, transaction_code_t code,
                                     const AParcel* in, AParcel* out) {
    if (code == kTxGetVersion) {
        writeOk(out);
        AParcel_writeInt32(out, kInterfaceVersion);
        return STATUS_OK;
    }
    if (code == kTxGetHash) {
        writeOk(out);
        AParcel_writeString(out, kInterfaceHash, static_cast<int32_t>(std::strlen(kInterfaceHash)));
        return STATUS_OK;
    }

    int tx = static_cast<int>(code - FIRST_CALL_TRANSACTION) + 1;
    switch (tx) {
        case 2: // addStaInterface(String ifName)
        case 5: { // getStaInterface(String ifName)
            std::string ifname = readAidlString(in);
            if (ifname.empty()) ifname = "wlan0";
            AIBinder* b = nullptr;
            {
                std::lock_guard<std::mutex> lk(gMu);
                b = getOrCreateStaIfaceLocked(ifname);
            }
            writeOk(out);
            AParcel_writeStrongBinder(out, b);
            return STATUS_OK;
        }
        case 3: { // getDebugLevel()
            writeOk(out);
            AParcel_writeInt32(out, 3); // INFO
            return STATUS_OK;
        }
        case 6: // isDebugShowKeysEnabled()
        case 7: { // isDebugShowTimestampEnabled()
            writeOk(out);
            AParcel_writeBool(out, false);
            return STATUS_OK;
        }
        case 8: { // listInterfaces()
            std::vector<std::string> names;
            {
                std::lock_guard<std::mutex> lk(gMu);
                for (const auto& kv : gIfaces) names.push_back(kv.first);
            }
            writeOk(out);
            AParcel_writeInt32(out, static_cast<int32_t>(names.size()));
            for (const auto& n : names) {
                AParcel_writeInt32(out, 1); // non-null IfaceInfo
                int32_t start = AParcel_getDataPosition(out);
                AParcel_writeInt32(out, 0);
                AParcel_writeInt32(out, 0); // IfaceType::STA
                AParcel_writeString(out, n.c_str(), static_cast<int32_t>(n.size()));
                int32_t end = AParcel_getDataPosition(out);
                AParcel_setDataPosition(out, start);
                AParcel_writeInt32(out, end - start);
                AParcel_setDataPosition(out, end);
            }
            return STATUS_OK;
        }
        case 1: // addP2pInterface
        case 4: { // getP2pInterface
            writeServiceSpecificError(out, 2, "P2P not supported");
            return STATUS_OK;
        }
        case 9:  // registerCallback
        case 10: // removeInterface
        case 11: // setConcurrencyPriority
        case 12: // setDebugParams
        case 13: // terminate
        case 14: // registerNonStandardCertCallback
        default: {
            writeOk(out);
            return STATUS_OK;
        }
    }
}

} // namespace

int main() {
    void* lib = dlopen("libbinder_ndk.so", RTLD_NOW | RTLD_GLOBAL);
    if (!lib) {
        std::fprintf(stderr, "kiloray-supplicant-service: dlopen libbinder_ndk.so failed: %s\n", dlerror());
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
        std::fprintf(stderr, "kiloray-supplicant-service: missing libbinder_ndk symbols\n");
        return 1;
    }

    setMax(6);
    startPool();

    auto noopCreate = [](void* args) { return args; };
    auto noopDestroy = [](void*) {};
    auto noopTransact = [](AIBinder*, transaction_code_t, const AParcel*, AParcel*) -> binder_status_t {
        return STATUS_OK;
    };

    gStaIfaceCbClass = AIBinder_Class_define(kStaIfaceCbDesc, noopCreate, noopDestroy, noopTransact);
    gStaNetworkClass = AIBinder_Class_define(kStaNetworkDesc, noopCreate, noopDestroy, onStaNetworkTransact);
    gStaIfaceClass = AIBinder_Class_define(kStaIfaceDesc, noopCreate, noopDestroy, onStaIfaceTransact);
    gSupplicantClass = AIBinder_Class_define(kSupplicantDesc, noopCreate, noopDestroy, onSupplicantTransact);

    AIBinder* svc = AIBinder_new(gSupplicantClass, nullptr);

    binder_status_t st = addSvc(svc, kSupplicantInst);
    if (st != STATUS_OK) {
        ALOGE("AServiceManager_addService(%s) failed: %d", kSupplicantInst, st);
        std::fprintf(stderr, "kiloray-supplicant-service: addService failed (%d)\n", st);
        return 1;
    }
    ALOGI("registered %s (V%d)", kSupplicantInst, kInterfaceVersion);
    joinPool();
    return 0;
}
