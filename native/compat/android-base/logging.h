// SPDX-License-Identifier: Apache-2.0
// Small standalone logging adapter for AOSP minradio's NDK build.
#pragma once
#include <android/log.h>
#include <cstdlib>
#include <sstream>
#include <mutex>
#include <android-base/macros.h>
inline constexpr int VERBOSE=2, DEBUG=3, INFO=4, WARNING=5, ERROR=6, FATAL=7;
namespace kiloray_logging {
struct Message {
    int severity; std::ostringstream stream;
    explicit Message(int value):severity(value){}
    std::ostream& out(){return stream;}
    template<class T> Message& operator<<(const T& value){stream<<value;return *this;}
    ~Message(){if(severity>=WARNING)__android_log_write(severity,"kiloray-radio",stream.str().c_str());if(severity==FATAL)std::abort();}
};
}
#define LOG(severity) ::kiloray_logging::Message(severity).out()
#define CHECK(condition) if(condition) {} else LOG(FATAL)<<"Check failed: " #condition " "
#define CHECK_EQ(a,b) CHECK((a)==(b))
#define CHECK_NE(a,b) CHECK((a)!=(b))
#define CHECK_GE(a,b) CHECK((a)>=(b))
#define CHECK_LE(a,b) CHECK((a)<=(b))
#define CHECK_GT(a,b) CHECK((a)>(b))
#define CHECK_LT(a,b) CHECK((a)<(b))
