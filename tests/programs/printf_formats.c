// printf's widths, precisions and other conversions, and strings with Pd's special characters
#include <stdio.h>

int main(void) {
  int n = 42;
  float x = 3.14159f;
  double y = 0.5;
  char c = 'k';
  char *s = "ab";
  printf("[%5d][%-3d][%03d][%+d]\n", n, n, n, n);
  printf("[%.2f][%8.3f][%f][%e]\n", x, x, y, y);
  printf("[%x][%X][%c][%3c][%5s][%-4s][%5s]\n", n, 255, c, c, s, s, "lit");
  printf("%d items, %.1f%% done\n", n, y * 100);
  char *a = "a;b";
  char *b = "a,b";
  char *d = "x\\y";
  char *e = "{ok}";
  printf("%s|%s|%s|%s|50%%\n", a, b, d, e);
  printf("back\\slash %d\n", n);
  return 0;
}
