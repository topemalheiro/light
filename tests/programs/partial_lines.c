// printfs that write a line in pieces: Light keeps the unfinished line until a \n ends it
#include <stdio.h>

void two_lines(void);

void show_row(int n) {
  printf("row %d:", n);
  for (int i = 1; i <= n; i++) {
    printf(" %d", i * n);
  }
  printf("\n");
}

int main(void) {
  show_row(3);
  show_row(1);
  printf("glued");
  printf("-together %s|", "a b");
  printf("%.1f\n", 2.25);
  printf("plain %d\n", 7);
  two_lines();
  return 0;
}

// a printf of several lines, in a program that has the pieces above
void two_lines(void) {
  printf("first %d\nsecond\n", 1);
}
