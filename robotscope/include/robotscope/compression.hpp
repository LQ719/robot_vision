#pragma once

#include <stdexcept>
#include <string>

#ifdef ROBOTSCOPE_ZLIB
#include <zlib.h>
#endif

namespace scope {
// Negotiate via Hello/Pong. A zero prefix cannot start a JSON object.
#ifdef ROBOTSCOPE_ZLIB
inline constexpr const char* codec = "zlib-1";
#else
inline constexpr const char* codec = "";
#endif

inline void compress_body(std::string& body) {
#ifdef ROBOTSCOPE_ZLIB
  if (body.size() < 1024) return;
  uLongf size = compressBound(body.size());
  std::string tmp(size + 1, '\0');
  if (compress2(reinterpret_cast<Bytef*>(tmp.data() + 1), &size,
                reinterpret_cast<const Bytef*>(body.data()), body.size(),
                Z_BEST_SPEED) == Z_OK &&
      size + 1 < body.size()) {
    tmp.resize(size + 1);
    body.swap(tmp);
  }
#else
  (void)body;
#endif
}
inline void expand_body(std::string& body, size_t bound) {
#ifdef ROBOTSCOPE_ZLIB
  if (body.empty() || body.front() != 0) return;
  uLongf size = bound;
  std::string tmp(size, '\0');
  if (uncompress(reinterpret_cast<Bytef*>(tmp.data()), &size,
                 reinterpret_cast<const Bytef*>(body.data() + 1),
                 body.size() - 1) != Z_OK)
    throw std::runtime_error("invalid compressed body");
  tmp.resize(size);
  body.swap(tmp);
#else
  (void)body;
  (void)bound;
#endif
}
}  // namespace scope
