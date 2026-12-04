# generated from ament/cmake/core/templates/nameConfig.cmake.in

# prevent multiple inclusion
if(_autonomous_exploration_CONFIG_INCLUDED)
  # ensure to keep the found flag the same
  if(NOT DEFINED autonomous_exploration_FOUND)
    # explicitly set it to FALSE, otherwise CMake will set it to TRUE
    set(autonomous_exploration_FOUND FALSE)
  elseif(NOT autonomous_exploration_FOUND)
    # use separate condition to avoid uninitialized variable warning
    set(autonomous_exploration_FOUND FALSE)
  endif()
  return()
endif()
set(_autonomous_exploration_CONFIG_INCLUDED TRUE)

# output package information
if(NOT autonomous_exploration_FIND_QUIETLY)
  message(STATUS "Found autonomous_exploration: 0.1.0 (${autonomous_exploration_DIR})")
endif()

# warn when using a deprecated package
if(NOT "" STREQUAL "")
  set(_msg "Package 'autonomous_exploration' is deprecated")
  # append custom deprecation text if available
  if(NOT "" STREQUAL "TRUE")
    set(_msg "${_msg} ()")
  endif()
  # optionally quiet the deprecation message
  if(NOT ${autonomous_exploration_DEPRECATED_QUIET})
    message(DEPRECATION "${_msg}")
  endif()
endif()

# flag package as ament-based to distinguish it after being find_package()-ed
set(autonomous_exploration_FOUND_AMENT_PACKAGE TRUE)

# include all config extra files
set(_extras "ament_cmake_export_targets-extras.cmake;ament_cmake_export_dependencies-extras.cmake")
foreach(_extra ${_extras})
  include("${autonomous_exploration_DIR}/${_extra}")
endforeach()
