// SPDX-License-Identifier: Apache-2.0
// Owned-guest virtual SIM using AOSP minradio. No carrier-network authentication.
#include <libminradio/config/RadioConfig.h>
#include <libminradio/modem/RadioModem.h>
#include <libminradio/network/RadioNetwork.h>
#include <libminradio/network/structs.h>
#include <libminradio/data/RadioData.h>
#include <libminradio/sim/RadioSim.h>
#include <libminradio/sim/IccUtils.h>
#include <libminradio/response.h>
#include <android/binder_manager.h>
#include <android/binder_process.h>
#include <algorithm>
#include <cstdio>
#include <fstream>
#include <memory>
#include <string>
#include <vector>

namespace minimal=android::hardware::radio::minimal;
namespace radio=aidl::android::hardware::radio;
namespace sim=radio::sim;
namespace config=radio::config;
using Status=ndk::ScopedAStatus;
struct Identity {std::string phone,imsi,iccid,imei;bool present=false;};
static Identity identity;
static bool digits(const std::string& s,size_t lo,size_t hi){return s.size()>=lo&&s.size()<=hi&&std::all_of(s.begin(),s.end(),[](char c){return c>='0'&&c<='9';});}
static bool load(){
    std::ifstream input("/data/vendor/kiloray/radio.conf");
    if(!input)return true; // An unassigned new guest has an absent SIM.
    if(!std::getline(input,identity.phone)||!std::getline(input,identity.imsi)||!std::getline(input,identity.iccid)||!std::getline(input,identity.imei))return false;
    std::string number=identity.phone.starts_with('+')?identity.phone.substr(1):identity.phone;
    identity.present=digits(number,6,15)&&digits(identity.imsi,15,15)&&digits(identity.iccid,19,20)&&digits(identity.imei,15,15);
    return identity.present;
}
class KiloraySim final:public minimal::RadioSim {
public:
    explicit KiloraySim(std::shared_ptr<minimal::SlotContext> context):minimal::RadioSim(context){
        if(!identity.present)return;
        setIccid(identity.iccid);
        mFilesystem->write(minimal::sim::paths::msisdn,minimal::sim::encodeMsisdn(identity.phone));
        mFilesystem->write(minimal::sim::paths::ad,std::vector<uint8_t>{0,0,0,2});
    }
    Status getIccCardStatus(int32_t serial) override {
        sim::CardStatus card{};card.cardState=sim::CardStatus::STATE_PRESENT;
        card.universalPinState=sim::PinState::DISABLED;card.gsmUmtsSubscriptionAppIndex=0;
        card.cdmaSubscriptionAppIndex=-1;card.imsSubscriptionAppIndex=-1;
        sim::AppStatus app{};app.appType=sim::AppStatus::APP_TYPE_USIM;app.appState=sim::AppStatus::APP_STATE_READY;
        app.persoSubstate=sim::PersoSubstate::READY;
        card.applications={app};card.iccid=identity.iccid;card.slotMap.physicalSlotId=0;card.slotMap.portId=0;
        card.supportedMepMode=config::MultipleEnabledProfilesMode::NONE;
        if(!identity.present){card.cardState=sim::CardStatus::STATE_ABSENT;card.applications.clear();card.gsmUmtsSubscriptionAppIndex=-1;}
        respond()->getIccCardStatusResponse(minimal::noError(serial),card);return Status::ok();
    }
    Status getImsiForApp(int32_t serial,const std::string&) override {
        respond()->getImsiForAppResponse(minimal::noError(serial),identity.imsi);return Status::ok();
    }
};
class KilorayConfig final:public minimal::RadioConfig {
public:
    Status getSimSlotsStatus(int32_t serial) override {
        config::SimSlotStatus slot{};slot.cardState=sim::CardStatus::STATE_PRESENT;
        config::SimPortInfo port{};port.iccId=identity.iccid;port.logicalSlotId=0;port.portActive=true;
        if(!identity.present){slot.cardState=sim::CardStatus::STATE_ABSENT;port.portActive=false;}
        slot.portInfo={port};respond()->getSimSlotsStatusResponse(minimal::noError(serial),{slot});return Status::ok();
    }
};
class KilorayModem final:public minimal::RadioModem {
public:
    explicit KilorayModem(std::shared_ptr<minimal::SlotContext> context):minimal::RadioModem(context,{radio::RadioTechnology::LTE}){}
    Status getImei(int32_t serial) override {
        radio::modem::ImeiInfo info{};info.type=radio::modem::ImeiInfo::ImeiType::PRIMARY;
        info.imei=identity.imei;info.svn="01";respond()->getImeiResponse(minimal::noError(serial),info);return Status::ok();
    }
};
class KilorayNetwork final:public minimal::RadioNetwork {
public:
    using minimal::RadioNetwork::RadioNetwork;
    Status getDataRegistrationState(int32_t serial) override {
        radio::network::RegStateResult result{};
        result.regState=radio::network::RegState::NOT_REG_MT_NOT_SEARCHING_OP;
        // Android polls data registration even with an empty SIM slot. Leave RAT
        // and cell identity unset rather than indexing an absent IMSI.
        if(!identity.present){
            respond()->getDataRegistrationStateResponse(minimal::noError(serial),result);
            return Status::ok();
        }
        result.rat=radio::RadioTechnology::LTE;
        radio::network::CellIdentityLte cell{};
        cell.mcc=identity.imsi.substr(0,3);cell.mnc=identity.imsi.substr(3,2);
        cell.ci=radio::RadioConst::VALUE_UNAVAILABLE;cell.pci=radio::RadioConst::VALUE_UNAVAILABLE;
        cell.tac=radio::RadioConst::VALUE_UNAVAILABLE;cell.earfcn=radio::RadioConst::VALUE_UNAVAILABLE;
        result.cellIdentity=cell;result.accessTechnologySpecificInfo=radio::network::EutranRegistrationInfo{};
        respond()->getDataRegistrationStateResponse(minimal::noError(serial),result);return Status::ok();
    }
    Status getSignalStrength(int32_t serial) override {
        respond()->getSignalStrengthResponse(minimal::noError(serial),minimal::structs::makeSignalStrength());return Status::ok();
    }
};
class KilorayData final:public minimal::RadioData {
public:
    using minimal::RadioData::RadioData;
    Status setupDataCall(int32_t serial,radio::AccessNetwork,const radio::data::DataProfileInfo&,
        bool,radio::data::DataRequestReason,const std::vector<radio::data::LinkAddress>&,
        const std::vector<std::string>&,int32_t,const std::optional<radio::data::SliceInfo>&,bool) override {
        respond()->setupDataCallResponse(minimal::notSupported(serial),{});return Status::ok();
    }
};
static std::vector<std::shared_ptr<ndk::ICInterface>> published;
template<class T,class... Args>static bool publish(const char* instance,Args... args){
    auto service=ndk::SharedRefBase::make<T>(args...);
    std::string name=std::string(T::descriptor)+"/"+instance;
    if(AServiceManager_addService(service->asBinder().get(),name.c_str())!=STATUS_OK){fprintf(stderr,"AIDL radio registration failed\n");return false;}
    published.push_back(service);return true;
}
template<class T>static bool slot(std::shared_ptr<minimal::SlotContext> context){
    auto service=ndk::SharedRefBase::make<T>(context);context->addHal(service);
    std::string name=std::string(T::descriptor)+"/slot1";
    if(AServiceManager_addService(service->asBinder().get(),name.c_str())!=STATUS_OK)return false;
    published.push_back(service);return true;
}
int main(){
    if(!load()){
        identity=Identity{};
        fprintf(stderr,"Invalid virtual SIM configuration, starting with empty slot\n");
    }
    ABinderProcess_setThreadPoolMaxThreadCount(4);ABinderProcess_startThreadPool();
    auto context=std::make_shared<minimal::SlotContext>(1);
    if(!publish<KilorayConfig>("default")||!slot<KiloraySim>(context)||!slot<KilorayModem>(context)||
        !slot<KilorayNetwork>(context)||!slot<KilorayData>(context))return 3;
    context->setConnected();ABinderProcess_joinThreadPool();return 4;
}
