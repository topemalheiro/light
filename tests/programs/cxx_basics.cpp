#include <cstdio>

namespace snek {
int max_memory(int threads, int per_thread) { return threads * per_thread; }
const char *language() { return "Sneklang"; }
} // namespace snek

namespace pd {
int max_memory(int, int) { return 0; }
} // namespace pd

int bytes_needed(int value) { return sizeof(value); }
int bytes_needed(double value) { return sizeof(value); }
int bytes_needed(const char *text) { return 7; }

bool allowed(int premium, int reputation, bool two_factor) {
  return premium || (reputation >= 100 && two_factor);
}

int main() {
  printf("%d %d %s\n", snek::max_memory(4, 512), pd::max_memory(4, 512), snek::language());
  printf("%d %d %d %d\n", bytes_needed(42), bytes_needed(3.5), bytes_needed("hi"), bytes_needed('A'));
  bool ok = allowed(false, 150, true);
  printf("%d %d %d\n", ok, allowed(true, 0, false), !!allowed(false, 50, true));
  return 0;
}
