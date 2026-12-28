#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
sdk=${ORBBEC_SDK:-/data/ws_yhj/agilex/src/OrbbecSDK_ROS2/orbbec_camera/SDK}
lib="$sdk/lib/arm64"
mkdir -p core/.cache
g++ -std=c++17 -O2 -I"$sdk/include" tools/dc1_stream.cpp -L"$lib" -Wl,-rpath,"$lib" -lOrbbecSDK $(pkg-config --cflags --libs opencv4) -o "core/.cache/dc1-$$"
mv "core/.cache/dc1-$$" core/.cache/dc1
