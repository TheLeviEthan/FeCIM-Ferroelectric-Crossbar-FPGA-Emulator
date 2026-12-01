# FeCIM C++ reference model (Lane C)
#
# Dependency-free C++17 by design (model-verification-design §4.2): the same
# core is later wrapped by pybind11 for the `sim` backend and linked into the
# Verilator co-sim harness, so it must build anywhere with only a compiler.
#
# CI:  cmake -S model -B build && cmake --build build && ./build/model_tests

cmake_minimum_required(VERSION 3.16)
project(fecim_model VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

if(MSVC)
    set(FECIM_WARNINGS /W4 /permissive-)
else()
    set(FECIM_WARNINGS -Wall -Wextra -Wpedantic -Wconversion -Wsign-conversion)
endif()

# ---- core library ---------------------------------------------------------
add_library(fecim_model
    src/primitives.cpp
    src/write_path.cpp
    src/model_ideal.cpp
    src/read_path.cpp
    src/model_exact.cpp
)
target_include_directories(fecim_model PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_compile_options(fecim_model PRIVATE ${FECIM_WARNINGS})

# ---- unit tests -----------------------------------------------------------
# No test framework dependency: tests/test_harness.h is ~60 lines.
add_executable(model_tests
    tests/test_main.cpp
    tests/test_primitives.cpp
    tests/test_write_path.cpp
    tests/test_write_path_d2d_stuck.cpp
    tests/test_read_path.cpp
    tests/test_model_ideal.cpp
    tests/test_model.cpp
    tests/test_model_step.cpp
    tests/test_mac_lane_vectors.cpp
    tests/test_write_path_vectors.cpp
    tests/test_read_path_vectors.cpp
)
target_link_libraries(model_tests PRIVATE fecim_model)
target_compile_options(model_tests PRIVATE ${FECIM_WARNINGS})
# Shared golden vectors are read in place from tb/golden/, never copied into
# the build, so a stale copy can't pass. Used by test_mac_lane_vectors.cpp
# test_write_path_vectors.cpp and test_read_path_vectors.cpp.
target_compile_definitions(model_tests PRIVATE
    FECIM_GOLDEN_DIR="${CMAKE_CURRENT_SOURCE_DIR}/../tb/golden")

# Keep the binary at build/model_tests (CI path) on multi-config generators too.
set_target_properties(model_tests PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}
    RUNTIME_OUTPUT_DIRECTORY_DEBUG ${CMAKE_BINARY_DIR}
    RUNTIME_OUTPUT_DIRECTORY_RELEASE ${CMAKE_BINARY_DIR})

# ---- pre-alpha demo -------------------------------------------------------
# ./build/fecim_demo [seed]: clean path bit-exact vs model_ideal, then the
# error conductance quantization introduces at N levels.
add_executable(fecim_demo examples/demo_mvm.cpp)
target_link_libraries(fecim_demo PRIVATE fecim_model)
target_compile_options(fecim_demo PRIVATE ${FECIM_WARNINGS})
set_target_properties(fecim_demo PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}
    RUNTIME_OUTPUT_DIRECTORY_DEBUG ${CMAKE_BINARY_DIR}
    RUNTIME_OUTPUT_DIRECTORY_RELEASE ${CMAKE_BINARY_DIR})

# ---- ModelExact behind the wire protocol (C8) --------------------------------
# ./build/fecim_wire_model: request frames on stdin, reply frames on stdout,
# through the same VirtualBoard run_top checks the RTL against. The host
# driver talks to it over a pipe (sw/examples/check_hw_vs_model.py).
add_executable(fecim_wire_model tools/fecim_wire_model.cpp)
target_link_libraries(fecim_wire_model PRIVATE fecim_model)
target_compile_options(fecim_wire_model PRIVATE ${FECIM_WARNINGS})
set_target_properties(fecim_wire_model PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}
    RUNTIME_OUTPUT_DIRECTORY_DEBUG ${CMAKE_BINARY_DIR}
    RUNTIME_OUTPUT_DIRECTORY_RELEASE ${CMAKE_BINARY_DIR})

enable_testing()
add_test(NAME model_tests COMMAND model_tests)
