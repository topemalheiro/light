#include <stdio.h>

typedef enum { RED, GREEN = 5, BLUE } color_t;
typedef enum { BIG = 123412341234, BIGGER } big_t;

int score(color_t c) {
  switch (c) {
  case RED:
    return 1;
  case GREEN:
  case BLUE:
    return 2;
  default:
    return 0;
  }
}

int falls(int n) {
  int total = 0;
  switch (n * 2) {
  case 2:
    total += 10;
  case 4:
    total += 100;
    break;
  case 6:
    total += 1000;
    break;
  default:
    total = -1;
  }
  return total;
}

int main(void) {
  color_t c = BLUE;
  printf("%d %d %d\n", RED, GREEN, c);
  printf("%d %d %d %d\n", score(RED), score(GREEN), score(BLUE), score((color_t)9));
  printf("%d %d %d %d\n", falls(1), falls(2), falls(3), falls(4));
  printf("%zu %zu\n", sizeof(color_t), sizeof(big_t));
  return 0;
}
