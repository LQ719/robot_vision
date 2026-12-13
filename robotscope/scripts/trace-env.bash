# Source in the exploration terminal before launching ROS nodes.
_rs_base=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/build-v31
source /opt/ros/humble/setup.bash || return 1
if [[ -f "$_rs_base/ros-install/share/autonomous_exploration/local_setup.bash" ]]; then
    source "$_rs_base/ros-install/share/autonomous_exploration/local_setup.bash" || return 1
    export PYTHONPATH="$_rs_base/ros-install/lib/autonomous_exploration:${PYTHONPATH:-}"
fi
export ROS_DOMAIN_ID="${RS_DOMAIN_ID:-20}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-0}"
export RMW_IMPLEMENTATION="${RMW_IMPLEMENTATION:-rmw_fastrtps_cpp}"
if [[ -x "$_rs_base/build/robotscope-agent" ]]; then
    export ROBOTSCOPE_BIN="${ROBOTSCOPE_BIN:-$_rs_base/build}"
fi
export ROBOTSCOPE_TRACE="rs-$UID-exploration-$ROS_DOMAIN_ID"
unset _rs_base
