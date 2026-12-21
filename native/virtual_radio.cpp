// SPDX-License-Identifier: Apache-2.0
// Test-only virtual SIM transport for AOSP reference-ril. No physical calls/SMS/data.
#include <algorithm>
#include <cerrno>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <string>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
#include <vector>

static std::string hex(const std::vector<unsigned char>& bytes) {
    std::ostringstream out;
    for (auto value : bytes) out << std::hex << std::uppercase << std::setw(2) << std::setfill('0') << int(value);
    return out.str();
}
static std::vector<unsigned char> bcd(std::string value) {
    if (value.size() % 2) value += 'F';
    std::vector<unsigned char> out;
    auto nibble = [](char c){ return c == 'F' ? 15 : c - '0'; };
    for (size_t i=0;i<value.size();i+=2) out.push_back(nibble(value[i]) | (nibble(value[i+1]) << 4));
    return out;
}
static bool digits(const std::string& value, size_t low, size_t high) {
    return value.size() >= low && value.size() <= high && std::all_of(value.begin(), value.end(), [](char c){return c>='0'&&c<='9';});
}
struct File { std::vector<unsigned char> bytes; int recordLength = 0; };

class VirtualRadio {
    std::string phone, imsi, iccid, imei;
    std::map<int, File> files;
    int functionality = 1, operatorFormat = 2;

    std::string simIO(const std::string& command) {
        std::string args = command.substr(command.find('=')+1);
        std::replace(args.begin(), args.end(), ',', ' ');
        std::istringstream in(args); int operation,id,p1,p2,p3;
        if (!(in >> operation >> id >> p1 >> p2 >> p3) || p1<0 || p2<0 || p3<0 || p3>255) return "ERROR";
        auto found = files.find(id);
        if (found == files.end()) return "+CRSM: 106,130,\"\"";
        const auto& file = found->second;
        std::vector<unsigned char> result;
        if (operation == 192) {
            result = {0,0,static_cast<unsigned char>(file.bytes.size()>>8),static_cast<unsigned char>(file.bytes.size()),
                static_cast<unsigned char>(id>>8),static_cast<unsigned char>(id),4,0,0,0,0,1,2,
                static_cast<unsigned char>(file.recordLength?1:0),static_cast<unsigned char>(file.recordLength)};
        } else if (operation == 176) {
            size_t offset = (p1<<8)|p2;
            if (offset + p3 > file.bytes.size()) return "+CRSM: 107,0,\"\"";
            result.assign(file.bytes.begin()+offset, file.bytes.begin()+offset+p3);
        } else if (operation == 178 && file.recordLength && p1 >= 1) {
            size_t offset = size_t(p1-1)*file.recordLength;
            if (offset + p3 > file.bytes.size() || p3 > file.recordLength) return "+CRSM: 107,0,\"\"";
            result.assign(file.bytes.begin()+offset,file.bytes.begin()+offset+p3);
        } else return "+CRSM: 105,134,\"\""; // no PIN/authentication or arbitrary SIM writes
        return "+CRSM: 144,0,\"" + hex(result) + "\"";
    }
public:
    bool load() {
        std::ifstream input("/data/vendor/kiloray/radio.conf");
        if (!std::getline(input,phone)||!std::getline(input,imsi)||!std::getline(input,iccid)||!std::getline(input,imei)) return false;
        std::string number = phone.size() && phone[0]=='+' ? phone.substr(1) : phone;
        if (!digits(number,6,15)||!digits(imsi,15,15)||!digits(iccid,19,20)||!digits(imei,15,15)) return false;
        files[0x2FE2] = {bcd(iccid),0};
        files[0x6FAD] = {{0,0,0,2},0};
        files[0x6F05] = {{'e','n'},0};
        files[0x6FAE] = {{2},0};
        files[0x6F38] = {std::vector<unsigned char>(16,0xff),0};
        std::vector<unsigned char> spn(17,0xff);spn[0]=0;
        const std::string name="KILORAY Virtual";std::copy(name.begin(),name.end(),spn.begin()+1);files[0x6F46]={spn,0};
        std::vector<unsigned char> record(34,0xff);std::copy(name.begin(),name.end(),record.begin());
        auto encoded=bcd(number);record[20]=encoded.size()+1;record[21]=phone[0]=='+'?0x91:0x81;
        std::copy(encoded.begin(),encoded.end(),record.begin()+22);files[0x6F40]={record,34};
        files[0x6F3A]={std::vector<unsigned char>(34,0xff),34};
        files[0x6F3B]={std::vector<unsigned char>(34,0xff),34};
        files[0x6F3E]={{0xff},0};files[0x6F3F]={{0xff},0};
        files[0x6F7B]={std::vector<unsigned char>(12,0xff),0};
        return true;
    }
    std::string atom(std::string command) {
        if (command.rfind("AT",0)!=0) command="AT"+command;
        if (command=="AT"||command=="ATE0Q0V1"||command=="ATS0=0") return "";
        if (command=="AT+CPIN?") return functionality ? "+CPIN: READY" : "+CME ERROR: 10";
        if (command=="AT+CIMI") return imsi;
        if (command=="AT+CGSN"||command=="AT+GSN") return imei;
        if (command=="AT+CGMI"||command=="AT+GMI") return "KILORAY";
        if (command=="AT+CGMM"||command=="AT+GMM") return "Virtual SIM";
        if (command=="AT+CGMR"||command=="AT+GMR") return "1.0";
        if (command=="AT+CFUN?") return "+CFUN: "+std::to_string(functionality);
        if (command=="AT+CFUN=0"||command=="AT+CFUN=1") {functionality=command.back()-'0';return "";}
        if (command=="AT+CNUM") return "+CNUM: \"KILORAY Virtual\",\""+phone+"\",145";
        if (command=="AT+CCID"||command=="AT+CCID?") return "+CCID: "+iccid;
        if (command=="AT+CSQ") return "+CSQ: 20,0";
        if (command=="AT+CREG?"||command=="AT+CGREG?"||command=="AT+CEREG?") {
            std::string prefix=command.substr(2,command.size()-3);
            return prefix+": 2,"+(functionality?"1,\"0001\",\"00000001\",7":"0");
        }
        if (command.rfind("AT+COPS=3,",0)==0) {operatorFormat=command.back()-'0';return "";}
        if (command=="AT+COPS?") return "+COPS: 0,"+std::to_string(operatorFormat)+",\""+(operatorFormat==2?"00101":"KILORAY Virtual")+"\",7";
        if (command=="AT+COPS=0"||command=="AT+COPS=2") return "";
        if (command=="AT+CTEC=?") return "+CTEC: 0,1,2,3,4";
        if (command=="AT+CTEC?") return "+CTEC: 0,\"1\"";
        if (command.rfind("AT+CTEC=",0)==0) return "+CTEC: 0";
        if (command=="AT+CSMS=1") return "+CSMS: 1,1,1";
        if (command=="AT+CLCC") return "";
        if (command=="AT+CGACT?") return "+CGACT: 1,0";
        if (command=="AT+CGDCONT?") return "+CGDCONT: 1,\"IP\",\"kiloray\",\"0.0.0.0\",0,0";
        if (command.rfind("AT+CRSM=",0)==0) return simIO(command);
        if (command.rfind("AT+CLCK=",0)==0) return "+CLCK: 0";
        if (command.rfind("ATD",0)==0||command=="ATA") return "NO CARRIER";
        if (command.rfind("AT+CMGS",0)==0||command.rfind("AT+CMGW",0)==0) return "+CMS ERROR: 302";
        const char* accepted[]={"AT+CMEE=","AT+CREG=","AT+CGREG=","AT+CEREG=","AT+CCWA=","AT+CMOD=","AT+CMUT=",
            "AT+CSSN=","AT+COLP=","AT+CSCS=","AT+CUSD=","AT+CGEREP=","AT+CMGF=","AT+CNMI=","AT+CGDCONT=",
            "AT+CGQREQ=","AT+CGQMIN=","AT%CPHS=","AT%CTZV=","AT%CPI=","AT%CSTAT="};
        for (auto prefix:accepted) if (command.rfind(prefix,0)==0) return "";
        return "ERROR";
    }
    std::string command(const std::string& line) {
        std::string response="\r\n";std::istringstream input(line);std::string part;
        while (std::getline(input,part,';')) {
            std::string value=atom(part);
            if (value=="ERROR"||value=="NO CARRIER"||value.rfind("+CME ERROR",0)==0||value.rfind("+CMS ERROR",0)==0) return response+value+"\r\n";
            if (!value.empty()) response+=value+"\r\n";
        }
        return response+"OK\r\n";
    }
};

int main() {
    VirtualRadio radio;
    if (!radio.load()) {fprintf(stderr,"Virtual SIM configuration is absent or invalid\n");return 2;}
    const char* inherited=getenv("ANDROID_SOCKET_kiloray_radio");
    if (!inherited||!*inherited) {fprintf(stderr,"Init-owned radio socket is required\n");return 3;}
    int listener=atoi(inherited);
    if (listen(listener,2)!=0) return 4;
    for (;;) {
        int client=accept4(listener,nullptr,nullptr,SOCK_CLOEXEC);
        if (client<0) {if(errno==EINTR)continue;break;}
        ucred peer{};socklen_t length=sizeof(peer);
        if(getsockopt(client,SOL_SOCKET,SO_PEERCRED,&peer,&length)!=0||!(peer.uid==0||peer.uid==1000||peer.uid==1001)) {close(client);continue;}
        std::string pending;char buffer[512];ssize_t count;
        while((count=read(client,buffer,sizeof(buffer)))>0) {
            for(ssize_t i=0;i<count;i++) {
                char c=buffer[i];
                if(c=='\r'||c=='\n') {
                    if(!pending.empty()) {
                        std::string response=radio.command(pending);pending.clear();
                        size_t sent=0;
                        while(sent<response.size()) {ssize_t result=send(client,response.data()+sent,response.size()-sent,MSG_NOSIGNAL);if(result<=0)break;sent+=result;}
                    }
                } else if(pending.size()<4096) pending+=c;
                else {pending.clear();break;}
            }
        }
        close(client);
    }
    return 0;
}
