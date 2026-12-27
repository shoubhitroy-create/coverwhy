#include <pthread.h>
static int sample_value;
static void *write_one(void *unused) { (void)unused; sample_value = 1; return 0; }
static void *write_two(void *unused) { (void)unused; sample_value = 2; return 0; }
int main(void) { pthread_t a,b; if (pthread_create(&a,0,write_one,0) || pthread_create(&b,0,write_two,0)) return 1; pthread_join(a,0); pthread_join(b,0); return sample_value == 0; }
