#pragma once
#include <chrono>
#include <algorithm>
#include <condition_variable>
#include <deque>
#include <mutex>
#include <optional>
#include <stdexcept>

namespace scope {
template <class T>
class BoundedQueue {
 public:
  explicit BoundedQueue(size_t capacity, size_t reserve = 0)
      : capacity_(capacity), reserve_(reserve) {
    if (!capacity) throw std::invalid_argument("zero queue capacity");
  }
  void push(T value, bool urgent = false) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (closed_) return;
    // Coalesce older ordinary snapshots before promoting a fault so that
    // application sequences on the wire always remain increasing.
    if (urgent && reserve_) {
      dropped_ += items_.size();
      items_.clear();
      if (priority_.size() == reserve_) {
        priority_.pop_front();
        ++urgent_dropped_;
      }
      priority_.push_back(std::move(value));
      ready_.notify_one();
      return;
    }
    if (items_.size() == capacity_) {
      items_.pop_front();
      ++dropped_;
    }
    items_.push_back(std::move(value));
    ready_.notify_one();
  }
  // Receiver-side FIFO must preserve relative connection/event order. Only
  // search for a disposable item under actual overload.
  template <class Disposable>
  void push_preserving(T value, Disposable disposable) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (closed_) return;
    if (items_.size() == capacity_) {
      ++dropped_;
      auto it = std::find_if(items_.begin(), items_.end(), disposable);
      if (it != items_.end())
        items_.erase(it);
      else if (disposable(value))
        return;
      else
        items_.pop_front();
    }
    items_.push_back(std::move(value));
    ready_.notify_one();
  }
  std::optional<T> pop(std::chrono::milliseconds wait) {
    std::unique_lock<std::mutex> lock(mutex_);
    ready_.wait_for(lock, wait, [&] { return closed_ || !priority_.empty() || !items_.empty(); });
    if (!priority_.empty()) {
      T item = std::move(priority_.front());
      priority_.pop_front();
      return item;
    }
    if (items_.empty()) return {};
    T item = std::move(items_.front());
    items_.pop_front();
    return item;
  }
  void close() {
    std::lock_guard<std::mutex> lock(mutex_);
    closed_ = true;
    ready_.notify_all();
  }
  std::pair<size_t, uint64_t> stats() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return {items_.size() + priority_.size(), dropped_};
  }
  uint64_t priority_dropped() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return urgent_dropped_;
  }

 private:
  const size_t capacity_, reserve_;
  mutable std::mutex mutex_;
  std::condition_variable ready_;
  std::deque<T> items_, priority_;
  uint64_t urgent_dropped_ = 0;
  uint64_t dropped_ = 0;
  bool closed_ = false;
};
}  // namespace scope
