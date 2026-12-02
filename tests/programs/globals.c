#include <stdio.h>

int calls = 0;
float scale = 1.5;
int table[4] = {10, 20, 30};
char *banner = "Sneklang";

int next_id(void) {
  static int last = 100;
  last += 1;
  calls++;
  return last;
}

void fill(void) {
  for (int i = 0; i < 4; i++) {
    table[i] = table[i] + i;
  }
}

int main(void) {
  int a = next_id();
  int b = next_id();
  fill();
  printf("%d %d %d %s\n", a, b, calls, banner);
  printf("%d %d %d %d %f\n", table[0], table[1], table[2], table[3], scale * 2);
  banner = "renamed";
  printf("%s %d\n", banner, next_id());
  return 0;
}
