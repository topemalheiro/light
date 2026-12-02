#include <stdio.h>

typedef enum { LOW, MID = 5, HIGH } level_t;

char *name_of(level_t level) {
  switch (level) {
  case LOW:
    return "low, quiet";
  case MID:
  case HIGH:
    return "loud";
  default:
    return "";
  }
}

char *pick(int n, char *yes, char *no) {
  if (n > 2) {
    return yes;
  }
  return no;
}

int main(void) {
  char *title = "Sneklang v2";
  char grade = 'B';
  printf("%s\n", title);
  printf("%s / %s / [%s]\n", name_of(LOW), name_of(HIGH), name_of((level_t)7));
  printf("grade %c, next %c\n", grade, grade + 1);
  char *s = pick(3, "yes", "no");
  printf("%s %s\n", s, pick(1, "yes", "no"));
  title = "renamed";
  printf("%s %d%%\n", title, 50);
  return 0;
}
