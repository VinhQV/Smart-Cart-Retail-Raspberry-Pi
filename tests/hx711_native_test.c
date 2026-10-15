#define HX711_NATIVE_TEST
#include "../v3/hx711_native.c"
#include <assert.h>
#include <stdio.h>

static uint64_t virtual_ns;
static uint32_t raw;
static unsigned pulses, inject_pulse;
static int high, not_ready;
uint64_t hx_test_now(void) { virtual_ns += 100; return virtual_ns; }
void hx_test_sck(int level) {
    high = level;
    if (level) {
        pulses++;
        if (pulses == inject_pulse) virtual_ns += 70000;
    }
}
int hx_test_data(void) {
    assert(!high);
    if (!pulses) return not_ready;
    assert(pulses <= 24);
    return (raw >> (24-pulses)) & 1;
}
static void reset(uint32_t bits, unsigned late, int ready) {
    virtual_ns=0; raw=bits; pulses=0; inject_pulse=late; high=0; not_ready=ready;
}
int main(void) {
    hx_context ctx = {0};
    uint32_t value;
    uint64_t max_high;
    const uint32_t inputs[] = {0, 0xffffff, 0xf9e580, 0x123456, 0x7fffff, 0x800000};
    for (unsigned i=0; i<sizeof(inputs)/sizeof(inputs[0]); i++) {
        reset(inputs[i], 0, 0);
        assert(hx_read_frame(&ctx,&value,&max_high)==0);
        assert(value==inputs[i] && pulses==25 && !high);
        assert(max_high>=2000 && max_high<=50000);
    }
    for (unsigned late=1; late<=25; late+=24) {
        reset(0xffffff,late,0);
        assert(hx_read_frame(&ctx,&value,&max_high)==1);
        assert(value==0 && pulses==late && !high && max_high>50000);
    }
    reset(0,0,1);
    assert(hx_read_frame(&ctx,&value,&max_high)==2);
    assert(!pulses && !high);
    assert(hx_read_frame(NULL,&value,&max_high)==3);
    puts("PASS: 24-bit order, 25th A/128 pulse, LOW sampling, data/gain overruns, not-ready");
    return 0;
}
