#include <format>
#include <iostream>
#include <string>

int twice(int x) { return x * 2; }

int main() {
  int threads = 8;
  char perms = 'r';
  float pi = 3.141592;
  bool ok = true;
  std::string title = "Sneklang";
  std::cout << "Default max threads: " << threads << '\n';
  std::cout << "Custom perms: " << perms << ", pi " << pi << ", ok " << ok << std::endl;
  std::cout << "Title: " << title << " (" << twice(threads) << "% done)\n";
  std::cout << std::format("{} threads, {{braces}}, {}\n", threads, title);
  return 0;
}
