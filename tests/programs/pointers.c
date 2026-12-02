#include <stdio.h>

void swap_ints(int *a, int *b) {
  int t = *a;
  *a = *b;
  *b = t;
}

void twice_into(int x, float *out) { *out = x * 2.5; }

int main(void) {
  int a = 5;
  int b = 6;
  swap_ints(&a, &b);
  printf("%d %d\n", a, b);
  swap_ints(&a, &a);
  printf("%d\n", a);
  float f;
  twice_into(3, &f);
  int *p = &b;
  *p += 10;
  p = &a;
  *p = *p * 3;
  printf("%f %d %d\n", f, a, b);
  return 0;
}
