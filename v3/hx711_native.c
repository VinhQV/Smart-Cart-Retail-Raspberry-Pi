/* Pi 4 HX711 A/128 frame: no Python calls between the 25 clock pulses.
 * Uses only /dev/gpiomem, never /dev/mem. GPIO modes are set by HX711Worker.
 * Linux may still interrupt C: reject a conservative HIGH duration >50us.
 */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdlib.h>
#include <errno.h>
#ifndef HX711_NATIVE_TEST
#include <fcntl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#endif

typedef struct { volatile uint32_t *gpio; unsigned dt, sck; } hx_context;

#ifdef HX711_NATIVE_TEST
extern uint64_t hx_test_now(void);
extern void hx_test_sck(int high);
extern int hx_test_data(void);
static uint64_t now_ns(void) { return hx_test_now(); }
static void sck(hx_context *ctx, int high) { (void)ctx; hx_test_sck(high); }
static int data(hx_context *ctx) { (void)ctx; return hx_test_data(); }
#else
static uint64_t now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ULL + (uint64_t)t.tv_nsec;
}
static void sck(hx_context *ctx, int high) {
    /* GPSET0=0x1c, GPCLR0=0x28, GPLEV0=0x34; BCM bank 0 only. */
    ctx->gpio[high ? 7 : 10] = (uint32_t)1 << ctx->sck;
    __sync_synchronize();
}
static int data(hx_context *ctx) {
    return (ctx->gpio[13] >> ctx->dt) & 1;
}
void *hx_open(unsigned dt, unsigned clock) {
    if (dt > 27 || clock > 27 || dt == clock) { errno = EINVAL; return NULL; }
    int fd = open("/dev/gpiomem", O_RDWR | O_SYNC | O_CLOEXEC);
    if (fd < 0) return NULL;
    void *mapping = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    int error = errno;
    close(fd);
    if (mapping == MAP_FAILED) { errno = error; return NULL; }
    hx_context *ctx = calloc(1, sizeof(*ctx));
    if (!ctx) { munmap(mapping, 4096); errno = ENOMEM; return NULL; }
    ctx->gpio = mapping; ctx->dt = dt; ctx->sck = clock;
    sck(ctx, 0);
    return ctx;
}
void hx_close(void *opaque) {
    hx_context *ctx = opaque;
    if (!ctx) return;
    sck(ctx, 0);
    munmap((void *)ctx->gpio, 4096);
    free(ctx);
}
#endif

static void pause_ns(uint64_t ns) {
    uint64_t start = now_ns();
    while (now_ns() - start < ns) {}
}

/* 0=OK, 1=clock overrun (discard whole frame), 2=not ready, 3=bad handle. */
int hx_read_frame(void *opaque, uint32_t *value, uint64_t *max_high_ns) {
    hx_context *ctx = opaque;
    if (!ctx || !value || !max_high_ns) return 3;
    *value = 0; *max_high_ns = 0;
    sck(ctx, 0);
    if (data(ctx)) return 2;
    uint32_t bits = 0;
    for (unsigned pulse = 0; pulse < 25; pulse++) {
        uint64_t start = now_ns();
        sck(ctx, 1);
        pause_ns(2000);
        sck(ctx, 0);  /* Return LOW before reporting any timing fault. */
        uint64_t duration = now_ns() - start;
        if (duration > *max_high_ns) *max_high_ns = duration;
        if (duration > 50000) return 1;
        pause_ns(2000);
        if (pulse < 24) bits = (bits << 1) | (uint32_t)data(ctx);
    }
    *value = bits;  /* Keep raw 24-bit value; existing Python code sign-extends. */
    return 0;
}
