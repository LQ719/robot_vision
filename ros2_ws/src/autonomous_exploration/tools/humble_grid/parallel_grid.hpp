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
#include <vector>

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

  // A stationary robot can generate thousands of scans from one grid cell.
  // Karto projects the endpoints first. Identical integer endpoints visit
  // exactly the same cells, even when the floating point ranges differ.
  struct Repeats final : karto::Functor {
    kt_int32u* pass = nullptr;
    kt_int32u extra = 0;
    void operator()(kt_int32u i) override { pass[i] += extra; }
  };
  std::vector<kt_int32u> counts_;
  std::vector<kt_int32s> touched_;
  karto::Vector2<kt_int32s> origin_;

  void flushRays() {
    Repeats repeats;
    repeats.pass = m_pCellPassCnt->GetDataPointer();
    for (auto i : touched_) {
      const auto end = m_pCellPassCnt->IndexToGrid(i);
      repeats.extra = counts_[i] - 1;
      // TraceLine increments each visited cell once before invoking the functor.
      m_pCellPassCnt->TraceLine(origin_.GetX(), origin_.GetY(), end.GetX(), end.GetY(),
                                repeats.extra ? &repeats : nullptr);
      counts_[i] = 0;
    }
    touched_.clear();
  }

  kt_bool RayTrace(const karto::Vector2<kt_double>& from, const karto::Vector2<kt_double>& to,
                   kt_bool hit, kt_bool update) override {
    if (counts_.empty() || update) return Base::RayTrace(from, to, hit, update);
    const auto end = m_pCellPassCnt->WorldToGrid(to);
    if (!m_pCellPassCnt->IsValidGridIndex(end))
      return Base::RayTrace(from, to, hit, false);
    const auto start = m_pCellPassCnt->WorldToGrid(from);
    if (!touched_.empty() && start != origin_) flushRays();
    origin_ = start;
    const auto i = m_pCellPassCnt->GridIndex(end, false);
    if (counts_[i]++ == 0) touched_.push_back(i);
    // A hit contributes one extra pass plus one hit, independently of other
    // rays ending in that cell (which may be clipped at the range threshold).
    if (hit) {
      ++m_pCellPassCnt->GetDataPointer()[i];
      ++m_pCellHitsCnt->GetDataPointer()[i];
    }
    return true;
  }

  void accumulateScans(const Scans& scans) {
    counts_.resize(GetDataSize());
    // Keep the original counter initialization and range checks.
    Base::CreateFromScans(scans);
    counts_.clear();
  }

  void Update() override {
    if (!touched_.empty()) flushRays();
    Base::Update();
  }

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
      grid->accumulateScans(Scans(begin, end));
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
      // Karto exposes the reference counters through protected accessors.
      const auto passes = &ParallelGrid::GetCellPassCounts;
      const auto hits = &ParallelGrid::GetCellHitsCounts;
      const auto equalCounts = [](const auto* a, const auto* b) {
        return a->GetDataSize() == b->GetDataSize() &&
               !std::memcmp(a->GetDataPointer(), b->GetDataPointer(),
                            a->GetDataSize() * sizeof(kt_int32u));
      };
      if (!expected || expected->GetWidth() != width || expected->GetHeight() != height ||
          expected->GetCoordinateConverter()->GetOffset() != offset ||
          expected->GetDataSize() != result->GetDataSize() ||
          !equalCounts((expected.get()->*passes)(), result->GetCellPassCounts()) ||
          !equalCounts((expected.get()->*hits)(), result->GetCellHitsCounts()) ||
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
