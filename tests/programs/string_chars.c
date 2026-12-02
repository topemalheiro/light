#include <stdio.h>
#include <string.h>

int count_chars(const char *text) {
  int count = 0;
  while (text[count] != '\0') {
    count++;
  }
  return count;
}

int vowels(char *s) {
  int n = 0;
  int len = strlen(s);
  for (int i = 0; i < len; i++) {
    char c = s[i];
    if (c == 'a' || c == 'e' || c == 'i' || c == 'o' || c == 'u') {
      n++;
    }
  }
  return n;
}

int main(void) {
  char *word = "Sneklang rules";
  printf("%d %d %d\n", count_chars(word), (int)strlen(word), count_chars(""));
  printf("%c%c %d\n", word[0], word[9], vowels(word));
  return 0;
}
