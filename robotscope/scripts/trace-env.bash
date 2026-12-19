# Source in the exploration terminal before launching ROS nodes.
_rs_base=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/build-v31
source /opt/ros/humble/setup.bash || return 1
# Keep the original entry point, but prefer a completed Humble overlay over the V3.1 archive.
_rs_ws="${AE_WORKSPACE:-$HOME/ae-humble}"
if [[ -f "$_rs_ws/install/local_setup.bash" && -f "$_rs_ws/install/autonomous_exploration/share/autonomous_exploration/config/slam_humble.yaml" ]]; then
    if [[ -f "$_rs_ws/deps.bash" ]]; then
        source "$_rs_ws/deps.bash" || return 1
    fi
    source "$_rs_ws/install/local_setup.bash" || return 1
    if [[ -x "$_rs_base/../../.venv/bin/python" ]]; then
        export VISION_PYTHON="${VISION_PYTHON:-$_rs_base/../../.venv/bin/python}"
    fi
elif [[ -f "$_rs_base/ros-install/share/autonomous_exploration/local_setup.bash" ]]; then
    source "$_rs_base/ros-install/share/autonomous_exploration/local_setup.bash" || return 1
    export PYTHONPATH="$_rs_base/ros-install/lib/autonomous_exploration:${PYTHONPATH:-}"
fi
export ROS_DOMAIN_ID="${RS_DOMAIN_ID:-20}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export RMW_IMPLEMENTATION="${RMW_IMPLEMENTATION:-rmw_fastrtps_cpp}"
if [[ -x "$_rs_base/../build-edge/robotscope-agent" ]]; then
    export ROBOTSCOPE_BIN="${ROBOTSCOPE_BIN:-$_rs_base/../build-edge}"
elif [[ -x "$_rs_base/build/robotscope-agent" ]]; then
    export ROBOTSCOPE_BIN="${ROBOTSCOPE_BIN:-$_rs_base/build}"
fi
export ROBOTSCOPE_TRACE="rs-$UID-exploration-$ROS_DOMAIN_ID"
unset _rs_base _rs_ws
