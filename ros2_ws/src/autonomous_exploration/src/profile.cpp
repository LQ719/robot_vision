#include "profile.hpp"

#include "robotscope/realtime.hpp"
#include "robotscope/trace.hpp"

namespace ae::profile {
namespace {
rs_trace::Publisher& output() {
  static rs_trace::Publisher publisher;
  return publisher;
}
thread_local Scope* top = nullptr;
// controlTick is in a mutually exclusive callback group. Worker OS threads may
// change.
rs_trace::Cycle control;
}  // namespace
void initialize() noexcept { (void)output(); }
bool enabled() noexcept { return output().enabled(); }
Scope::Scope(const char* label, const char* pipe, int64_t begin) noexcept
    : stage(label), pipeline(pipe) {
  if (!enabled()) return;
  start = begin ? begin : now();
  parent = top;
  top = this;
  id = output().next();
  sequence = parent ? parent->sequence : id;
}
void Scope::add(const char* key, double value) noexcept {
  if (!id) return;
  for (auto& f : fields)
    if (!f.key) {
      f = {key, value};
      return;
    }
}
void Scope::interval(const char* name, int64_t begin, int64_t stop,
                     const char* channel) noexcept {
  if (id && begin > 0 && begin <= stop)
    output().record(
        {channel ? channel : pipeline, name, sequence, begin, stop, id});
}
void Scope::finish(int64_t at) noexcept {
  if (!id || end) return;
  end = at;
  top = parent;
  if (period) control.sample(*this, period);
  rs_trace::Event e{
      pipeline, stage, sequence, start, end, parent ? parent->id : 0, id};
  for (auto& f : fields)
    if (f.key) e.add(f.key, f.value);
  output().record(e);
}
Scope::~Scope() {
  if (id && !end) finish(now());
}
}  // namespace ae::profile
