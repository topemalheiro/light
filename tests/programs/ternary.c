#include <stdio.h>

int bump(int x) { return x + 100; }

int main(void) {
  for (int i = 1; i <= 3; i++) {
    printf("thread %d is %s\n", i, i % 2 == 0 ? "even" : "odd");
  }
  int n = 7;
  int big = n > 5 ? bump(n) : n - 1;
  float half = n ? n / 2.0 : 0;
  printf("%d %f %d\n", big, half, (n < 3 ? 1 : n < 9 ? 2 : 3) * 10);
  return 0;
}
