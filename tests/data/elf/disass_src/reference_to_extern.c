extern const int global_var;

int ret_global() {
#ifdef SAMPLE2
  // Actual change to generate a non-empty diff, even after discarding
  return global_var * 2;
#else
  return global_var;
#endif
}
