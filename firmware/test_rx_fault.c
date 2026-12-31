#include "rx_fault.h"
#undef NDEBUG
#include <assert.h>

int main(void) {
    udr_fault f;
    udr_recovery q;
    uint16_t storage[16],out[16];
    uint8_t ring[8]={1,2,3,4,5,6,7,8};
    assert(!udr_fault_init(&f,0) && !udr_fault_init(0,1));
    for (unsigned mask=1; mask<128; ++mask) {
        for (unsigned limit=1; limit<=8; ++limit) {
            for (unsigned tries=0; tries<=limit; ++tries) {
                assert(udr_fault_init(&f,limit));
                assert(udr_recovery_init(&q,storage,16,8));
                assert(udr_recovery_push(&q,ring,1,4).accepted==4);
                assert(udr_fault_raise(&f,mask)==UDR_RX_BLOCKED);
                for (unsigned bit=0; bit<7; ++bit) assert(f.counts[bit]==((mask>>bit)&1));
                for (unsigned i=0; i<tries; ++i) {
                    assert(udr_fault_raise(&f,UDR_FAULT_LINE)==UDR_RX_BLOCKED);
                    udr_fault_step(&f,&q,0);
                }
                assert(f.incidents==1 && f.attempts==tries);
                unsigned state=udr_fault_step(&f,&q,1);
                if (tries==limit) {
                    assert(state==UDR_RX_LATCHED && !f.restarts && f.failures==1);
                    assert(udr_fault_raise(&f,mask)==UDR_RX_LATCHED && !q.pending);
                    assert(udr_recovery_take(&q,out,16)==4);
                } else {
                    assert(state==UDR_RX_RUNNING && f.retries==tries && f.restarts==1);
                    assert(q.cursor==0 && q.window.expected==UDR_WINDOW_HT);
                    assert(udr_recovery_push(&q,ring,1,4).marker==UDR_GAP_HW);
                    assert(udr_recovery_take(&q,out,16)==8);
                    assert(out[4]==(1u|(UDR_GAP_HW<<8)) && out[7]==4);
                }
                for (unsigned i=0;i<4;i++) assert(out[i]==ring[i]);
            }
        }
    }
    for (unsigned mask=0; mask<=128; mask+=128) {
        assert(udr_fault_init(&f,3));
        assert(udr_fault_raise(&f,mask)==UDR_RX_LATCHED);
    }
    assert(udr_fault_init(&f,3));
    udr_fault_raise(&f,UDR_FAULT_DMA);
    assert(udr_fault_step(&f,&q,-1)==UDR_RX_LATCHED && f.attempts==1);
    return 0;
}
