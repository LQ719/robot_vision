cmake_minimum_required(VERSION 3.8)
project(autonomous_exploration)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()
find_package(ament_cmake REQUIRED)
find_package(ament_index_cpp REQUIRED)
find_package(yaml_cpp_vendor REQUIRED)
find_package(yaml-cpp REQUIRED)
foreach(dependency rclcpp sensor_msgs nav_msgs geometry_msgs visualization_msgs std_msgs std_srvs tf2 tf2_ros tf2_geometry_msgs urdf)
  find_package(${dependency} REQUIRED)
endforeach()
# 栅格、规划和状态机编入共享的算法目标，节点和离线回放程序链接同一套实现。
add_library(exploration_core
  src/profile.cpp src/types.cpp src/sensors.cpp src/grid.cpp src/occupancy.cpp src/slam.cpp src/navigation.cpp src/perception.cpp src/topology.cpp src/explorer.cpp src/visual_survey.cpp src/save.cpp src/recovery.cpp)
target_include_directories(exploration_core PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include>)
find_package(nlohmann_json 3.7 REQUIRED)
target_include_directories(exploration_core PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/../../../robotscope/include" $<TARGET_PROPERTY:nlohmann_json::nlohmann_json,INTERFACE_INCLUDE_DIRECTORIES>)
target_link_libraries(exploration_core yaml-cpp)
# ROS 消息、TF、URDF 和回调线程放在节点目标内，纯算法测试可以单独链接核心库。
add_executable(exploration_node src/ros_node.cpp src/ros_slam.cpp src/ros_scan.cpp src/ros_control.cpp
  src/ros_output.cpp src/footprint.cpp src/decision_tap.cpp src/main.cpp)
target_link_libraries(exploration_node exploration_core)
ament_target_dependencies(exploration_node ament_index_cpp rclcpp sensor_msgs nav_msgs geometry_msgs visualization_msgs std_msgs std_srvs tf2 tf2_ros tf2_geometry_msgs urdf)
install(TARGETS exploration_node DESTINATION lib/${PROJECT_NAME})
install(PROGRAMS scripts/slam_snapshot.py scripts/imu_odometry.py scripts/render_trajectory.py DESTINATION lib/${PROJECT_NAME})
set(vision_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")
install(PROGRAMS scripts/semantic_camera.py scripts/semantic_map.py scripts/render_semantic.py DESTINATION lib/${PROJECT_NAME})
# 安装 Python 依赖时使用显式模块列表。新增 import 也要核对这里，旧安装可能掩盖漏项。
install(FILES "${vision_root}/robotscope/tracing.py" "${vision_root}/robotscope/clock_quality.py" DESTINATION lib/${PROJECT_NAME}/robotscope)
set(semantic_modules __init__ frame_trace detector patrol_log patrol_sensors render rosio scene settings spatial
    slam_anchors semantic_columns semantic_footprints semantic_fusion semantic_grid semantic_history semantic_report)
foreach(module IN LISTS semantic_modules)
  install(FILES "${vision_root}/vision/${module}.py" DESTINATION lib/${PROJECT_NAME}/vision)
endforeach()
ament_environment_hooks("${CMAKE_CURRENT_SOURCE_DIR}/env-hooks/semantic_python.dsv.in")
install(DIRECTORY "${vision_root}/models/" DESTINATION share/${PROJECT_NAME}/models
        FILES_MATCHING PATTERN "*.json" PATTERN "*.rknn" PATTERN "*.onnx" PATTERN "*.py"
        PATTERN "LICENSE*" PATTERN "__pycache__" EXCLUDE)
install(TARGETS exploration_core EXPORT exploration_targets ARCHIVE DESTINATION lib LIBRARY DESTINATION lib)
install(DIRECTORY include/ DESTINATION include)
install(FILES README.md DESTINATION share/${PROJECT_NAME})
install(DIRECTORY config launch rviz docs DESTINATION share/${PROJECT_NAME} PATTERN "__pycache__" EXCLUDE)
ament_export_targets(exploration_targets HAS_LIBRARY_TARGET)
ament_export_dependencies(yaml_cpp_vendor)
# 按验证范围分别注册纯算法测试、归档地图回放，以及带 ROS 话题的集成测试。
if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  find_package(ament_cmake_test REQUIRED)
  find_package(Python3 REQUIRED COMPONENTS Interpreter)
  ament_add_test(test_semantics TIMEOUT 45
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test/test_semantics.py
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  ament_add_test(test_sdf_reference TIMEOUT 30
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test/test_sdf_reference.py
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  ament_add_test(test_reference TIMEOUT 30
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test/test_reference.py
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  ament_add_test(test_ros_safety TIMEOUT 100
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test/test_ros_safety.py
      $<TARGET_FILE:exploration_node> ${CMAKE_CURRENT_SOURCE_DIR}/config/exploration.yaml
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  # Includes real launch, graph serialization and two rounds of map-based frontier checks.
  ament_add_test(test_ros_slam TIMEOUT 210
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/test/test_ros_slam.py
      $<TARGET_FILE:exploration_node> ${CMAKE_CURRENT_SOURCE_DIR}/config/exploration.yaml
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  foreach(replay replay_braking room_replay)
    add_executable(${replay} test/${replay}.cpp)
    target_link_libraries(${replay} exploration_core)
  endforeach()
  set(room_reference "${CMAKE_CURRENT_SOURCE_DIR}/test/fixtures/fortress_room")
  set(room_config "${CMAKE_CURRENT_SOURCE_DIR}/config/exploration.yaml")
  ament_add_test(test_room_west TIMEOUT 120 COMMAND $<TARGET_FILE:room_replay>
    "${room_reference}" "${room_config}" -3.5 0 0 "${CMAKE_CURRENT_BINARY_DIR}/room-west"
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  ament_add_test(test_room_north TIMEOUT 120 COMMAND $<TARGET_FILE:room_replay>
    "${room_reference}" "${room_config}" 2.5 2.5 1.2 "${CMAKE_CURRENT_BINARY_DIR}/room-north"
    GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  set(braking_snapshot "${CMAKE_CURRENT_SOURCE_DIR}/../../exploration_runs/failure-1796377424679128024-9933")
  if(EXISTS "${braking_snapshot}/map_odds.bin")
    ament_add_gtest(test_saved_stack test/test_saved_stack.cpp)
    target_link_libraries(test_saved_stack exploration_core)
    target_compile_definitions(test_saved_stack PRIVATE SAVED_SNAPSHOT="${braking_snapshot}")
    ament_add_test(test_saved_braking TIMEOUT 45 COMMAND $<TARGET_FILE:replay_braking>
      "${braking_snapshot}" 0.30 "${CMAKE_CURRENT_BINARY_DIR}/braking-replay.csv"
      GENERATE_RESULT_FOR_RETURN_CODE_ZERO)
  endif()
  ament_add_gtest(test_slam test/test_slam.cpp)
  target_link_libraries(test_slam exploration_core)
  ament_add_gtest(test_core test/test_core.cpp)
  target_link_libraries(test_core exploration_core)
  ament_add_gtest(test_footprint test/test_footprint.cpp src/footprint.cpp)
  target_link_libraries(test_footprint exploration_core)
  ament_target_dependencies(test_footprint urdf tf2)
  ament_add_gtest(test_scenes test/test_scenes.cpp TIMEOUT 240)
  target_link_libraries(test_scenes exploration_core)
endif()
ament_package()
