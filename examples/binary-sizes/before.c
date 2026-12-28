char buffer[16];
int value = 7;
int calculate(void) { return value + buffer[0]; }
int main(void) { return calculate(); }
