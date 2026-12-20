#!/usr/bin/env bash
# One optional library for a private ROS 2 Humble overlay. No system file is changed.
set -eo pipefail
if [[ $# != 2 || ${ROS_DISTRO:-} != humble ]]; then
  echo 'Source ROS 2 Humble, then use build.sh TOOLBOX_SOURCE/src NEW_DIRECTORY' >&2
  exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$1" && pwd)
prefix=$(ros2 pkg prefix slam_toolbox)
lib="$prefix/lib/libtoolbox_common.so"
grep -q '<version>2.6.10</version>' "$prefix/share/slam_toolbox/package.xml"
(cd "$src" && sha256sum --check "$here/sources.sha256")
echo "277fd3ddbb4c655408660e7bab8ff39f49875af709bd7a83ff3d029190d44052  $prefix/include/karto_sdk/Karto.h" | sha256sum --check
mkdir "$2"
cd "$2"
out="$PWD"
mkdir lib
# Patch only local copies. Keep upstream sources and installed headers intact.
patch --batch --fuzz=0 -o slam_toolbox_common.cpp "$src/slam_toolbox_common.cpp" \
  < "$here/sim_heartbeat.patch"
sed -e '/^#include "slam_toolbox\/slam_mapper.hpp"/a#include "parallel_grid.hpp"' \
    -e 's/return karto::OccupancyGrid::CreateFromScans(/return ae_humble::ParallelGrid::build(/' \
    "$src/slam_mapper.cpp" >slam_mapper.cpp
grep -q 'return ae_humble::ParallelGrid::build(' slam_mapper.cpp
flags=(-std=c++17 -fPIC -O2 -DNDEBUG -I"$here" -isystem /usr/include/eigen3)
if [[ -n "${AE_EXTRA_INCLUDE:-}" ]]; then flags+=(-isystem "$AE_EXTRA_INCLUDE"); fi
for ros in "$prefix" /opt/ros/humble; do
  flags+=(-isystem "$ros/include")
  for dir in "$ros"/include/*; do
    if [[ -d "$dir" ]]; then flags+=(-isystem "$dir"); fi
  done
done
objects=()
for unit in slam_toolbox_common.cpp "$src"/{laser_utils,loop_closure_assistant,map_saver}.cpp slam_mapper.cpp; do
  obj=$(basename "$unit" .cpp).o
  echo "Compiling $unit"
  g++ "${flags[@]}" -c "$unit" -o "$obj"
  objects+=("$obj")
done
source "$here/link.bash"
