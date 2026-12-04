#----------------------------------------------------------------
# Generated CMake target import file for configuration "RelWithDebInfo".
#----------------------------------------------------------------

# Commands may need to know the format version.
set(CMAKE_IMPORT_FILE_VERSION 1)

# Import target "autonomous_exploration::exploration_core" for configuration "RelWithDebInfo"
set_property(TARGET autonomous_exploration::exploration_core APPEND PROPERTY IMPORTED_CONFIGURATIONS RELWITHDEBINFO)
set_target_properties(autonomous_exploration::exploration_core PROPERTIES
  IMPORTED_LINK_INTERFACE_LANGUAGES_RELWITHDEBINFO "CXX"
  IMPORTED_LOCATION_RELWITHDEBINFO "${_IMPORT_PREFIX}/lib/libexploration_core.a"
  )

list(APPEND _IMPORT_CHECK_TARGETS autonomous_exploration::exploration_core )
list(APPEND _IMPORT_CHECK_FILES_FOR_autonomous_exploration::exploration_core "${_IMPORT_PREFIX}/lib/libexploration_core.a" )

# Commands beyond this point should not need to know the version.
set(CMAKE_IMPORT_FILE_VERSION)
