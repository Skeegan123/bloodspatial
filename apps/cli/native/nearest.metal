// Embed the source so the CLI needs neither an external shader path
// nor the separately installed Apple Metal toolchain.
#ifndef BSFM_SHADER
#include <metal_stdlib>
#define BSFM_SHADER(...) __VA_ARGS__
#endif

BSFM_SHADER(
using namespace metal;

struct Shape { uint na, nb, a, b, partial, row; };

inline void top_two(device uint2 *partial, constant Shape &s, uint2 block,
                    uint tid, threadgroup const float *norms,
                    threadgroup const float *product) {
    uint ax = 32*block.x, by = 32*block.y;
    float norm = norms[tid];
    // The low five bits break ties by index within each tile. Keep
    // duplicate distances so ambiguous matches fail the ratio test.
    bool left = tid < 32;
    uint row = tid & 31u;
    uint n = left ? s.nb-by : s.na-ax;
    uint best = UINT_MAX, second = UINT_MAX;
    for (uint j = 0; j < 32; ++j) {
        float dot2 = 2.0f * product[left ? row*33+j : j*33+row];
        uint distance2 = uint(norm + norms[(left ? 32 : 0)+j] - dot2);
        uint v = j < n ? (distance2 << 5) | j : UINT_MAX;
        second = min(second, max(best,v));
        best = min(best,v);
    }
    uint pa = (s.na+31)&~31u, pb = (s.nb+31)&~31u;
    uint offset = left ? block.y*pa+ax+row : (pb/32)*pa+block.x*pb+by+row;
    partial[s.partial+offset] = uint2(best, second);
}

// 32x32 distances, two SIMD groups, each producing 16x32 dot products.
// Bytes fit exactly in half. Accumulate in float, in which even the
// largest sum of norms (2*128*255^2) is an exact integer.
kernel void search(device const uchar4 *input [[buffer(0)]],
                   device uint2 *partial [[buffer(1)]],
                   constant Shape *shapes [[buffer(2)]],
                   uint3 block [[threadgroup_position_in_grid]],
                   uint tid [[thread_index_in_threadgroup]],
                   uint sg [[simdgroup_index_in_threadgroup]]) {
    alignas(16) threadgroup half values[64*64];
    threadgroup float norms[64];
    threadgroup float product[32*33];
    constant Shape &s = shapes[block.z];
    uint ax = 32*block.x, by = 32*block.y;
    // Whole groups only. Smaller jobs have fewer tiles and no storage
    // for the padded region of the dispatch.
    if (ax >= s.na || by >= s.nb) return;
    simdgroup_float8x8 acc[2][4];
    for (uint i = 0; i < 2; ++i)
        for (uint j = 0; j < 4; ++j)
            acc[i][j] = make_filled_simdgroup_matrix<float, 8, 8>(0.0f);

    threadgroup half4 *packed = reinterpret_cast<threadgroup half4 *>(values);
    float norm = 0.0f;
    uint id = tid < 32 ? s.a+min(ax+tid,s.na-1) : s.b+min(by+tid-32,s.nb-1);
    for (ushort k = 0; k < 32; k += 16) {
        for (uint r = 0; r < 16; ++r) {
            float4 t = float4(input[32*id+k+r]);
            packed[tid*16+r] = half4(t);
            norm += dot(t,t);
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        for (uint l = 0; l < 64; l += 8) {
            simdgroup_half8x8 a[2], b[4];
            for (uint i = 0; i < 2; ++i)
                simdgroup_load(a[i], values+(16*sg+8*i)*64+l, 64);
            for (uint j = 0; j < 4; ++j)
                simdgroup_load(b[j], values+(32+8*j)*64+l, 64, ulong2(0), true);
            for (uint i = 0; i < 2; ++i)
                for (uint j = 0; j < 4; ++j)
                    simdgroup_multiply_accumulate(acc[i][j], a[i], b[j], acc[i][j]);
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    norms[tid] = norm;
    for (uint i = 0; i < 2; ++i)
        for (uint j = 0; j < 4; ++j)
            simdgroup_store(acc[i][j], product+(16*sg+8*i)*33+8*j, 33);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    top_two(partial, s, block.xy, tid, norms, product);
}

// A descriptor may participate in hundreds of tiles. Expand and pad each
// row only once, preserving the same integer norms and exact dot products.
kernel void prepare_rows(device const uchar4 *input [[buffer(0)]],
                         device half4 *matrix [[buffer(1)]],
                         constant Shape &s [[buffer(2)]],
                         device float *lengths [[buffer(3)]],
                         uint i [[thread_position_in_grid]]) {
    uint row=i/32, k=i%32, pa=(s.na+31)&~31u;
    uint index=row<pa ? s.a+min(row,s.na-1) : s.b+min(row-pa,s.nb-1);
    float4 bytes=float4(input[32*index+k]);
    matrix[i]=half4(bytes);
    float norm=simd_sum(dot(bytes,bytes));
    if (k==0) lengths[row]=norm;
}

kernel void prepared_search(device const half *values [[buffer(0)]],
                            device uint2 *partial [[buffer(1)]],
                            constant Shape &s [[buffer(2)]],
                            device const float *lengths [[buffer(3)]],
                            uint2 block [[threadgroup_position_in_grid]],
                            uint tid [[thread_index_in_threadgroup]],
                            uint sg [[simdgroup_index_in_threadgroup]]) {
    threadgroup float norms[64];
    threadgroup float product[32*33];
    uint ax=32*block.x, by=32*block.y;
    uint right=((s.na+31)&~31u)+by;
    float norm=lengths[tid<32 ? ax+tid : right+tid-32];
    norms[tid]=norm;
    simdgroup_float8x8 acc[2][4];
    for (uint i=0;i<2;i++) for (uint j=0;j<4;j++)
        acc[i][j]=make_filled_simdgroup_matrix<float,8,8>(0.0f);
    for (uint k=0;k<128;k+=8) {
        simdgroup_half8x8 a[2], b[4];
        for (uint i=0;i<2;i++)
            simdgroup_load(a[i],values+(ax+16*sg+8*i)*128+k,128);
        for (uint j=0;j<4;j++)
            simdgroup_load(b[j],values+(right+8*j)*128+k,128,ulong2(0),true);
        for (uint i=0;i<2;i++) for (uint j=0;j<4;j++)
            simdgroup_multiply_accumulate(acc[i][j],a[i],b[j],acc[i][j]);
    }
    for (uint i=0;i<2;i++) for (uint j=0;j<4;j++)
        simdgroup_store(acc[i][j],product+(16*sg+8*i)*33+8*j,33);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    top_two(partial, s, block.xy, tid, norms, product);
}

kernel void finish(device const uint2 *partial [[buffer(0)]],
                   device uint *out [[buffer(1)]],
                   constant Shape *shapes [[buffer(2)]],
                   uint3 position [[thread_position_in_grid]]) {
    constant Shape &s = shapes[position.z];
    uint i = position.x;
    if (i >= s.na+s.nb) return;
    bool left = i < s.na;
    uint nx = (s.na+31)/32, ny = (s.nb+31)/32;
    uint stride = 32*(left ? nx : ny);
    uint count = left ? ny : nx;
    uint offset = left ? i : 32*nx*ny+i-s.na;
    uint best = UINT_MAX, second = UINT_MAX, idx = 0;
    for (uint t = 0; t < count; ++t) {
        uint2 v = partial[s.partial+offset+t*stride];
        uint a = v.x >> 5, b = v.y >> 5;
        if (a < best) idx = 32*t+(v.x & 31u);
        second = min(second, min(max(best,a),b));
        best = min(best,a);
    }
    i += s.row;
    out[3*i] = idx;
    out[3*i+1] = best;
    out[3*i+2] = second;
}
)
