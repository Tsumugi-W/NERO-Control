// Orin only. Use the installed Orbbec v1 SDK directly, without starting ROS nodes.
#include <libobsensor/ObSensor.hpp>
#include <opencv2/opencv.hpp>
#include <unistd.h>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <vector>
#include <string>

using Clock = std::chrono::steady_clock;
struct Camera {
    std::string sn;
    std::shared_ptr<ob::Pipeline> pipe;
    int rgb = 0, depth = 0, good = 0;
    Clock::time_point last{};
    Clock::time_point lastColor{}, lastDepth{};
    std::shared_ptr<ob::ColorFrame> color;
    std::shared_ptr<ob::DepthFrame> z;
};

static bool publish(Camera &c, FILE *out, bool raw) {
    auto &rgb = c.color;
    auto &z = c.z;
    if(z->dataSize() < 2 * z->width() * z->height() || rgb->dataSize() < 4) return false;
    cv::Mat jpeg(1, rgb->dataSize(), CV_8UC1, rgb->data());
    cv::Mat color = cv::imdecode(jpeg, cv::IMREAD_COLOR);
    if(color.empty()) return false;
    cv::Mat depth(z->height(), z->width(), CV_16UC1, z->data());
    cv::Mat scaled, view;
    depth.convertTo(scaled, CV_8U, -255.0 * z->getValueScale()/2500.0, 255);
    cv::applyColorMap(scaled,view,cv::COLORMAP_TURBO);
    view.setTo(cv::Scalar(0,0,0),depth == 0);
    std::vector<uchar> preview, original;
    cv::imencode(".jpg", view, preview, {cv::IMWRITE_JPEG_QUALITY,75});
    if(raw) cv::imencode(".png", depth, original);
    int valid = cv::countNonZero(depth);
    if (valid > 0) ++c.good;
    // Timestamps are separate. No assumption of synchronized exposure or registration.
    fprintf(out,"DC1 %s %u %zu %zu %d %d %d %d %llu %llu %.6f\n", c.sn.c_str(),
            rgb->dataSize(),preview.size(),original.size(),c.rgb,c.depth,valid,c.good,
            (unsigned long long)rgb->timeStamp(),(unsigned long long)z->timeStamp(),z->getValueScale());
    fwrite(rgb->data(),1,rgb->dataSize(),out);
    fwrite(preview.data(),1,preview.size(),out);
    if(raw) fwrite(original.data(),1,original.size(),out);
    return fflush(out)==0;
}

int main(int argc, char **argv) try {
    FILE *out=fdopen(dup(STDOUT_FILENO),"wb");
    if(!out || dup2(STDERR_FILENO,STDOUT_FILENO)<0) return 2;
    cv::setNumThreads(1);
    bool raw = argc>1 && std::string(argv[1])=="--raw";
    int fps = argc>2 ? std::atoi(argv[2]) : 30;
    if(fps!=30 && fps!=15) return 2;
    ob::Context::setLoggerToConsole(OB_LOG_SEVERITY_ERROR);
    ob::Context::setLoggerToFile(OB_LOG_SEVERITY_NONE,".");
    ob::Context ctx;
    auto list = ctx.queryDeviceList();
    std::vector<Camera> cameras;
    for(uint32_t i=0;i<list->deviceCount();i++) {
        if(list->pid(i)!=0x0657) continue;
        auto dev=list->getDevice(i);
        Camera c;
        c.sn=dev->getDeviceInfo()->serialNumber();
        if(c.sn.empty() || c.sn.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")!=std::string::npos)
            throw std::runtime_error("Invalid DC1 serial");
        for(auto &other:cameras) if(other.sn==c.sn) throw std::runtime_error("Duplicate DC1 serial");
        std::cerr<<"DC1 "<<c.sn<<" "<<list->uid(i)<<std::endl;
        c.pipe=std::make_shared<ob::Pipeline>(dev);
        auto config=std::make_shared<ob::Config>();
        config->enableStream(c.pipe->getStreamProfileList(OB_SENSOR_COLOR)->getVideoStreamProfile(640,480,OB_FORMAT_MJPG,fps));
        config->enableStream(c.pipe->getStreamProfileList(OB_SENSOR_DEPTH)->getVideoStreamProfile(640,400,OB_FORMAT_Y12,fps));
        c.pipe->start(config);
        cameras.push_back(c);
    }
    if(cameras.empty()) throw std::runtime_error("No accessible DaBai DC1 (check USB permissions)");
    auto started=Clock::now();
    while(true) for(auto &c:cameras) {
        auto frames=c.pipe->waitForFrames(60);
        auto now=Clock::now();
        if(frames) {
            if(auto rgb=frames->colorFrame()) { c.color=rgb; c.lastColor=now; ++c.rgb; }
            if(auto z=frames->depthFrame()) { c.z=z; c.lastDepth=now; ++c.depth; }
        }
        if((now-std::max(started,c.lastColor)>std::chrono::seconds(5)) ||
           (now-std::max(started,c.lastDepth)>std::chrono::seconds(5)))
            throw std::runtime_error(c.sn+" RGB or depth timed out");
        if(c.color && c.z && now-c.last>=std::chrono::milliseconds(120)) {
            if(!publish(c,out,raw)) throw std::runtime_error("DC1 invalid frame or closed stream");
            c.last=now; c.color.reset(); c.z.reset();
        }
    }
} catch(const ob::Error &e) {
    std::cerr<<"Orbbec: "<<e.getMessage()<<std::endl; return 2;
} catch(const std::exception &e) {
    std::cerr<<e.what()<<std::endl; return 2;
}
