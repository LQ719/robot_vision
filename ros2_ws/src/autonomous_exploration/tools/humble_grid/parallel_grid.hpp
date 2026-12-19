#pragma once

// Optional SLAM Toolbox 2.6.10 build. This is called only inside its mapper lock.
#include <karto_sdk/Karto.h>
#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <future>
#include <memory>
#include <stdexcept>

namespace ae_humble {
// Karto's AddScan updates two integer counters per cell. Reduce the counters
// before Karto applies its occupancy thresholds. No result survives the call
// except the single grid returned to the existing SLAM Toolbox publisher.
class ParallelGrid final : public karto::OccupancyGrid {
  using Base = karto::OccupancyGrid;
  using Scans = karto::LocalizedRangeScanVector;
  using Ptr = std::unique_ptr<ParallelGrid>;
  using Clock = std::chrono::steady_clock;
  static constexpr std::size_t workers = 4;

  using Base::Base;

  void merge(const ParallelGrid& part) {
    auto* pass = m_pCellPassCnt->GetDataPointer();
    auto* hits = m_pCellHitsCnt->GetDataPointer();
    const auto* add_pass = part.m_pCellPassCnt->GetDataPointer();
    const auto* add_hits = part.m_pCellHitsCnt->GetDataPointer();
    for (int i = 0; i < GetDataSize(); ++i) {
      pass[i] += add_pass[i];
      hits[i] += add_hits[i];
    }
  }

public:
  static Base* build(const Scans& scans, double resolution, kt_int32u min_pass, double threshold) {
    const auto serial = [&] { return Base::CreateFromScans(scans, resolution, min_pass, threshold); };
    if (scans.size() < 256) return serial();
    const auto start = Clock::now();
    kt_int32s width, height;
    karto::Vector2<double> offset;
    // Also forces Karto to finish any lazy sensor/point cache updates serially.
    ComputeDimensions(scans, resolution, width, height, offset);
    if (width <= 0 || height <= 0 || static_cast<int64_t>(width) * height > 1024 * 1024)
      return serial();
    auto accumulate = [&](std::size_t index) {
      const auto begin = scans.begin() + scans.size() * index / workers;
      const auto end = scans.begin() + scans.size() * (index + 1) / workers;
      auto grid = std::make_unique<ParallelGrid>(width, height, offset, resolution);
      grid->SetMinPassThrough(min_pass);
      grid->SetOccupancyThreshold(threshold);
      grid->CreateFromScans(Scans(begin, end));
      return grid;
    };
    Ptr result;
    try {
      // The caller handles one partition. Futures join on exceptions before the
      // caller releases the mapper lock or the input scan pointers can change.
      std::array<std::future<Ptr>, workers - 1> jobs;
      for (std::size_t i = 0; i < jobs.size(); ++i)
        jobs[i] = std::async(std::launch::async, accumulate, i);
      result = accumulate(jobs.size());
      for (auto& job : jobs) result->merge(*job.get());
      result->Update();
    } catch (const std::system_error&) {
      result.reset();
      return serial();
    } catch (const std::bad_alloc&) {
      result.reset();
      return serial();
    }
    // Differential replay is explicitly enabled only in an isolated ROS domain.
    if (std::getenv("AE_KARTO_VERIFY")) {
      const auto mid = Clock::now();
      std::unique_ptr<Base> expected(serial());
      const auto end = Clock::now();
      if (!expected || expected->GetWidth() != width || expected->GetHeight() != height ||
          expected->GetCoordinateConverter()->GetOffset() != offset ||
          expected->GetDataSize() != result->GetDataSize() ||
          std::memcmp(expected->GetDataPointer(), result->GetDataPointer(), result->GetDataSize()))
        throw std::runtime_error("Karto parallel occupancy grid differs from reference");
      std::fprintf(stderr, "Karto verified %zu scans %dx%d parallel_ms=%.2f serial_ms=%.2f\n",
                   scans.size(), width, height,
                   std::chrono::duration<double,std::milli>(mid-start).count(),
                   std::chrono::duration<double,std::milli>(end-mid).count());
    }
    return result.release();
  }
};
}  // namespace ae_humble
