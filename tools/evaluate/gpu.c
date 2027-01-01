// Independent scalar oracle for both directions of the device matcher.
// Build on the target host using apps/cli/native/README.md.
#include "matcher.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void fill(uint8_t *bytes, size_t len, uint32_t state) {
    for (size_t i = 0; i < len; i++) {
        state = 1664525u * state + 1013904223u;
        bytes[i] = (uint8_t)(state >> 24);
    }
}

static void check_rows(size_t n, size_t m, const uint8_t *a, const uint8_t *b, const uint32_t *out) {
    for (size_t i = 0; i < n+m; i++) {
        const uint8_t *x = i < n ? a+128*i : b+128*(i-n);
        uint32_t first = UINT32_MAX, second = UINT32_MAX, index = 0;
        for (uint32_t j = 0; j < (i < n ? m : n); j++) {
            const uint8_t *y = (i < n ? b : a)+128*j;
            uint32_t d = 0;
            for (size_t k = 0; k < 128; k++) {
                int diff = (int)x[k]-y[k];
                d += (uint32_t)(diff*diff);
            }
            if (d < first) { second = first; first = d; index = j; }
            else if (d < second) second = d;
        }
        const uint32_t *row = out+3*i;
        if (row[0] != index || row[1] != first || row[2] != second) {
            fprintf(stderr,"%zu by %zu row %zu expected %u/%u/%u, got %u/%u/%u\n",
                    n,m,i,index,first,second,row[0],row[1],row[2]);
            exit(1);
        }
    }
}

static void check(uint32_t device, size_t n, size_t m) {
    uint8_t *a = malloc(128*n), *b = malloc(128*m);
    uint32_t *out = malloc(3*(n+m)*sizeof(*out));
    if (!a || !b || !out) exit(1);
    fill(a,128*n,37);
    fill(b,128*m,3571);
    // Minimum, maximum, and equal-distance candidates straddling tiles.
    memset(a,0,128);
    memset(a+128,255,128);
    memset(b,0,128);
    memset(b+128,255,128);
    if (n > 32) memcpy(a+128*(n-1),a+128,128);
    if (m > 32) memcpy(b+128*(m-1),b,128);
    if (bsfm_gpu_nearest(device,a,128*n,b,128*m,out,3*(n+m)) != 1) {
        fprintf(stderr,"Search failed for %zu by %zu\n",n,m);
        exit(1);
    }
    check_rows(n,m,a,b,out);
    printf("%zu by %zu exact in both directions\n",n,m);
    free(a);
    free(b);
    free(out);
}

// Reused descriptors where total output exceeds both the input and the
// 64 KiB initial Vulkan host buffer, plus a single-job batch submission.
static void check_batch_compact(uint32_t device) {
    enum { count = 384, searches = 16, n = 353, span = 3*(2*n) };
    uint8_t *data = malloc(128*count);
    uint32_t jobs[4*searches];
    for (size_t i = 0; i < searches; ++i) {
        jobs[4*i] = (i & 1) ? 31 : 0;
        jobs[4*i+1] = n;
        jobs[4*i+2] = (i & 1) ? 0 : 31;
        jobs[4*i+3] = n;
    }
    const size_t words = searches*span;
    uint32_t *buffer = malloc((words+2)*sizeof(*buffer));
    if (!data || !buffer) exit(1);
    for (size_t i = 0; i < words+2; ++i) buffer[i] = UINT32_MAX;
    uint32_t *out = buffer+1;
    fill(data,128*count,7919);
    memset(data,0,128);
    memset(data+128,255,128);
    memset(data+31*128,0,128);
    memset(data+32*128,255,128);
    memset(data+352*128,0,128);
    memset(data+383*128,255,128);
    if (!bsfm_gpu_batch(device,data,128*count,jobs,4*searches,out,words)) {
        fprintf(stderr,"Compact batched search failed\n");
        exit(1);
    }
    check_rows(n,n,data,data+128*31,out);
    check_rows(n,n,data+128*31,data,out+span);
    for (size_t j = 2; j < searches; ++j) {
        const uint32_t *expected = out + ((j & 1) ? span : 0);
        if (memcmp(out+j*span,expected,span*sizeof(*out)) != 0) {
            fprintf(stderr,"Compact batch job %zu mismatched\n",j);
            exit(1);
        }
    }
    if (buffer[0] != UINT32_MAX || buffer[words+1] != UINT32_MAX) exit(1);
    for (size_t i = 0; i <= span; ++i) out[i] = UINT32_MAX;
    if (!bsfm_gpu_batch(device,data,128*count,jobs,4,out,span)) {
        fprintf(stderr,"Single-job batched search failed\n");
        exit(1);
    }
    check_rows(n,n,data,data+128*31,out);
    if (buffer[0] != UINT32_MAX || out[span] != UINT32_MAX) exit(1);
    puts("16 compact overlapping preview searches exact in both directions");
    free(buffer);
    free(data);
}

// Unequal tiles, repeated inputs, both orders and all 16 job slots.
// An invalid last job must not publish even the first valid row.
static void check_batch(uint32_t device) {
    enum { count = 1314, searches = 16 };
    uint8_t *data = malloc(128*count);
    uint32_t jobs[4*searches] = {
        0,2,2,33,  2,33,0,2,
        35,640,675,639,  675,639,35,640
    };
    if (!data) exit(1);
    for (size_t i = 4; i < searches; ++i) {
        jobs[4*i] = 35;
        jobs[4*i+1] = (uint32_t)(14*i);
        jobs[4*i+2] = 675;
        jobs[4*i+3] = (uint32_t)(16*i+1);
    }
    size_t words = 0;
    for (size_t i = 0; i < searches; ++i) words += 3*(jobs[4*i+1]+jobs[4*i+3]);
    uint32_t *buffer = malloc((words+2)*sizeof(*buffer));
    if (!buffer) exit(1);
    for (size_t i = 0; i < words+2; ++i) buffer[i] = UINT32_MAX;
    uint32_t *out = buffer+1;
    for (unsigned pass = 0; pass < 2; ++pass) {
        fill(data,128*count,1009+pass);
        memset(data,0,128);
        memset(data+128,255,128);
        memset(data+2*128,0,33*128);
        memset(data+3*128,255,128);
        memcpy(data+128*675,data+128*35,128);
        memcpy(data+128*(count-1),data+128*35,128);
        memcpy(data+128*674,data+128*35,128);
        if (bsfm_gpu_batch(BSFM_CPU,data,128*count,jobs,4*searches,out,words) ||
            bsfm_gpu_batch(device,data,128*count,jobs,0,out,words)) exit(1);
        jobs[4*searches-2] = UINT32_MAX;
        if (bsfm_gpu_batch(device,data,128*count,jobs,4*searches,out,words)) exit(1);
        jobs[4*searches-2] = 675;
        uint32_t saved_nb = jobs[4*searches-1];
        jobs[4*searches-1] = 1;
        if (bsfm_gpu_batch(device,data,128*count,jobs,4*searches,out,words)) exit(1);
        jobs[4*searches-1] = BSFM_LENS_MAX+1;
        if (bsfm_gpu_batch(device,data,128*count,jobs,4*searches,out,words)) exit(1);
        jobs[4*searches-1] = saved_nb;
        if (bsfm_gpu_batch(device,data,128*count,jobs,4*searches,out,words-1) ||
            bsfm_gpu_batch(device,data,128*count-1,jobs,4*searches,out,words)) exit(1);
        for (size_t i = 0; i < words; ++i) if (out[i] != UINT32_MAX) exit(1);
        if (!bsfm_gpu_batch(device,data,128*count,jobs,4*searches,out,words)) {
            fprintf(stderr,"Batched search failed\n");
            exit(1);
        }
        size_t row = 0;
        for (size_t j = 0; j < searches; ++j) {
            const uint32_t *job = jobs+4*j;
            check_rows(job[1],job[3],data+128*job[0],data+128*job[2],out+row);
            row += 3*(job[1]+job[3]);
        }
        if (buffer[0] != UINT32_MAX || buffer[words+1] != UINT32_MAX) exit(1);
        for (size_t i = 0; i < words; ++i) out[i] = UINT32_MAX;
    }
    puts("16 mixed preview searches exact in both directions");
    free(buffer);
    free(data);
}

int main(int argc, char **argv) {
    if (argc != 2 || (strcmp(argv[1],"metal") && strcmp(argv[1],"vulkan"))) {
        fprintf(stderr,"Usage: check-gpu metal|vulkan\n");
        return 2;
    }
    const uint32_t device = !strcmp(argv[1],"metal") ? BSFM_METAL : BSFM_VULKAN;
    if (bsfm_gpu_probe(device) != 1) {
        fprintf(stderr,"%s unavailable\n",argv[1]);
        return 77;
    }
    check(device,2,2);
    check(device,65,129);
    // A walk selects its backend again before preview tracking. Fill the
    // remaining slot and wrap around to buffers used before that probe.
    if (bsfm_gpu_probe(device) != 1) return 1;
    check(device,2,2);
    check(device,2,2);
    check_batch_compact(device);
    check_batch(device);
    check(device,256,192);
    check(device,1800,2047);
    return 0;
}
