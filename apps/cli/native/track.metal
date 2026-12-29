// Only nominate candidates. Blood resolves uncertain rows and computes every
// accepted score with the same reductions as the CPU-only path.
#ifndef BSFM_TRACK_SHADER
#include <metal_stdlib>
#define BSFM_TRACK_SHADER(...) __VA_ARGS__
#endif

BSFM_TRACK_SHADER(
using namespace metal;

struct TrackJob { uint a, m, b, n, tile, row; };

inline void track_insert(thread uint3 &best, uint score) {
    best.z = max(best.z, min(best.y, score));
    best.y = max(best.y, min(best.x, score));
    best.x = max(best.x, score);
}

// A flattened grid keeps differently sized pairs in the same dispatch.
// The two SIMD groups share the 32x32 product for both search directions.
kernel void track_products(device const float *a [[buffer(0)]],
                           device const float *b [[buffer(1)]],
                           device uint4 *partial [[buffer(2)]],
                           device const TrackJob *jobs [[buffer(3)]],
                           constant uint2 &grid [[buffer(4)]],
                           uint tile [[threadgroup_position_in_grid]],
                           uint tid [[thread_index_in_threadgroup]],
                           uint sg [[simdgroup_index_in_threadgroup]]) {
    uint lo = 0, hi = grid.x;
    while (lo+1 < hi) {
        uint mid = (lo+hi)/2;
        if (jobs[mid].tile <= tile) lo = mid;
        else hi = mid;
    }
    TrackJob s = jobs[lo];
    uint nx = (s.m+31)/32, ny = (s.n+31)/32;
    uint x = (tile-s.tile)%nx, y = (tile-s.tile)/nx;
    // Shift the last tile back inside each array, then exclude its overlap.
    uint ax = min(x*32,s.m-32), by = min(y*32,s.n-32);
    uint dx = x*32-ax, dy = y*32-by;
    threadgroup float product[32*33];
    simdgroup_float8x8 acc[2][4];
    for (uint i=0;i<2;i++) for (uint j=0;j<4;j++)
        acc[i][j] = make_filled_simdgroup_matrix<float,8,8>(0.0f);
    for (uint k=0;k<128;k+=8) {
        simdgroup_float8x8 u[2], v[4];
        for (uint i=0;i<2;i++) simdgroup_load(u[i],a+(s.a+ax+16*sg+i*8)*128+k,128);
        for (uint j=0;j<4;j++) simdgroup_load(v[j],b+(s.b+by+j*8)*128+k,128,ulong2(0),true);
        for (uint i=0;i<2;i++) for (uint j=0;j<4;j++)
            simdgroup_multiply_accumulate(acc[i][j],u[i],v[j],acc[i][j]);
    }
    for (uint i=0;i<2;i++) for (uint j=0;j<4;j++)
        simdgroup_store(acc[i][j],product+(16*sg+i*8)*33+j*8,33);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    bool left = tid<32;
    if (!left && !grid.y) return;
    uint r = tid%32, skip = left ? dy : dx;
    if (r < (left ? dx : dy)) return;
    uint3 best = 0;
    for (uint j=0;j<32;j++) {
        float f = product[left ? r*33+j : j*33+r];
        // Nonnegative floats sort as unsigned words. Use the low five bits
        // to keep the index. Near ties are explicitly routed back to Blood.
        uint key = (as_type<uint>(f)&~31u) | (31+skip-j);
        track_insert(best, j<skip ? 0u : key);
    }
    uint index = left ? y*nx*32+ax+r : nx*ny*32+x*ny*32+by+r;
    partial[s.tile*(grid.y ? 64 : 32)+index] = uint4(best,0);
}

kernel void track_finish(device const uint4 *partial [[buffer(2)]],
                         device const TrackJob *jobs [[buffer(3)]],
                         constant uint2 &grid [[buffer(4)]],
                         device uint *output [[buffer(5)]],
                         uint2 pos [[thread_position_in_grid]]) {
    TrackJob s = jobs[pos.y];
    if (pos.x >= s.m+(grid.y ? s.n : 0)) return;
    bool left = pos.x < s.m;
    uint nx = (s.m+31)/32, ny = (s.n+31)/32;
    uint count = left ? ny : nx, stride = (left ? nx : ny)*32;
    uint base = s.tile*(grid.y ? 64 : 32)+(left ? pos.x : nx*ny*32+pos.x-s.m);
    uint3 best = 0;
    uint2 id = 0;
    for (uint i=0;i<count;i++) {
        uint3 keys = partial[base+i*stride].xyz;
        for (uint j=0;j<3;j++) {
            uint key = keys[j]&~31u, index = i*32+31-(keys[j]&31u);
            if (key > best.x) id = uint2(index,id.x);
            else if (key > best.y) id.y = index;
            track_insert(best,key);
        }
    }
    // For unit rows, 128 float products and sums incur < 8e-6 absolute
    // error, dropping five bits costs < 4e-6, and the CPU tree < 2e-6.
    // Require more than twice their sum before trusting either rank.
    float3 score = as_type<float3>(best);
    if (score.x-score.y <= 3e-5f) id.x = 65535;
    if (score.y-score.z <= 3e-5f) id.y = 65535;
    output[s.row+pos.x] = id.x | (id.y<<16);
}
)
