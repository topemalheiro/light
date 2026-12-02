/* Light's stand-in for the lesson harness's munit.h.
 *
 * Light puts this folder before the harness (Training Code/scripts/lesson-harness) on the
 * include path, so a lesson's main.c, its munit tests, becomes plain C:
 * - each munit_case(MODE, name, { ... }) is an ordinary function, tagged with
 *   annotate("light.test.MODE"), which Light reads through libclang;
 * - each assert is a call to light_assert*(), which Light turns into [c.assert] boxes.
 *
 * light_munit.c implements these for the native (gcc) reference run. It prints the same
 * lines the generated patch prints, so the two can be compared line by line:
 *     test: RUN test_new_coordinate1
 *     test: PASS c.x == 1 (should set x)
 *     test: FAIL c.y == 2 (should set y)
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif
void light_assert(int ok, const char *what, const char *message);
void light_assert_near(double a, double b, int precision, const char *what, const char *message);
void light_assert_str(const char *a, const char *b, int want_equal, const char *what,
                      const char *message);
#ifdef __cplusplus
}
#endif

#define LIGHT_MSG(...) ("" __VA_ARGS__)

/* Only libclang needs the tag; gcc would warn that it ignores 'annotate'. */
#if defined(__clang__)
#define LIGHT_TEST_TAG(mode) __attribute__((annotate("light.test." #mode)))
#else
#define LIGHT_TEST_TAG(mode)
#endif

/* The ';' after munit_case(...) in main.c ends the extern declaration. */
#define munit_case(mode, name, ...)                                                       \
  LIGHT_TEST_TAG(mode) void name(void) __VA_ARGS__ extern int light_case_end_

#define LIGHT_OP(a, op, b, ...) light_assert((a) op (b), #a " " #op " " #b, LIGHT_MSG(__VA_ARGS__))

#define munit_assert_int(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_uint(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_long(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_ulong(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_llong(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_ullong(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_size(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_char(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_float(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_double(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_int8(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_uint8(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_int16(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_uint16(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_int32(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_uint32(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)
#define munit_assert_ptr(a, op, b, ...) LIGHT_OP(a, op, b, __VA_ARGS__)

#define munit_assert_true(x, ...) light_assert(!!(x), #x, LIGHT_MSG(__VA_ARGS__))
#define munit_assert_false(x, ...) light_assert(!(x), "!(" #x ")", LIGHT_MSG(__VA_ARGS__))
#define munit_assert_null(p, ...) light_assert((p) == NULL, #p " == NULL", LIGHT_MSG(__VA_ARGS__))
#define munit_assert_not_null(p, ...) light_assert((p) != NULL, #p " != NULL", LIGHT_MSG(__VA_ARGS__))
#define munit_assert_ptr_equal(a, b, ...) LIGHT_OP(a, ==, b, __VA_ARGS__)
#define munit_assert_ptr_not_equal(a, b, ...) LIGHT_OP(a, !=, b, __VA_ARGS__)
/* boot.dev's double_equal takes the message as its third argument, not munit's precision
 * (the lessons write munit_assert_double_equal(result, 1.9, "result must be 1.9")), and the
 * harness counts values within one part per million as equal: precision 6. */
#define munit_assert_double_equal(a, b, ...)                                              \
  light_assert_near((a), (b), 6, #a " == " #b, LIGHT_MSG(__VA_ARGS__))
#define munit_assert_float_equal(a, b, precision, ...)                                    \
  light_assert_near((a), (b), (precision), #a " == " #b, LIGHT_MSG(__VA_ARGS__))
#define munit_assert_string_equal(a, b, ...)                                              \
  light_assert_str((a), (b), 1, #a " == " #b, LIGHT_MSG(__VA_ARGS__))
#define munit_assert_string_not_equal(a, b, ...)                                          \
  light_assert_str((a), (b), 0, #a " != " #b, LIGHT_MSG(__VA_ARGS__))

#define assert_int munit_assert_int
#define assert_uint munit_assert_uint
#define assert_long munit_assert_long
#define assert_ulong munit_assert_ulong
#define assert_llong munit_assert_llong
#define assert_ullong munit_assert_ullong
#define assert_size munit_assert_size
#define assert_char munit_assert_char
#define assert_float munit_assert_float
#define assert_double munit_assert_double
#define assert_int8 munit_assert_int8
#define assert_uint8 munit_assert_uint8
#define assert_int16 munit_assert_int16
#define assert_uint16 munit_assert_uint16
#define assert_int32 munit_assert_int32
#define assert_uint32 munit_assert_uint32
#define assert_ptr munit_assert_ptr
#define assert_true munit_assert_true
#define assert_false munit_assert_false
#define assert_null munit_assert_null
#define assert_not_null munit_assert_not_null
#define assert_ptr_equal munit_assert_ptr_equal
#define assert_ptr_not_equal munit_assert_ptr_not_equal
#define assert_double_equal munit_assert_double_equal
#define assert_float_equal munit_assert_float_equal
#define assert_string_equal munit_assert_string_equal
#define assert_string_not_equal munit_assert_string_not_equal

typedef struct {
  const char *name;
  void (*fn)(void);
  const char *fn_name;
} MunitTest;

typedef struct {
  const char *prefix;
  MunitTest *tests;
} MunitSuite;

#define munit_test(name, fn) {(name), (fn), #fn}
#define munit_null_test {NULL, NULL, NULL}
#define munit_suite(prefix, tests) {(prefix), (tests)}

#ifdef __cplusplus
extern "C"
#endif
int munit_suite_main(MunitSuite *suite, void *user_data, int argc, char *argv[]);
