// comparing the addresses of variables: Light works these out when it translates
#include <stdio.h>

struct point {
  int x;
  int y;
};

int main(void) {
  int a = 1;
  int b = 2;
  struct point p = {1, 2};
  struct point q = p;
  printf("%d %d\n", &a != &b, &p == &q);
  if (&p != &q) {
    printf("p and q are two structs\n");
  }
  return 0;
}
