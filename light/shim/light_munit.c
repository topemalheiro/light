/* light_munit.c: what light/shim/munit.h declares, for the native (gcc) reference run.
 *
 * cbuild.lesson_build() links this file into every lesson it builds. Each check prints one
 * line to stdout, the line the generated patch prints through [print test], so the native
 * run and the Pd run can be compared line by line (light/normalise.py):
 *     test: RUN test_new_coordinate1
 *     test: PASS c.x == 1 (should set x)
 *     test: FAIL c.y == 2 (should set y)
 * A failed check doesn't end its test: the patch carries on after one too. (The lesson
 * harness, scripts/lesson-harness/munit.h, leaves the test case at its first failure.)
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "munit.h"

/* In the native run stdout is a pipe, so the C library would keep the program's lines in
 * its buffer and lose them if a sanitizer stopped the program. Line buffering hands each
 * line over as it is printed, the way a terminal shows it. */
__attribute__((constructor)) static void light_line_buffered(void) {
  setvbuf(stdout, NULL, _IOLBF, 0);
}

static void light_report(int ok, const char *what, const char *message) {
  const char *verdict = ok ? "PASS" : "FAIL";
  if (what == NULL) {
    what = "";
  }
  if (message != NULL && message[0] != '\0') {
    printf("test: %s %s (%s)\n", verdict, what, message);
  } else {
    printf("test: %s %s\n", verdict, what);
  }
  fflush(stdout);
}

void light_assert(int ok, const char *what, const char *message) {
  light_report(ok != 0, what, message);
}

/* The harness's munit_assert_double_equal: a and b are equal when they differ by at most
 * one part per million of the larger of 1, |a| and |b|. munit.h passes precision 6, which
 * gives exactly that rule; another precision moves the 1e-6 to 10^-precision. */
void light_assert_near(double a, double b, int precision, const char *what,
                       const char *message) {
  double scale = fmax(1.0, fmax(fabs(a), fabs(b)));
  light_report(fabs(a - b) <= pow(10.0, -precision) * scale, what, message);
}

/* strcmp, like the harness's munit_assert_string_equal, where a NULL string never passes.
 * want_equal 0 is munit_assert_string_not_equal. */
void light_assert_str(const char *a, const char *b, int want_equal, const char *what,
                      const char *message) {
  int ok = a != NULL && b != NULL && (strcmp(a, b) == 0) == (want_equal != 0);
  light_report(ok, what, message);
}

/* Is name one of the comma-separated names in LIGHT_TESTS? (No LIGHT_TESTS: every test.)
 * light --main sets it when the patch keeps only the tests that reach the chosen file. */
static int light_wanted(const char *name) {
  const char *list = getenv("LIGHT_TESTS");
  if (list == NULL || name == NULL) {
    return 1;
  }
  size_t n = strlen(name);
  for (const char *p = list; *p != '\0';) {
    const char *end = strchr(p, ',');
    size_t len = end != NULL ? (size_t)(end - p) : strlen(p);
    if (len == n && strncmp(p, name, n) == 0) {
      return 1;
    }
    p += len + (end != NULL ? 1 : 0);
  }
  return 0;
}

/* Runs every test in the order main() lists them, RUN and SUBMIT alike, until the
 * munit_null_test that ends the list. */
int munit_suite_main(MunitSuite *suite, void *user_data, int argc, char *argv[]) {
  (void)user_data;
  (void)argc;
  (void)argv;
  if (suite == NULL || suite->tests == NULL) {
    return 0;
  }
  for (MunitTest *test = suite->tests; test->fn != NULL; test++) {
    if (!light_wanted(test->fn_name)) {
      continue;
    }
    printf("test: RUN %s\n", test->fn_name != NULL ? test->fn_name : "?");
    fflush(stdout);
    test->fn();
  }
  return 0;
}
