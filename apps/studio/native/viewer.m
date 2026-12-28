#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "../../splat/native/harmonics.h"

#define BST_SHADER(...) @#__VA_ARGS__
#define BST_EXPAND(...) BST_SHADER(__VA_ARGS__)
static NSString *const source=@"#include <metal_stdlib>\n"
#include "viewer.metal"
;

// One synchronous Studio session. The model is copied once. Only the
// camera, indirect argument reset and finished pixels cross per frame.
enum { Rows,SH,Sprites,Keys,Dense,Counts,Ranks,Bases,Args,BufferCount };
enum { Visible,Scan,Compact,Histogram,Scatter,Verify,Pack,KernelCount };
typedef struct { float camera[26]; uint32_t w,h,n; float focal,pad[2]; } View;
typedef struct {
    MTLDrawPrimitivesIndirectArguments draw;
    uint32_t groups[4],failed,tiles,padding[2];
} Arguments;
_Static_assert(sizeof(View)==128 && sizeof(Arguments)==48,"Metal constant layout changed");
static id<MTLDevice> device;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> kernels[KernelCount];
static id<MTLRenderPipelineState> pipeline;
static id<MTLBuffer> buffers[BufferCount],pixels;
static id<MTLTexture> image;
static uint32_t count,rowStride;

void bst_metal_close_v3(void) {
    count=0;
    pixels=nil;
    image=nil;
    for (unsigned i=0;i<BufferCount;i++) buffers[i]=nil;
    for (unsigned i=0;i<KernelCount;i++) kernels[i]=nil;
    pipeline=nil;
    queue=nil;
    device=nil;
}

static int compileViewer(uint32_t degree) {
    MTLCompileOptions *options=[MTLCompileOptions new];
    options.preprocessorMacros=@{@"BST_DEGREE":@(degree)};
    if (@available(macOS 15.0,*)) options.mathMode=MTLMathModeSafe;
    else options.fastMathEnabled=NO;
    NSError *error=nil;
    id<MTLLibrary> library=[device newLibraryWithSource:source options:options error:&error];
    NSArray *names=@[@"visible",@"scan",@"compact",@"histogram",@"scatter",@"verifyDepth",@"packPixels"];
    for (unsigned i=0;i<KernelCount;i++) {
        id<MTLFunction> fn=[library newFunctionWithName:names[i]];
        kernels[i]=fn ? [device newComputePipelineStateWithFunction:fn error:&error] : nil;
        if (!kernels[i] || kernels[i].threadExecutionWidth!=32 ||
            kernels[i].maxTotalThreadsPerThreadgroup<(i==Scan ? 32 : 256)) {
            fprintf(stderr,"Studio Metal initialization failed: %s\n",error.localizedDescription.UTF8String ?: "kernel unavailable");
            return 0;
        }
    }
    MTLRenderPipelineDescriptor *desc=[MTLRenderPipelineDescriptor new];
    desc.vertexFunction=[library newFunctionWithName:@"studio_quad"];
    desc.fragmentFunction=[library newFunctionWithName:@"blend"];
    if (!desc.vertexFunction || !desc.fragmentFunction) return 0;
    desc.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA32Float;
    pipeline=[device newRenderPipelineStateWithDescriptor:desc error:&error];
    if (!pipeline) fprintf(stderr,"Studio Metal pipeline failed: %s\n",error.localizedDescription.UTF8String);
    return pipeline!=nil;
}

static int fits(uint64_t bytes) {
    uint64_t limit=device.recommendedMaxWorkingSetSize;
    return bytes<=limit && device.currentAllocatedSize<=limit-bytes;
}

static int upload(const float *rows,uint64_t n,const float *sh,uint32_t degree,uint32_t stride) {
    if (!rows || !n || (stride!=16 && stride!=20) || n>UINT32_MAX/128u || degree>3 || (degree && !sh)) return 0;
    device=MTLCreateSystemDefaultDevice();
    if (!device || !device.hasUnifiedMemory || ![device supportsFamily:MTLGPUFamilyApple7]) return 0;
    // The histogram doubles as the per-block visibility scan. Every row
    // can survive and all indirect counts remain addressable as uint32.
    size_t bytes[BufferCount]={4*stride*n,degree ? 12*n*degree*(degree+2) : 4,64*n,8*n,8*n,
                               256*4*((n+511)/512),2*n,256*4,sizeof(Arguments)};
    uint64_t total=0;
    for (unsigned i=0;i<BufferCount;i++) {
        if (bytes[i]>device.maxBufferLength) return 0;
        total+=bytes[i];
    }
    if (!fits(total) || !compileViewer(degree)) return 0;
    queue=[device newCommandQueue];
    if (!queue) return 0;
    for (unsigned i=0;i<BufferCount;i++) {
        MTLResourceOptions mode=(i==Rows || i==SH || i==Args) ?
            MTLResourceStorageModeShared : MTLResourceStorageModePrivate;
        buffers[i]=[device newBufferWithLength:bytes[i] options:mode];
        if (!buffers[i]) return 0;
    }
    memcpy(buffers[Rows].contents,rows,bytes[Rows]);
    if (degree) memcpy(buffers[SH].contents,sh,bytes[SH]);
    count=(uint32_t)n;
    rowStride=stride;
    return 1;
}

int bst_metal_upload_v3(const float *rows,uint64_t n,const float *sh,uint32_t degree,uint32_t stride) {
    @autoreleasepool {
        bst_metal_close_v3();
        if (upload(rows,n,sh,degree,stride)) return 1;
        bst_metal_close_v3();
        return 0;
    }
}

static int surface(uint32_t w,uint32_t h) {
    if (image.width==w && image.height==h && pixels) return 1;
    image=nil;
    size_t size=4ull*w*h;
    if (pixels.length<size) pixels=nil;
    if (size>device.maxBufferLength || !fits(4*size+(pixels ? 0 : size))) return 0;
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Float
        width:w height:h mipmapped:NO];
    desc.storageMode=MTLStorageModePrivate;
    desc.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead;
    image=[device newTextureWithDescriptor:desc];
    if (!pixels) pixels=[device newBufferWithLength:size options:MTLResourceStorageModeShared];
    return image && pixels;
}

static void dispatch(id<MTLComputeCommandEncoder> enc,unsigned kernel,unsigned groups,uint32_t param) {
    if (kernel!=Visible) [enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
    [enc setComputePipelineState:kernels[kernel]];
    [enc setBytes:&param length:sizeof(param) atIndex:10];
    MTLSize threads=MTLSizeMake(kernel==Scan ? 32 : 256,1,1);
    if (groups) [enc dispatchThreadgroups:MTLSizeMake(groups,1,1) threadsPerThreadgroup:threads];
    else [enc dispatchThreadgroupsWithIndirectBuffer:buffers[Args]
        indirectBufferOffset:offsetof(Arguments,groups) threadsPerThreadgroup:threads];
}

int bst_metal_draw_v3(const float *camera,uint32_t width,uint32_t height,float focal,uint32_t *rgba) {
    if (!count || !camera || !rgba || !width || !height || width>16384 || height>16384 ||
        width*height>33554432 || !(focal>0 && isfinite(focal))) return 0;
    for (unsigned i=0;i<26;i++) if (!isfinite(camera[i])) return 0;
    @autoreleasepool {
        if (!surface(width,height)) return -2;
        View view={.w=width,.h=height,.n=count,.focal=focal};
        memcpy(view.camera,camera,sizeof(view.camera));
        view.camera[15]=(float)(rowStride/4);
        Arguments *args=buffers[Args].contents;
        memset(args,0,sizeof(*args));
        id<MTLCommandBuffer> cmd=[queue commandBuffer];
        id<MTLComputeCommandEncoder> enc=[cmd computeCommandEncoder];
        if (!enc) return 0;
        for (unsigned i=0;i<BufferCount;i++) [enc setBuffer:buffers[i] offset:0 atIndex:i];
        [enc setBytes:&view length:sizeof(view) atIndex:9];
        unsigned blocks=(count+255)/256;
        dispatch(enc,Visible,blocks,0);
        dispatch(enc,Scan,1,0);
        dispatch(enc,Compact,blocks,0);
        for (unsigned pass=0;pass<4;pass++) {
            [enc setBuffer:buffers[pass%2 ? Keys : Dense] offset:0 atIndex:3];
            [enc setBuffer:buffers[pass%2 ? Dense : Keys] offset:0 atIndex:4];
            dispatch(enc,Histogram,0,pass*8);
            dispatch(enc,Scan,256,1);
            dispatch(enc,Scan,1,2);
            dispatch(enc,Scatter,0,pass*8);
        }
        dispatch(enc,Verify,0,0);
        [enc endEncoding];

        MTLRenderPassDescriptor *pass=[MTLRenderPassDescriptor renderPassDescriptor];
        pass.colorAttachments[0].texture=image;
        pass.colorAttachments[0].loadAction=MTLLoadActionClear;
        pass.colorAttachments[0].clearColor=MTLClearColorMake(0,0,0,1);
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;
        id<MTLRenderCommandEncoder> render=[cmd renderCommandEncoderWithDescriptor:pass];
        if (!render) return 0;
        [render setRenderPipelineState:pipeline];
        [render setVertexBuffer:buffers[Sprites] offset:0 atIndex:0];
        [render setVertexBuffer:buffers[Dense] offset:0 atIndex:1];
        [render setVertexBytes:&view length:sizeof(view) atIndex:2];
        [render drawPrimitives:MTLPrimitiveTypeTriangleStrip indirectBuffer:buffers[Args] indirectBufferOffset:0];
        [render endEncoding];

        enc=[cmd computeCommandEncoder];
        if (!enc) return 0;
        [enc setComputePipelineState:kernels[Pack]];
        [enc setTexture:image atIndex:0];
        [enc setBuffer:pixels offset:0 atIndex:0];
        [enc setBuffer:buffers[Args] offset:0 atIndex:8];
        [enc dispatchThreads:MTLSizeMake(width,height,1) threadsPerThreadgroup:MTLSizeMake(16,16,1)];
        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        if (cmd.status!=MTLCommandBufferStatusCompleted) return 0;
        if (args->failed & 4) return -1;
        if (args->failed) return args->failed==2 ? -2 : 0;
        memcpy(rgba,pixels.contents,4ull*width*height);
        return 1;
    }
}
