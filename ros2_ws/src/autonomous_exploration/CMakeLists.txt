cmake_minimum_required(VERSION 3.8)
project(autonomous_exploration)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()
find_package(ament_cmake REQUIRED)
find_package(yaml_cpp_vendor REQUIRED)
find_package(yaml-cpp REQUIRED)
foreach(dependency rclcpp sensor_msgs nav_msgs geometry_msgs visualization_msgs std_msgs std_srvs tf2 tf2_ros tf2_geometry_msgs urdf)
  find_package(${dependency} REQUIRED)
endforeach()
add_library(exploration_core
  src/types.cpp src/sensors.cpp src/grid.cpp src/navigation.cpp src/perception.cpp src/topology.cpp src/explorer.cpp src/save.cpp src/recovery.cpp)
target_include_directories(exploration_core PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include>)
target_link_libraries(exploration_core yaml-cpp)
add_executable(exploration_node src/ros_node.cpp src/ros_scan.cpp src/ros_control.cpp
  src/ros_output.cpp src/footprint.cpp src/main.cpp)
target_link_libraries(exploration_node exploration_core)
ament_target_dependencies(exploration_node rclcpp sensor_msgs nav_msgs geometry_msgs visualization_msgs std_msgs std_srvs tf2 tf2_ros tf2_geometry_msgs urdf)
install(TARGETS exploration_node DESTINATION lib/${PROJECT_NAME})
install(PROGRAMS scripts/imu_odometry.py DESTINATION lib/${PROJECT_NAME})
install(TARGETS exploration_core EXPORT exploration_targets ARCHIVE DESTINATION lib LIBRARY DESTINATION lib)
install(DIRECTORY include/ DESTINATION include)
install(FILES README.md DESTINATION share/${PROJECT_NAME})
install(DIRECTORY config launch rviz docs DESTINATION share/${PROJECT_NAME} PATTERN "__pycache__" EXCLUDE)
ament_export_targets(exploration_targets HAS_LIBRARY_TARGET)
ament_export_dependencies(yaml_cpp_vendor)
if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  find_package(ament_cmake_test REQUIRED)
  find_package(Python3 REQUIRED COMPONENTS Interpreter)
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
  ament_add_gtest(test_core test/test_core.cpp)
  target_link_libraries(test_core exploration_core)
  ament_add_gtest(test_footprint test/test_footprint.cpp src/footprint.cpp)
  target_link_libraries(test_footprint exploration_core)
  ament_target_dependencies(test_footprint urdf tf2)
  ament_add_gtest(test_scenes test/test_scenes.cpp TIMEOUT 240)
  target_link_libraries(test_scenes exploration_core)
endif()
ament_package()
