#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "matcher.h"

#define BSFM_TRACK_SHADER(...) static NSString *const source = @"#include <metal_stdlib>\n" @#__VA_ARGS__;
#include "track.metal"

typedef struct { uint32_t a, m, b, n, tile, row; } TrackJob;
_Static_assert(sizeof(TrackJob) == 24, "Unexpected track shape padding");
static id<MTLDevice> device;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> products, finish;

static id<MTLComputePipelineState> pipeline(id<MTLLibrary> library, NSString *name) {
    id<MTLFunction> fn = [library newFunctionWithName:name];
    id<MTLComputePipelineState> p = fn ? [device newComputePipelineStateWithFunction:fn error:NULL] : nil;
    return p.threadExecutionWidth == 32 && p.maxTotalThreadsPerThreadgroup >= 64 ? p : nil;
}

static void prepare(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        device = MTLCreateSystemDefaultDevice();
        if (![device supportsFamily:MTLGPUFamilyApple7]) { device = nil; return; }
        MTLCompileOptions *options = [MTLCompileOptions new];
        if (@available(macOS 15.0,*)) options.mathMode = MTLMathModeSafe;
        else { device = nil; return; }
        id<MTLLibrary> lib = [device newLibraryWithSource:source options:options error:NULL];
        products = pipeline(lib,@"track_products");
        finish = pipeline(lib,@"track_finish");
        if (products && finish) queue = [device newCommandQueue];
    });
}

// Jobs index one shared set of descriptors for reciprocal matches, or a
// separate set of centers for a one-way vocabulary assignment.
int bsfm_track_rank(const float *a, size_t la, const float *b, size_t lb,
                    const uint32_t *jobs, size_t len, uint32_t *out, size_t words) {
    if (!a || !la || la%128 || lb%128 || (lb && !b) || !jobs || !out ||
        !len || len%4 || len > 4*65536 || la > UINT32_MAX || lb > UINT32_MAX) return 0;
    size_t rows = 0, tiles = 0;
    // Reuse one small partial buffer across serial dispatches in the same
    // command buffer. A vocabulary tile needs only its forward results.
    const size_t width = lb ? 32 : 64;
    const size_t limit = (8u<<20)/(width*16);
    for (size_t i=0;i<len;i+=4) {
        size_t x=jobs[i], m=jobs[i+1], y=jobs[i+2], n=jobs[i+3];
        if (m<32 || m>65535 || n<32 || n>65535 || x+m>la/128 || y+n>(lb ? lb : la)/128) return 0;
        size_t count = ((m+31)/32)*((n+31)/32);
        if (count>limit) return 0;
        tiles += count;
        rows += m+(lb ? 0 : n);
    }
    if (rows!=words || rows>(16u<<20)) return 0;
    @autoreleasepool {
        prepare();
        if (!device) return -1;
        if (!queue || la>device.maxBufferLength/sizeof(float) || lb>device.maxBufferLength/sizeof(float)) return 0;
        id<MTLBuffer> first = [device newBufferWithBytes:a length:la*sizeof(float) options:MTLResourceStorageModeShared];
        id<MTLBuffer> second = lb ? [device newBufferWithBytes:b length:lb*sizeof(float) options:MTLResourceStorageModeShared] : first;
        id<MTLBuffer> scratch = [device newBufferWithLength:MIN(tiles,limit)*width*16 options:MTLResourceStorageModePrivate];
        id<MTLBuffer> result = [device newBufferWithLength:rows*4 options:MTLResourceStorageModeShared];
        id<MTLBuffer> shapes = [device newBufferWithLength:len/4*sizeof(TrackJob) options:MTLResourceStorageModeShared];
        if (!first || !second || !scratch || !result || !shapes) return 0;
        TrackJob *shape = shapes.contents;
        size_t row=0, i=0;
        id<MTLCommandBuffer> cmd = [queue commandBuffer];
        id<MTLComputeCommandEncoder> enc = [cmd computeCommandEncoder];
        if (!enc) return 0;
        while (i<len/4) {
            size_t start=i, total=0, longest=0;
            while (i<len/4) {
                const uint32_t *p=jobs+4*i;
                size_t count = ((p[1]+31)/32)*((p[3]+31)/32);
                if (total+count>limit || i-start>=65535) break;
                shape[i++] = (TrackJob){p[0],p[1],p[2],p[3],(uint32_t)total,(uint32_t)row};
                size_t size = p[1]+(lb ? 0 : p[3]);
                longest = MAX(longest,size);
                total += count;
                row += size;
            }
            uint32_t grid[2] = {(uint32_t)(i-start),!lb};
            [enc setComputePipelineState:products];
            [enc setBuffer:first offset:0 atIndex:0];
            [enc setBuffer:second offset:0 atIndex:1];
            [enc setBuffer:scratch offset:0 atIndex:2];
            [enc setBuffer:shapes offset:start*sizeof(TrackJob) atIndex:3];
            [enc setBytes:grid length:sizeof(grid) atIndex:4];
            [enc dispatchThreadgroups:MTLSizeMake(total,1,1) threadsPerThreadgroup:MTLSizeMake(64,1,1)];
            [enc setComputePipelineState:finish];
            [enc setBuffer:result offset:0 atIndex:5];
            [enc dispatchThreadgroups:MTLSizeMake((longest+63)/64,i-start,1) threadsPerThreadgroup:MTLSizeMake(64,1,1)];
        }
        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        if (cmd.status!=MTLCommandBufferStatusCompleted) return 0;
        memcpy(out,result.contents,rows*4);
        return 1;
    }
}
