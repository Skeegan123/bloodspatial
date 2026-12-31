#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "device.h"
#include "harmonics.h"
#include <math.h>
#include <stdlib.h>

#define BSPLAT_SHADER(...) @#__VA_ARGS__
#define BSPLAT_EXPAND(...) BSPLAT_SHADER(__VA_ARGS__)
static NSString *const source = @"#include <metal_stdlib>\n"
#include "project.metal"
#include "tiles.metal"
#include "optimize.metal"
;

// Single synchronous CLI session. Training returns counts and tile errors.
// Only evaluation returns RGB. Model and Adam stay here between updates.
static id<MTLDevice> device;
static id<MTLCommandQueue> queue;
static id<MTLComputePipelineState> kernels[6];
static id<MTLBuffer> buffers[19];
static uint32_t maxActive, seedCount, degree;
static uint32_t channels(void) { return 3*degree*(degree+2); }
static uint32_t shHistory(void) { return 2*(channels()+degree); }
static struct { uint32_t w,h,n,capacity; float rate; uint32_t bits,denominator,robust,collect,geometry,slots,limit,limitStretch,bands; float lens[3]; } shape;
static bool training;
static uint32_t stagedRows, reloadedRows, restoredRows;

int bsplat_sh(uint32_t first,uint32_t upload,float *rest,size_t n,float *moments,size_t nm) {
    const uint32_t end=stagedRows ? stagedRows : (training && upload ? restoredRows : shape.n);
    if (!degree || !rest || !n || n%channels() || upload>1 || first>=end) return 0;
    const size_t rows=n/channels();
    if (rows>end-first || rows>BSPLAT_MODEL_BLOCK || nm!=(training ? shHistory()*rows : 0) || (nm && !moments)) return 0;
    if (stagedRows && (upload ? first!=reloadedRows : reloadedRows!=0)) return 0;
    float *values=(float *)buffers[17].contents+(size_t)first*channels();
    if (upload) memcpy(values,rest,4*n);
    else memcpy(rest,values,4*n);
    if (nm) {
        float *state=(float *)buffers[18].contents+(size_t)first*shHistory();
        if (upload) memcpy(state,moments,4*nm);
        else memcpy(moments,state,4*nm);
    }
    return 1;
}

int bsplat_probe(uint32_t requested, uint32_t policy, uint32_t *buffer, size_t n) {
    if (!buffer || n!=1) return 0;
    *buffer=0;
    // A failed session must not expose the last policy or its model.
    queue=nil;
    memset(&shape,0,sizeof(shape));
    maxActive=seedCount=0;
    training=false;
    stagedRows=reloadedRows=0;
    for (unsigned i=0;i<sizeof buffers/sizeof buffers[0];i++) buffers[i]=nil;
    for (unsigned k=0;k<6;k++) kernels[k]=nil;
    device=nil;
    degree=(policy & BSPLAT_DEGREE)>>3;
    if (requested>1 || !bsplat_valid_policy(policy)) return 0;
    shape.limitStretch=policy & BSPLAT_LIMIT_STRETCH;
    @autoreleasepool {
        device = MTLCreateSystemDefaultDevice();
        if (!device || ![device supportsFamily:MTLGPUFamilyApple7]) return 0;
        NSError *error = nil;
        MTLCompileOptions *options = [MTLCompileOptions new];
        // Only compile the requested training objective for this CLI session.
        options.preprocessorMacros=@{@"BSPLAT_SURFACE":@(policy & 3u),@"BSPLAT_DEGREE":@(degree)};
        if (@available(macOS 15.0, *)) options.mathMode = MTLMathModeSafe;
        id<MTLLibrary> library = [device newLibraryWithSource:source options:options error:&error];
        NSArray *names = @[@"project",@"scan",@"scatter",@"order",@"tiles",@"optimize"];
        for (unsigned k=0;k<6;k++) {
            id<MTLFunction> fn = [library newFunctionWithName:names[k]];
            kernels[k] = fn ? [device newComputePipelineStateWithFunction:fn error:&error] : nil;
            if (!kernels[k] || kernels[k].threadExecutionWidth!=32 || kernels[k].maxTotalThreadsPerThreadgroup<((k==1 || k==4) ? 32 : 128)) {
                fprintf(stderr,"BloodSplat Metal initialization failed: %s\n",error.localizedDescription.UTF8String ?: "kernel unavailable");
                return 0;
            }
        }
        queue=[device newCommandQueue];
        if (!queue) return 0;
        *buffer=(uint32_t)MIN(device.maxBufferLength,UINT32_MAX);
        return 1;
    }
}

static bool reserve(unsigned i, size_t bytes) {
    if (!bytes || bytes>device.maxBufferLength) {
        fprintf(stderr,"BloodSplat Metal buffer %u needs %zu bytes, device limit %zu\n",
                i,bytes,(size_t)device.maxBufferLength);
        return false;
    }
    if (buffers[i].length < bytes)
        buffers[i]=[device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    return buffers[i]!=nil;
}

// A completed view leaves no dependencies on either image buffer.
// Size these to the phase and format, independent of the camera mask.
static bool fitImage(unsigned i, size_t bytes) {
    if (buffers[i].length > bytes) buffers[i]=nil;
    return reserve(i,bytes);
}

int bsplat_load(uint32_t w, uint32_t h, uint32_t mode, uint32_t maxRefs, uint32_t cap, const float *model, size_t n) {
    if (!queue || !bsplat_valid_dimensions(w,h) || !model || !n || n%16 || cap>BSPLAT_MAX_SPLATS || n>16*cap) return 0;
    @autoreleasepool {
        restoredRows=0;
        shape.w=w; shape.h=h; shape.n=(uint32_t)n/16;
        if (!maxRefs || maxRefs>BSPLAT_MAX_REFERENCES || mode>3 ||
            (size_t)cap*(mode ? 128 : 64)>device.maxBufferLength ||
            (size_t)maxRefs*(mode ? 36 : 8)>device.maxBufferLength) return 0;
        shape.limit=(uint32_t)MIN(maxRefs,device.maxBufferLength/8);
        training=mode!=0;
        shape.robust=mode>1 ? mode-1 : 0;
        maxActive=training ? cap : shape.n;
        shape.collect=maxActive>shape.n;
        shape.geometry=0;
        unsigned tiles=((w+7)/8)*((h+7)/8);
        shape.capacity=MIN(shape.limit,MAX(shape.capacity,MAX(1024,4*shape.n)));
        shape.slots=(uint32_t)MIN(device.maxBufferLength/36,MIN(shape.capacity,MAX(shape.slots,MAX(1024u,2*shape.n))));
        if (!reserve(0,64*maxActive) || !reserve(1,64*maxActive) || !reserve(2,4*tiles) || !reserve(3,4*(tiles+1)) ||
            !reserve(16,training ? 24*maxActive : 24) || !reserve(6,training ? (size_t)128*maxActive : 4) || !reserve(7,w*h*16) ||
            !reserve(8,w*h*12) || !reserve(9,16) || !reserve(14,32) || !reserve(15,4) || !reserve(13,shape.collect ? 16*maxActive : 16)) return 0;
        if (!reserve(17,degree ? 4ull*maxActive*channels() : 4) ||
            !reserve(18,degree && training ? 4ull*maxActive*shHistory() : 8)) return 0;
        if (training && degree) {
            memset(buffers[17].contents,0,4ull*shape.n*channels());
            memset(buffers[18].contents,0,4ull*shape.n*shHistory());
        }
        // A staged reload has already replaced every row in this buffer.
        if (model!=buffers[0].contents) memcpy(buffers[0].contents,model,n*4);
        stagedRows=reloadedRows=0;
        if (shape.collect) memset(buffers[13].contents,0,16*maxActive);
        if (training) memset(buffers[6].contents,0,(size_t)128*shape.n);
        return 1;
    }
}

int bsplat_surfaces(const float *rows, size_t n) {
    if (!training || !rows || n!=8*shape.n || !reserve(14,32*shape.n)) return 0;
    // Surface constraints are immutable. The spare color lane carries a
    // seed index, exact through the final seed, independent of later growth.
    seedCount=shape.n;
    float *model=buffers[0].contents;
    for (uint32_t i=0;i<seedCount;i++) model[16*i+15]=bsplat_seed(i);
    memcpy(buffers[14].contents,rows,n*4);
    shape.geometry=1;
    return 1;
}

int bsplat_exposure_table_available(void) {
    const char *setting=getenv("BSPLAT_EXPOSURE_TABLE");
    return queue && (!setting || (setting[0]=='1' && !setting[1]));
}
int bsplat_state_available(void) { return queue != nil; }

// All steps and reads complete synchronously. In particular, do not use
// bsplat_window here, since it consumes the live evidence.
int bsplat_state(uint32_t first, uint32_t active, uint32_t restore, float *rows, size_t n,
                 float *adam, size_t nm, float *votes, size_t nv) {
    if (!training || !rows || !adam || (nv && !votes) ||
        !bsplat_state_shape(first,active,restore,n,nm,nv,shape.n,maxActive,shape.collect)) return 0;
    float *model=(float *)buffers[0].contents+16ull*first;
    float *moments=(float *)buffers[6].contents+32ull*first;
    if (!restore) {
        memcpy(rows,model,n*4);
        memcpy(adam,moments,nm*4);
        if (nv) memcpy(votes,(float *)buffers[13].contents+4ull*first,nv*4);
    } else {
        if (first!=restoredRows) return 0;
        if (shape.geometry) {
            for (size_t j=15;j<n;j+=16) {
                double index=bsplat_seed_id(rows[j]);
                if (!(index>=0 && index<seedCount && index==(uint32_t)index)) return 0;
            }
        }
        memcpy(model,rows,n*4);
        memcpy(moments,adam,nm*4);
        if (nv) memcpy((float *)buffers[13].contents+4ull*first,votes,nv*4);
        restoredRows+=(uint32_t)(n/16);
        if (restoredRows==active) {
            shape.n=active;
            shape.collect=nv!=0;
        }
    }
    return 1;
}

// All commands are complete. Retain just the model for the PLY writer.
// A zero active count prevents any rendering until the reload is complete.
int bsplat_finish(uint32_t count) {
    if (!training || !count || count!=shape.n) return 0;
    stagedRows=count;
    reloadedRows=0;
    training=false;
    shape.n=shape.capacity=shape.slots=shape.collect=0;
    for (unsigned i=1;i<sizeof buffers/sizeof buffers[0];i++) {
        if (i!=17) buffers[i]=nil; // Color coefficients survive both PLY passes.
    }
    return 1;
}

// The writer may read the same rows twice. Once the staged PLY is decoded,
// replace each row exactly once in order, restoring evaluation on the last block.
int bsplat_model_block(uint32_t first,uint32_t upload,float *rows,size_t n) {
    if (!rows || !n || n%16 || upload>1 || first>=stagedRows || n>16*(stagedRows-first)) return 0;
    float *model=buffers[0].contents;
    if (!upload) {
        if (reloadedRows) return 0;
        memcpy(rows,model+16*first,n*4);
        return 1;
    }
    if (first!=reloadedRows) return 0;
    memcpy(model+16*first,rows,n*4);
    reloadedRows+=(uint32_t)n/16;
    if (reloadedRows<stagedRows) return 1;
    return bsplat_load(shape.w,shape.h,0,shape.limit,stagedRows,model,16*stagedRows);
}

int bsplat_step(const float *camera, size_t nc, const float *target, size_t nt,
                const uint32_t *packed, size_t np, uint32_t bits, uint32_t denom, float rate,
                const float *ranges, size_t countRanges, float *rgb, size_t nr, uint32_t *stats, size_t ns) {
    unsigned tiles=((shape.w+7)/8)*((shape.h+7)/8), pixels=shape.w*shape.h;
    if (!shape.n || !camera || nc!=(degree ? 35u : 31u) || !rgb || nr!=(rate>0 ? tiles : 3*pixels) ||
        !(rate>=0 && rate<=1) || (rate>0 && !training) || !stats || ns!=2) return 0;
    if (degree) {
        if (!(camera[31]>=0 && camera[31]<=degree && camera[31]==(uint32_t)camera[31])) return 0;
        shape.bands=(uint32_t)camera[31];
        memcpy(shape.lens,camera+32,sizeof(shape.lens));
    }
    if (rate>0 && shape.geometry) {
        if (!ranges || countRanges!=pixels || !reserve(15,4*pixels)) return 0;
        memcpy(buffers[15].contents,ranges,4*pixels);
    } else if (countRanges) return 0;
    shape.rate=rate;
    shape.bits=bits;
    const uint32_t flag=0x80000000u;
    const bool table=(denom&flag)!=0;
    denom&=~flag;
    shape.denominator=denom;
    if (bits) {
        if (!packed || !(bits==8 || bits==10 || bits==12 || bits==16) || !denom || denom>=(1u<<bits) ||
            np>4*pixels || np<2*((pixels+31)/32)+1) return 0;
        uint32_t valid=0;
        for (unsigned k=0;k<(pixels+31)/32;k++) {
            if (packed[2*k]!=valid) return 0;
            if (k+1==(pixels+31)/32 && pixels%32 && (packed[2*k+1]>>(pixels%32))) return 0;
            valid+=__builtin_popcount(packed[2*k+1]);
        }
        if (valid>pixels || np!=2*((pixels+31)/32)+(valid*3*bits+31)/32+1) return 0;
        if (table) {
            if (!target || nt!=(1u<<bits) || np+nt>4*pixels) return 0;
            for (size_t j=0;j<nt;j++) if (!(target[j]>=0 && target[j]<=1)) return 0;
            // The shader needs the offset past the packed lookahead word.
            shape.denominator=flag|(uint32_t)np;
        }
        // Leave space for the same format on every mask, including
        // alternating corrected and unit-gain photographs.
        unsigned words=2*((pixels+31)/32)+(pixels*3*bits+31)/32+1+(1u<<bits);
        if (!fitImage(7,4*MIN(words,4*pixels))) return 0;
        uint32_t *data=buffers[7].contents;
        memcpy(data,packed,np*4);
        if (table) memcpy(data+np,target,nt*4);
    } else {
        if (table || !target || nt!=4*pixels || !fitImage(7,nt*4)) return 0;
        memcpy(buffers[7].contents,target,nt*4);
    }
    // Initial scoring writes RGB. Training only writes one loss per tile.
    if (!fitImage(8,nr*4)) return 0;
    // Budget bounding boxes as on CPU. Only the rendered prefix of
    // each tile needs gradients. Retry either overflow before Adam.
    for (;;) @autoreleasepool {
        if (!reserve(4,8*shape.capacity) || !reserve(5,rate>0 ? 36*shape.slots : 36) ||
            !reserve(12,rate>0 && shape.collect ? 8*shape.slots : 8)) return 0;
        memset(buffers[9].contents,0,16);
        memset(buffers[2].contents,0,4*tiles);
        id<MTLCommandBuffer> cmd=[queue commandBuffer];
        id<MTLComputeCommandEncoder> enc=[cmd computeCommandEncoder];
        if (!enc) return 0;
        for (unsigned i=0;i<10;i++) [enc setBuffer:buffers[i] offset:0 atIndex:i];
        [enc setBuffer:buffers[12] offset:0 atIndex:12];
        [enc setBuffer:buffers[13] offset:0 atIndex:13];
        [enc setBuffer:buffers[14] offset:0 atIndex:14];
        [enc setBuffer:buffers[15] offset:0 atIndex:15];
        [enc setBuffer:buffers[16] offset:0 atIndex:16];
        [enc setBuffer:buffers[17] offset:0 atIndex:17];
        [enc setBuffer:buffers[18] offset:0 atIndex:18];
        [enc setBytes:camera length:4*nc atIndex:10];
        [enc setBytes:&shape length:sizeof(shape) atIndex:11];
        BSplatGrid grid=bsplat_grid(shape.n);
        MTLSize rows=MTLSizeMake(grid.x,grid.y,1);
        MTLSize image=MTLSizeMake((shape.w+7)/8,(shape.h+7)/8,1);
        MTLSize count[]={rows,MTLSizeMake(1,1,1),rows,image,image,rows};
        unsigned width[]={128,32,128,128,32,128};
        for (unsigned k=0;k<(rate>0 ? 6 : 5);k++) {
            if (k) [enc memoryBarrierWithScope:MTLBarrierScopeBuffers];
            [enc setComputePipelineState:kernels[k]];
            [enc dispatchThreadgroups:count[k] threadsPerThreadgroup:MTLSizeMake(width[k],1,1)];
        }
        [enc endEncoding];
        [cmd commit];
        [cmd waitUntilCompleted];
        if (cmd.status!=MTLCommandBufferStatusCompleted) {
            fprintf(stderr,"BloodSplat Metal error: %s\n",cmd.error.localizedDescription.UTF8String);
            return 0;
        }
        const uint32_t *result=buffers[9].contents;
        if (result[2]&8) return -2;
        if (result[2]==2 || result[2]==4) {
            bool refs=result[2]==2;
            unsigned need=refs ? result[0] : result[3];
            unsigned ceiling=refs ? shape.limit : (uint32_t)MIN(shape.capacity,device.maxBufferLength/36);
            uint32_t *capacity=refs ? &shape.capacity : &shape.slots;
            if (need<=*capacity || need>ceiling) return refs ? -2 : -1;
            *capacity=MIN(ceiling,need+MAX(1024u,need/8));
            if (refs) buffers[4]=nil;
            else { buffers[5]=nil; buffers[12]=nil; }
            continue;
        }
        if (result[2]) return -1;
        stats[0]=result[0];
        stats[1]=result[1];
        memcpy(rgb,buffers[8].contents,nr*4);
        return 1;
    }
}

// All commands have completed before a window is read. Blood chooses
// disjoint slots and computes replacement parameters on both backends.
int bsplat_window(float *metrics, size_t nm, float *logits, size_t n, uint32_t last) {
    if (!shape.collect || !metrics || !logits || n!=shape.n || nm!=4*n) return 0;
    memcpy(metrics,buffers[13].contents,nm*4);
    memset(buffers[13].contents,0,nm*4);
    const float *model=buffers[0].contents;
    for (size_t i=0;i<n;i++) logits[i]=model[16*i+3];
    if (last) {
        shape.collect=0;
        // Only dummy bindings remain live after the final density window.
        buffers[12]=nil;
        buffers[13]=nil;
        if (!reserve(12,8) || !reserve(13,16)) return 0;
    }
    return 1;
}

int bsplat_gather(const uint32_t *sources, size_t n, float *rows, size_t nr) {
    if (!training || !sources || !rows || n>shape.n || nr!=16*n) return 0;
    const float *model=buffers[0].contents;
    for (size_t i=0;i<n;i++) {
        if (sources[i]>=shape.n) return 0;
        memcpy(rows+16*i,model+16*sources[i],64);
    }
    return 1;
}

int bsplat_replace(const uint32_t *slots, size_t n, const float *rows, size_t nr, uint32_t active) {
    if (!training || !slots || !rows || n>maxActive || nr!=16*n || active<shape.n || active>maxActive) return 0;
    // The Blood planner sends a parent slot followed by its other child.
    if (n%2 || n>active) return 0;
    // A destination cannot also be a parent. Check the entire batch before
    // touching model, optimizer or harmonic data. One bit per active slot.
    uint8_t *used=calloc((active+7u)/8u,1);
    if (!used) return 0;
    uint32_t next=shape.n;
    for (size_t i=0;i<n;i++) {
        uint32_t id=slots[i];
        uint8_t bit=1u<<(id%8);
        if (id>next || id>=active || (!(i%2) && id>=shape.n) || (used[id/8]&bit)) {
            free(used);
            return 0;
        }
        used[id/8]|=bit;
        if (id==next) next++;
    }
    free(used);
    if (next!=active) return 0;
    float *model=buffers[0].contents;
    if (shape.geometry) for (size_t i=0;i<n;i+=2) {
        if (slots[i]>=shape.n) return 0;
        float seed=model[16*slots[i]+15];
        double index=bsplat_seed_id(seed);
        if (!(index>=0 && index<seedCount && seed==rows[16*i+15] && seed==rows[16*i+31])) return 0;
    }
    uint8_t *moments=buffers[6].contents;
    for (size_t i=0;i<n;i++) {
        memcpy(model+16*slots[i],rows+16*i,64);
        memset(moments+128*slots[i],0,128);
        if (degree) {
            if (i%2) {
                float *colors=buffers[17].contents;
                memmove(colors+(size_t)channels()*slots[i],colors+(size_t)channels()*slots[i-1],4*channels());
            }
            memset((float *)buffers[18].contents+(size_t)shHistory()*slots[i],0,4*shHistory());
        }
    }
    shape.n=active;
    return 1;
}
