#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdatomic.h>
#include "matcher.h"

#define BSFM_SHADER(...) static NSString *const source = @"#include <metal_stdlib>\n" @#__VA_ARGS__;
#include "nearest.metal"

static id<MTLDevice> device;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> searchTiles, finishRows, prepareRows, preparedSearch;

// Retain three reusable sets regardless of worker count. Only the
// owning worker can touch a slot until its command buffer has completed.
typedef struct {
    NSLock *lock;
    id<MTLBuffer> input, scratch, output, matrix;
} Slot;
enum { depth = 3 };
static Slot slots[depth];
static atomic_uint ticket;

static id<MTLComputePipelineState> pipeline(id<MTLLibrary> library, NSString *name) {
    NSError *error = nil;
    id<MTLFunction> fn = [library newFunctionWithName:name];
    id<MTLComputePipelineState> result = fn ? [device newComputePipelineStateWithFunction:fn error:&error] : nil;
    if (!result) fprintf(stderr, "Metal kernel %s failed: %s\n", name.UTF8String, error.localizedDescription.UTF8String ?: "function unavailable");
    return result;
}

int bsfm_metal_probe(void) {
    static bool ready;
    if (ready) return 1;
    @autoreleasepool {
        device = MTLCreateSystemDefaultDevice();
        if (!device || ![device supportsFamily:MTLGPUFamilyApple7]) return 0;
        NSError *error = nil;
        MTLCompileOptions *options = [MTLCompileOptions new];
        if (@available(macOS 15.0, *)) options.mathMode = MTLMathModeSafe;
        id<MTLLibrary> library = [device newLibraryWithSource:source options:options error:&error];
        if (!library) {
            fprintf(stderr, "Metal compilation failed: %s\n", error.localizedDescription.UTF8String);
            return 0;
        }
        searchTiles = pipeline(library, @"search");
        finishRows = pipeline(library, @"finish");
        prepareRows = pipeline(library, @"prepare_rows");
        preparedSearch = pipeline(library, @"prepared_search");
        queue = [device newCommandQueue];
        for (unsigned i = 0; i < depth; ++i) slots[i].lock = [NSLock new];
        // The matrix kernel partitions the tile across two 32-lane SIMD groups.
        ready = queue && searchTiles && finishRows && searchTiles.threadExecutionWidth == 32 &&
                searchTiles.maxTotalThreadsPerThreadgroup >= 64 && finishRows.maxTotalThreadsPerThreadgroup >= 64;
        return ready;
    }
}

// Mirrors Shape in nearest.metal. The input is one packed preview or
// the two original arrays for a single search. Each job gets disjoint
// partial (uint2) and output (three uints) rows in its slot.
typedef struct {
    uint32_t na, nb, a, b, partial, row;
} Shape;
_Static_assert(sizeof(Shape) == 6*sizeof(uint32_t), "Unexpected Metal shape padding");

static int submit(Slot *slot, const uint8_t *a, size_t na, const uint8_t *b, size_t nb,
                  const uint32_t *jobs, size_t count, uint32_t *out) {
    Shape shapes[BSFM_BATCH_MAX];
    size_t nx = 0, ny = 0, groups = 0, partial = 0, rows = 0;
    for (size_t i = 0; i < count; ++i) {
        const uint32_t *job = jobs+4*i;
        size_t x = (job[1]+31)/32, y = (job[3]+31)/32, n = job[1]+job[3];
        shapes[i] = (Shape){job[1], job[3], job[0], job[2], (uint32_t)partial, (uint32_t)rows};
        partial += x*y*64;
        rows += n;
        if (x > nx) nx = x;
        if (y > ny) ny = y;
        if ((n+63)/64 > groups) groups = (n+63)/64;
    }
    size_t inputSize = (na+nb)*128, outputSize = rows*3*sizeof(uint32_t), scratchSize = partial*8;
    if (slot->input.length < inputSize)
        slot->input = [device newBufferWithLength:inputSize options:MTLResourceStorageModeShared];
    if (slot->output.length < outputSize)
        slot->output = [device newBufferWithLength:outputSize options:MTLResourceStorageModeShared];
    if (slot->scratch.length < scratchSize)
        slot->scratch = [device newBufferWithLength:scratchSize options:MTLResourceStorageModePrivate];
    if (!slot->input || !slot->scratch || !slot->output) return 0;
    memcpy(slot->input.contents, a, na*128);
    if (nb) memcpy((uint8_t *)slot->input.contents+na*128, b, nb*128);
    id<MTLCommandBuffer> commands = [queue commandBuffer];
    id<MTLComputeCommandEncoder> enc = [commands computeCommandEncoder];
    if (!enc) return 0;
    bool prepared = nb && count == 1 && nx*ny >= 1024 && prepareRows && preparedSearch &&
                    prepareRows.threadExecutionWidth == 32 && preparedSearch.threadExecutionWidth == 32 &&
                    prepareRows.maxTotalThreadsPerThreadgroup >= 128 && preparedSearch.maxTotalThreadsPerThreadgroup >= 64;
    if (prepared) {
        size_t padded=32*(nx+ny);
        size_t bytes=padded*(256+sizeof(float));
        if (slot->matrix.length<bytes)
            slot->matrix=[device newBufferWithLength:bytes options:MTLResourceStorageModePrivate];
        if (!slot->matrix) { [enc endEncoding]; return 0; }
        [enc setComputePipelineState:prepareRows];
        [enc setBuffer:slot->input offset:0 atIndex:0];
        [enc setBuffer:slot->matrix offset:0 atIndex:1];
        [enc setBytes:shapes length:sizeof(Shape) atIndex:2];
        [enc setBuffer:slot->matrix offset:256*padded atIndex:3];
        [enc dispatchThreadgroups:MTLSizeMake(padded/4,1,1) threadsPerThreadgroup:MTLSizeMake(128,1,1)];
        [enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
    }
    [enc setComputePipelineState:prepared ? preparedSearch : searchTiles];
    [enc setBuffer:prepared ? slot->matrix : slot->input offset:0 atIndex:0];
    [enc setBuffer:slot->scratch offset:0 atIndex:1];
    [enc setBytes:shapes length:count*sizeof(Shape) atIndex:2];
    [enc dispatchThreadgroups:MTLSizeMake(nx,ny,count) threadsPerThreadgroup:MTLSizeMake(8,8,1)];

    [enc setComputePipelineState:finishRows];
    [enc setBuffer:slot->scratch offset:0 atIndex:0];
    [enc setBuffer:slot->output offset:0 atIndex:1];
    [enc dispatchThreadgroups:MTLSizeMake(groups,1,count) threadsPerThreadgroup:MTLSizeMake(64,1,1)];
    [enc endEncoding];
    [commands commit];
    [commands waitUntilCompleted];
    if (commands.status != MTLCommandBufferStatusCompleted) {
        fprintf(stderr, "Metal job failed: %s\n", commands.error.localizedDescription.UTF8String);
        return 0;
    }
    memcpy(out,slot->output.contents,outputSize);
    return 1;
}

static int search(const uint8_t *a, size_t na, const uint8_t *b, size_t nb,
                  const uint32_t *jobs, size_t count, uint32_t *out) {
    @autoreleasepool {
        // The preview advances serially. Retain its larger scratch on
        // only one slot, leaving ordinary parallel searches round-robin.
        unsigned index = count > 1 ? 0 : atomic_fetch_add_explicit(&ticket,1,memory_order_relaxed) % depth;
        Slot *slot = &slots[index];
        [slot->lock lock];
        int ok = submit(slot,a,na,b,nb,jobs,count,out);
        [slot->lock unlock];
        return ok;
    }
}

int bsfm_metal_search(const uint8_t *a, size_t na, const uint8_t *b, size_t nb, uint32_t *out) {
    const uint32_t job[] = {0, (uint32_t)na, (uint32_t)na, (uint32_t)nb};
    return search(a,na,b,nb,job,1,out);
}

int bsfm_metal_batch(const uint8_t *input, size_t rows, const uint32_t *jobs, size_t count, uint32_t *out) {
    return search(input,rows,NULL,0,jobs,count,out);
}
