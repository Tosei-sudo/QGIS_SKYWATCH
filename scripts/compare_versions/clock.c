/*
 * LD_PRELOAD for compare_versions: the wall clock stands still at the time written in CLOCK_FILE (nanoseconds since 1970,
 * 8 bytes), which drive.py puts a second on at every step, for the plugin and the server alike. The monotonic clock
 * (Qt's timers, waits, timeouts) is left as it is.
 *
 * C++'s random numbers too: QGIS picks a new layer's colour and makes its id with them. The colours begin the same, and
 * the ids count up (QGIS goes through its layers in the order of their ids: here the order they were made in).
 *
 * One processor, for whoever asks: Qt and QGIS then do their background work one after another, in the order it was
 * started, and not in whichever order the threads finish (of two messages for the same line, the last one stays).
 *
 *     gcc -shared -fPIC -O2 -o clock.so clock.c -ldl
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

long sysconf(int name) {
  static long (*found)(int);
  if (name == _SC_NPROCESSORS_ONLN || name == _SC_NPROCESSORS_CONF) return 1;
  if (!found) found = (long (*)(int))dlsym(RTLD_NEXT, "sysconf");
  return found(name);
}

typedef int (*gettime)(clockid_t, struct timespec *);

static gettime real(void) {
  static gettime found;
  if (!found) found = (gettime)dlsym(RTLD_NEXT, "clock_gettime");
  return found;
}

static void now(struct timespec *t) {
  static const volatile int64_t *written;
  if (!written) {
    const char *path = getenv("CLOCK_FILE");
    int file = path ? open(path, O_RDONLY) : -1;
    void *at = file >= 0 ? mmap(NULL, sizeof(int64_t), PROT_READ, MAP_SHARED, file, 0) : MAP_FAILED;
    if (file >= 0) close(file);
    if (at == MAP_FAILED) {
      real()(CLOCK_REALTIME, t);
      return;
    }
    written = at;
  }
  int64_t ns = *written;
  t->tv_sec = ns / 1000000000LL;
  t->tv_nsec = ns % 1000000000LL;
}

int clock_gettime(clockid_t id, struct timespec *t) {
  if (id != CLOCK_REALTIME && id != CLOCK_REALTIME_COARSE) return real()(id, t);
  now(t);
  return 0;
}

int gettimeofday(struct timeval *restrict t, void *restrict zone) {
  struct timespec s;
  (void)zone;
  now(&s);
  if (t) {
    t->tv_sec = s.tv_sec;
    t->tv_usec = s.tv_nsec / 1000;
  }
  return 0;
}

time_t time(time_t *t) {
  struct timespec s;
  now(&s);
  if (t) *t = s.tv_sec;
  return s.tv_sec;
}

/* std::random_device::operator() of libstdc++ */
unsigned int _ZNSt13random_device9_M_getvalEv(void *self) {
  (void)self;
  return 20261221u;
}

/* QUuid::createUuid() */
struct uuid {
  uint32_t first;
  uint16_t second, third;
  uint8_t rest[8];
};

struct uuid _ZN5QUuid10createUuidEv(void) {
  static atomic_uint count;
  struct uuid made = {atomic_fetch_add(&count, 1) + 1, 0x51d0, 0x4000, {0x80, 0, 0, 0, 0, 0, 0x51, 0xd0}};
  return made;
}
