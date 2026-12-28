// The host stringifies these fragments. Share the trainer's real SH order,
// keeping just basis values (no derivatives) for the inspection camera.
BST_SHADER(
using namespace metal;
struct View { float4 x,y,z,low,residual,metric; float2 crossTerms; uint w,h,n; float focal; };
struct Row { float4 centerOpacity,x,y,z; };
struct Sprite { float4 centerSpan,conicOpacity,colorShear,support; };
struct Args { uint4 draw,groups; atomic_uint failed,tiles; };
constant uint terms=BST_DEGREE*(BST_DEGREE+2);

inline void failFrame(device Args &args) {
    atomic_fetch_or_explicit(&args.failed,1u,memory_order_relaxed);
}
)
#include "depth.h"
BST_EXPAND(BST_DEPTH_KEY(float3,))
#include "support.h"
BST_EXPAND(BST_SUPPORT(float3,float4))
#define BST_VALUE(v,...) (v)
BST_EXPAND(
inline void basis(float3 d,thread float *p) { BSPLAT_SH_BASIS(BST_VALUE) }
)
BST_SHADER(
inline float energy(float2 d,float3 conic) {
    float a=conic.x,b=conic.y,c=conic.z;
    float residual=d.y-b*d.x;
    return a<0 ? -a*d.x*d.x+c*residual*residual :
        (a*d.x+b*d.y)*d.x+(b*d.x+c*d.y)*d.y;
}

// The camera rows map world to right, down, forward. Their fourth
// components contain the high part of the eye in model coordinates.
inline bool project(device const float4 *rows,constant View &v,device Args &args,device const float *sh,
                    uint id,thread Sprite &s,thread uint &depth,thread uint &tiles,thread uint &index) {
    uint stride=uint(v.low.w),base=id*stride;
    Row g={rows[base],rows[base+1],rows[base+2],rows[base+3]};
    if (!all(isfinite(g.centerOpacity)) || !all(isfinite(g.x)) || !all(isfinite(g.y)) ||
        !all(isfinite(g.z)) || !(g.centerOpacity.w>=0 && g.centerOpacity.w<=1)) {
        failFrame(args);
        return false;
    }
    // Sort by world distance. Applying the camera rotation in float
    // first can flip the order of two tied layers while looking around.
    float3 eye=float3(v.x.w,v.y.w,v.z.w);
    float3 low=stride==5 ? rows[base+4].xyz : float3(0.0f);
    float3 ray=(g.centerOpacity.xyz-eye)+(low-v.low.xyz);
    float distance2=dot(ray,ray);
    float3x3 rt=float3x3(v.x.xyz,v.y.xyz,v.z.xyz);
    float3 p=ray*rt+v.residual.xyz;
    if (v.residual.w!=0 || dot(v.residual.xyz,v.residual.xyz)>1e-20f) distance2=dot(p,p);
    if (!isfinite(distance2) || dot(ray,ray)<dot(eye,eye)*1e-18f) {
        atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        return false;
    }
    // With a large origin and a rounded pose the residual may be as
    // large as the eye-relative point. Compensating that key needs f64.
    if (dot(v.residual.xyz,v.residual.xyz)>0.0001f*distance2) {
        atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        return false;
    }
    if (p.z<=0 || g.centerOpacity.w==0) return false;
    float2 size=float2(v.w,v.h), d=p.xy/p.z, uv=size*0.5f+v.focal*d;
    if (!(distance2>1e-24f && p.z>=sqrt(distance2)*2.67948966e-8f)) return false;
    float3x3 axes=float3x3(g.x.xyz,g.y.xyz,g.z.xyz);
    bool outside=any(uv<0 || uv>=size);
    // At a viewport edge, rounding the center can switch the depth test.
    float epsilon=4e-6f*max(max(size.x,size.y),v.focal);
    bool edge=all(uv>=-epsilon) && all(uv<=size+epsilon) && any(min(uv,size-uv)<=epsilon);
    bool uncertain=false;
    float3 axisZ=v.z.xyz*axes;
    if (outside || edge) {
        // Include the size of the original axes when the dot product
        // cancels, along with split eye and model rounding at large origins.
        float axis2=dot(g.x.xyz,g.x.xyz)+dot(g.y.xyz,g.y.xyz)+dot(g.z.xyz,g.z.xyz);
        float positionError=1e-6f*(length(ray)+length(v.residual.xyz))+
                            2e-7f*(length(low)+length(v.low.xyz))+2e-15f*length(eye);
        float error=positionError+3e-6f*sqrt(axis2);
        // The reference sphere test can admit a slightly long forward row.
        if (v.residual.w!=0) error+=7e-6f*p.z;
        float sigma=length(axisZ);
        float gap=3*sigma-p.z;
        if (!edge && gap>error) return false;
        uncertain=gap>=-error;
        if (sigma>=0.12f*p.z) {
            // At full correction, a separating side of the padded image
            // cone excludes the whole ellipsoid, even at grazing depth.
            float2 r=(0.5f*size+1.14316767f)/v.focal;
            float2 beyond=abs(p.xy)-p.z*r;
            if (beyond.x>3*length((sign(p.x)*v.x.xyz-r.x*v.z.xyz)*axes)+4*error*(1+r.x) ||
                beyond.y>3*length((sign(p.y)*v.y.xyz-r.y*v.z.xyz)*axes)+4*error*(1+r.y)) return false;
        }
        // The reference tests the unrounded center at the half-pixel
        // resolution limit. Never flip a whole layer on a rounded tie.
        float extent=max(abs(uv.x),abs(uv.y));
        if (abs(extent-8388608.0f)*p.z <= 4*p.z+(v.focal+8421376.0f)*positionError) {
            atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
            return false;
        }
        if (extent>=8388608.0f) return false;
    }
    float k=v.focal/p.z;
    float3 x=((v.x.xyz-d.x*v.z.xyz)*k)*axes;
    float3 y=((v.y.xyz-d.y*v.z.xyz)*k)*axes;
    float xx=dot(x,x)+0.3f, xy=dot(x,y), yy=dot(y,y)+0.3f;
    float2 span=3*sqrt(float2(xx,yy));
    // Include tangencies after packing the inverse and clipping the quad.
    float2 pad=0.01f+0.0003f*span;
    if (any(abs(uv-0.5f*size)>0.5f*(size-1)+span+pad)) return false;
    float3 normal=cross(x,y);
    float det=dot(normal,normal)+0.3f*(dot(x,x)+dot(y,y))+0.09f;
    bool factored=det<0.001f*xx*yy;
    if (!(det>0 && isfinite(det)) || (factored && xx>8.50705917e37f)) {
        atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        return false;
    }
    float2 ab=factored ? float2(-1/xx,xy/xx) : float2(yy/det,-xy/det);
    s.conicOpacity=float4(ab,xx/det,g.centerOpacity.w);
    if (outside) {
        // Minimize along each facing edge of the pixel-center rectangle.
        float2 lo=0.5f-uv, hi=size-0.5f-uv;
        float2 edge=clamp(float2(0),lo,hi);
        float2 other=clamp(edge*xy/float2(xx,yy),lo.yx,hi.yx);
        if (energy(float2(edge.x,other.x),s.conicOpacity.xyz)>9.01f &&
            energy(float2(other.y,edge.y),s.conicOpacity.xyz)>9.01f) return false;
    }
    // A grazing center whose ellipse misses the viewport cannot affect
    // a pixel. Only request host precision for a possible contributor.
    if (uncertain) {
        atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        return false;
    }
    s.support=raySupport(x,y,axisZ/p.z,normal,det);
    if (!all(isfinite(s.support))) {
        atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        return false;
    }
    float3 color=float3(g.x.w,g.y.w,g.z.w);
    if (terms) {
        float weights[15];
        basis(normalize(ray),weights);
        for (uint c=0;c<3;c++)
            for (uint j=0;j<terms;j++) color[c]+=weights[j]*sh[(3*id+c)*terms+j];
        if (!all(isfinite(color))) { failFrame(args); return false; }
        color=max(color,0.0f);
    }
    uint2 lo=uint2(clamp(uv-span,float2(0),size-1))/8;
    uint2 hi=uint2(clamp(uv+span,float2(0),size-1))/8;
    tiles=(hi.x-lo.x+1)*(hi.y-lo.y+1);
    // A sheared quad bounds the completed square, reducing overdraw for
    // tilted needles. Keep extreme projections axis-aligned for clipping.
    float shear=0;
    if (all(span<8192.0f) && xy*xy>0.25f*xx*yy) {
        shear=(span.x+pad.x)*(xy/xx);
        span.y=3*sqrt(det/xx);
        pad.y+=abs(xy/xx)*pad.x;
    }
    s.centerSpan=float4(uv,span+pad);
    s.colorShear=float4(color,shear);
    // The low parts are rounded independently. Their error can move
    // adjacent depth keys into a tie at a distant world origin.
    if (dot(abs(ray),abs(low)+abs(v.low.xyz))>0.125f*dot(ray,ray)) {
        atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        return false;
    }
    // |R*ray+c|^2 = |ray|^2 + ray'(R'R-I)*ray + c'(2*p-c).
    float extra=dot(v.residual.xyz,2*p-v.residual.xyz);
    // Even sub-threshold metric terms can decide an adjacent depth tie.
    extra+=dot(ray*ray,v.metric.xyz)+dot(ray*ray.yzx,float3(v.metric.w,v.crossTerms));
    float3 k2=depthKey(g.centerOpacity.xyz,eye,low,v.low.xyz,v.residual.xyz,v.residual.w,extra);
    depth=as_type<uint>(k2.x);
    float midpoint=min(0.5f*(k2.x-as_type<float>(depth-1u))+k2.y,
                   0.5f*(as_type<float>(depth+1u)-k2.x)-k2.y);
    if (v.n>1 && !(k2.z<k2.x*5.9e-8f)) {
        atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        return false;
    }
    if (midpoint<=k2.z) index|=0x80000000u;
    return true;
}

// Compact in input order within each 256-row block. The next scan
// concatenates the blocks in order, so even rounded depth ties are stable.
kernel void visible(device const float4 *rows [[buffer(0)]],device const float *sh [[buffer(1)]],
                    device Sprite *sprites [[buffer(2)]],device uint2 *keys [[buffer(3)]],
                    device uint *counts [[buffer(5)]],device Args &args [[buffer(8)]],
                    constant View &v [[buffer(9)]],uint block [[threadgroup_position_in_grid]],
                    uint lane [[thread_index_in_simdgroup]],uint group [[simdgroup_index_in_threadgroup]]) {
    threadgroup uint sums[8];
    uint id=block*256+group*32+lane,depth=0,tiles=0;
    Sprite s;
    uint index=id;
    uint live=id<v.n && project(rows,v,args,sh,id,s,depth,tiles,index);
    uint rank=simd_prefix_exclusive_sum(live), count=simd_sum(live), refs=simd_sum(tiles);
    if (!lane) {
        sums[group]=count;
        if (refs && atomic_fetch_add_explicit(&args.tiles,refs,memory_order_relaxed)>0xffffffffu/48u-refs)
            atomic_fetch_or_explicit(&args.failed,2u,memory_order_relaxed);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (uint i=0;i<group;i++) rank+=sums[i];
    if (live) {
        keys[block*256+rank]=uint2(depth,index);
        sprites[id]=s;
    }
    if ((id&255u)==255u) counts[block]=rank+live;
}
)

BST_SHADER(
// One SIMD group per contiguous run. Scan block lengths first, then the
// block histogram of each byte value and finally the 256 column totals.
kernel void scan(device uint *counts [[buffer(5)]],device uint *bases [[buffer(7)]],
                 device Args &args [[buffer(8)]],constant View &v [[buffer(9)]],
                 constant uint &stage [[buffer(10)]],uint bin [[threadgroup_position_in_grid]],
                 uint lane [[thread_index_in_simdgroup]]) {
    uint n=stage==0 ? (v.n+255)/256 : stage==1 ? args.groups.x : 256;
    device uint *data=stage==2 ? bases : counts+bin*n;
    uint sum=0;
    for (uint start=0;start<n;start+=32) {
        uint i=start+lane, value=i<n ? data[i] : 0;
        uint pos=sum+simd_prefix_exclusive_sum(value);
        if (i<n) data[i]=pos;
        sum+=simd_sum(value);
    }
    if (!lane && stage==0) {
        counts[n]=sum;
        float3 x=v.x.xyz,y=v.y.xyz;
        if (!(abs(length(x)-1)<1e-6f && abs(length(y)-1)<1e-6f &&
              abs(dot(x,y))<1e-6f && length(cross(x,y)-v.z.xyz)<1e-6f))
            atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
        if (atomic_load_explicit(&args.failed,memory_order_relaxed)) sum=0;
        args.draw=uint4(4,sum,0,0);
        args.groups=uint4(max(1u,(sum+511)/512),1,1,0);
    }
    if (!lane && stage==1) bases[bin]=sum;
}

kernel void compact(device const uint2 *keys [[buffer(3)]],device uint2 *dense [[buffer(4)]],
                    device const uint *counts [[buffer(5)]],uint id [[thread_position_in_grid]]) {
    uint block=id/256, dest=counts[block]+(id&255);
    if (dest<counts[block+1]) dense[dest]=keys[id];
}

// Stable byte radix. Each of 16 consecutive 32-key runs has at most
// one leader per digit. Its lane mask gives both count and local rank.
// Scanning these counts per digit extends ranks across the 512-key block.
kernel void histogram(device const uint2 *src [[buffer(3)]],device uint *counts [[buffer(5)]],
                      device ushort *ranks [[buffer(6)]],device const Args &args [[buffer(8)]],
                      constant uint &shift [[buffer(10)]],uint block [[threadgroup_position_in_grid]],
                      uint lane [[thread_index_in_simdgroup]],uint group [[simdgroup_index_in_threadgroup]]) {
    threadgroup ushort runs[16][256];
    uint tid=32*group+lane;
    for (uint j=0;j<16;j++) runs[j][tid]=0;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    uint digit[2],rank[2];
    for (uint j=0;j<2;j++) {
        uint i=block*512+j*256+tid;
        digit[j]=i<args.draw.y ? (src[i].x>>shift)&255 : 0;
        uint same=simd_sum(i<args.draw.y ? 1u<<lane : 0u);
        for (uint bit=1;bit<256;bit*=2) {
            uint ones=simd_sum((digit[j]&bit) ? 1u<<lane : 0u);
            same&=(digit[j]&bit) ? ones : ~ones;
        }
        rank[j]=popcount(same&((1u<<lane)-1));
        if (same && !rank[j]) runs[j*8+group][digit[j]]=ushort(popcount(same));
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    ushort sum=0;
    for (uint j=0;j<16;j++) {
        ushort value=runs[j][tid];
        runs[j][tid]=sum;
        sum+=value;
    }
    counts[tid*args.groups.x+block]=sum;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (uint j=0;j<2;j++) {
        uint i=block*512+j*256+tid;
        if (i<args.draw.y) ranks[i]=ushort(rank[j]+runs[j*8+group][digit[j]]);
    }
}

kernel void scatter(device const uint2 *src [[buffer(3)]],device uint2 *dst [[buffer(4)]],
                    device const uint *counts [[buffer(5)]],device const ushort *ranks [[buffer(6)]],
                    device const uint *bases [[buffer(7)]],device const Args &args [[buffer(8)]],
                    constant uint &shift [[buffer(10)]],uint block [[threadgroup_position_in_grid]],
                    uint tid [[thread_index_in_threadgroup]]) {
    for (uint i=block*512+tid;i<min(args.draw.y,(block+1)*512);i+=256) {
        uint2 key=src[i];
        uint digit=(key.x>>shift)&255;
        dst[bases[digit]+counts[digit*args.groups.x+block]+ranks[i]]=key;
    }
}
)

BST_SHADER(
// Check only ambiguous depths within two sorted bins. Include the
// horizontal shear in the vertical extent of each quad.
kernel void verifyDepth(device const Sprite *sprites [[buffer(2)]],device const uint2 *keys [[buffer(4)]],
                        device Args &args [[buffer(8)]],uint block [[threadgroup_position_in_grid]],
                        uint tid [[thread_index_in_threadgroup]]) {
    uint start=block*512+tid;
    for (uint i=start;i<min(start+512,args.draw.y);i+=256) {
        uint2 a=keys[i];
        if ((a.y&0x80000000u)==0) continue;
        Sprite s=sprites[a.y&0x7fffffffu];
        for (uint j=1;j<=32;j++) {
            bool left=j<=i && a.x-keys[i-j].x<=2;
            bool right=i+j<args.draw.y && keys[i+j].x-a.x<=2;
            if (!left && !right) break;
            for (uint side=0;side<2;side++) {
                if (side==0 ? !left : !right) continue;
                uint k=side==0 ? i-j : i+j;
                Sprite t=sprites[keys[k].y&0x7fffffffu];
                float2 span=s.centerSpan.zw+t.centerSpan.zw;
                span.y+=abs(s.colorShear.w)+abs(t.colorShear.w);
                if (j==32 || all(abs(s.centerSpan.xy-t.centerSpan.xy)<=span)) {
                    atomic_fetch_or_explicit(&args.failed,4u,memory_order_relaxed);
                    return;
                }
            }
        }
    }
}
)

BST_SHADER(
struct Quad {
    float4 position [[position]];
    float2 center [[flat]];
    float4 conicOpacity [[flat]];
    float3 color [[flat]];
    float4 support [[flat]];
};

vertex Quad studio_quad(device const Sprite *sprites [[buffer(0)]],device const uint2 *order [[buffer(1)]],
                 constant View &v [[buffer(2)]],uint vertexID [[vertex_id]],uint instance [[instance_id]]) {
    Sprite s=sprites[order[instance].y&0x7fffffffu];
    float2 corner=float2(vertexID&1,vertexID>>1)*2-1;
    float2 xy=s.centerSpan.xy+corner*s.centerSpan.zw;
    xy.y+=corner.x*s.colorShear.w;
    if (s.colorShear.w==0) xy=clamp(xy,float2(0),float2(v.w,v.h));
    float2 clip=(2*xy/float2(v.w,v.h)-1)*float2(1,-1);
    return Quad{float4(clip,0,1),s.centerSpan.xy,s.conicOpacity,s.colorShear.xyz,s.support};
}

// Apple framebuffer fetch blends in primitive order, keeping remaining
// transmission and unclipped radiance in float until the final byte pack.
fragment float4 blend(Quad q [[stage_in]],float4 accumulated [[color(0)]]) {
    float2 d=q.position.xy-q.center;
    float r2=energy(d,q.conicOpacity.xyz);
    if (r2>9 || accumulated.w<0.0001f) return accumulated;
    r2=rayDistance(r2,d.x,d.y,q.support);
    if (r2>9) return accumulated;
    float alpha=q.conicOpacity.w*exp(-0.5f*r2);
    return float4(accumulated.xyz+accumulated.w*alpha*q.color,accumulated.w*(1-alpha));
}

kernel void packPixels(texture2d<float,access::read> image [[texture(0)]],
                       device uint *rgba [[buffer(0)]],device Args &args [[buffer(8)]],
                       uint2 p [[thread_position_in_grid]]) {
    float3 rgb=image.read(p).xyz;
    if (!all(isfinite(rgb))) { failFrame(args); return; }
    uint3 c=uint3(saturate(rgb)*255+0.5f);
    rgba[p.y*image.get_width()+p.x]=0xff000000u|c.x|(c.y<<8)|(c.z<<16);
}
)
