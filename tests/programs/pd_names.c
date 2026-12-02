// functions named like Pd objects ([swap], [max], [f]), each called from two places, so
// each gets its own file; file-level statics and a global set when the program starts
#include <stdio.h>

static int calls = 0;
int total = 10;

int max(int a, int b) {
  calls++;
  return a > b ? a : b;
}

int swap(int x) {
  calls++;
  return x * -1;
}

int f(int v) {
  return max(v, 0) + swap(v);
}

int main(void) {
  printf("%d %d\n", max(3, 9), max(7, 2));
  printf("%d %d\n", swap(4), swap(-5));
  printf("%d %d\n", f(6), f(-6));
  printf("calls %d total %d\n", calls, total);
  return 0;
}
