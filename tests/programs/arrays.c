#include <stdio.h>

void fill(int data[], int n, int value) {
  for (int i = 0; i < n; i++) {
    data[i] = value + i;
  }
}

int sum(int data[], int n) {
  int total = 0;
  for (int i = 0; i < n; i++) {
    total += data[i];
  }
  return total;
}

void bump_then_sum(int data[8], int n, int *out_unused_name_is_array) {
  data[0] += 100;
  data[n - 1]++;
  out_unused_name_is_array[0] = sum(data, n);
}

int main(void) {
  int a[5] = {43, 67, 89};
  int zeros[4] = {0};
  float halves[3] = {0.5, 1.5, 2.5};
  int len = sizeof(a) / sizeof(a[0]);
  printf("%d %d %d %d %d len %d size %zu\n", a[0], a[1], a[2], a[3], a[4], len, sizeof(a));
  printf("%d %f\n", zeros[3], halves[1] + halves[2]);
  int i = 2;
  a[i * 2] = a[i] - a[0];
  printf("a[4] = %d\n", a[4]);
  fill(zeros, 4, 10);
  printf("%d %d %d\n", zeros[0], zeros[3], sum(zeros, 4));
  int result[1] = {0};
  bump_then_sum(zeros, 4, result);
  printf("%d %d %d\n", zeros[0], zeros[3], result[0]);
  return 0;
}
