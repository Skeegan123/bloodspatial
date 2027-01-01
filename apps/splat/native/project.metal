// One model stays resident from the first scored view through training.
// Its quaternion is xyzw here. The PLY and Blood model use wxyz.
BSPLAT_SHADER(
using namespace metal;
struct Gaussian { float4 centerLogit, scaleBase, spin, color; };
// 64-byte stride. An exclusive tile bound can reach 8192.
struct Ellipse {
    float4 centerAB, colorC;
    float opacity, depth;
    uint first;
    uint4 box;
};
struct Jacobian { packed_float3 du, dv; };
struct Shape {
    uint w,h,n,capacity;
    float rate;
    uint bits,denominator,robust,collect,geometry,slots,limit,limitStretch,bands;
    float lens[3];
    uint iteration, skip;
    float movement, pressure, variance, colorRate, opacityRate, widthRate, turnRate;
    packed_float2 offsets[81];
    uint registration;
    float localColor, filterStrength;
};
struct Stats { atomic_uint refs, changed, error, rendered; };
struct Gradient { packed_float3 xyA, bcOpacity, color; };

)
BSPLAT_EXPAND(
inline void basisSH(float3 d,thread float4 *p) { BSPLAT_SH_BASIS(float4) }
)
BSPLAT_SHADER(
constant uint terms=BSPLAT_DEGREE*(BSPLAT_DEGREE+2);
constant uint channels=3*terms;

inline float3x3 axes(Gaussian g) {
    float3 v=g.spin.xyz, s=exp(g.scaleBase.xyz);
    float a=2*g.spin.w*g.spin.w-1;
    float3x3 m;
    for (uint i=0;i<3;i++) {
        float3 e=0;
        e[i]=1;
        m[i]=s[i]*(a*e+2*v[i]*v+2*g.spin.w*cross(v,e));
    }
    return m;
}

// Same two native lens differentials as spatial.camera. Pose rows are
// sensor-from-world. fx, fy and the principal point are output-scaled.
inline bool differential(constant float *c, float3 p, thread float2 &uv,
                         thread float3 &du, thread float3 &dv) {
    float len=length(p);
    if (!(len>1e-12f && p.z>=len*c[17])) return false;
    float2 focal=float2(c[12],c[13]);
    float2 center=float2(c[14],c[15]);
    float3 ex=float3(1,0,0), ey=float3(0,1,0);
    if (c[16]<0) {
        float r=length(p.xy);
        bool axis=r<len*1e-8f;
        float k=axis ? 1/len : atan2(r,p.z)/r;
        float q=axis ? 0.0f : (p.z/(len*len)-k)/(r*r);
        float3 b=float3(q*p.xy,-1/(len*len));
        uv=center+focal*k*p.xy;
        du=focal.x*(k*ex+p.x*b);
        dv=focal.y*(k*ey+p.y*b);
        return true;
    }
    constant float *d=c+18;
    float k=1/(p.z+c[16]*len);
    float x=p.x*k, y=p.y*k, s=x*x+y*y;
    float r=1+s*(d[0]+s*(d[1]+s*(d[2]+s*(d[3]+s*d[4]))));
    float dr=d[0]+s*(2*d[1]+s*(3*d[2]+s*(4*d[3]+s*5*d[4])));
    float px=d[5]+s*d[7], py=d[6]+s*d[8];
    float a=s+2*x*x, b=s+2*y*y, z=2*x*y;
    float dx=2*(x*dr+a*d[7]+z*d[8]+d[9]+2*s*d[11]);
    float dy=2*(y*dr+b*d[8]+z*d[7]+d[10]+2*s*d[12]);
    float off=2*(y*px+x*py);
    float xx=r+6*x*px+2*y*py+x*dx, xy=off+y*dx;
    float yx=off+x*dy, yy=r+6*y*py+2*x*px+y*dy;
    if (!(xx>0 && yy>0 && xx*yy-xy*yx>1e-12f)) return false;
    float3 denominator=float3(0,0,1)+p*(c[16]/len);
    float3 u=(ex-denominator*x)*k, v=(ey-denominator*y)*k;
    du=focal.x*(u*xx+v*xy);
    dv=focal.y*(u*yx+v*yy);
    uv=center+focal*float2(x*r+a*px+z*py+s*(d[9]+s*d[11]),
                           y*r+b*py+z*px+s*(d[10]+s*d[12]));
    return true;
}

kernel void project(device const Gaussian *model [[buffer(0)]], device Ellipse *ellipses [[buffer(1)]],
                    device Jacobian *jacobians [[buffer(16)]],
                    device const float *coefficients [[buffer(17)]],
                    device atomic_uint *counts [[buffer(2)]], device Stats &stats [[buffer(9)]],
                    constant float *c [[buffer(10)]], constant Shape &s [[buffer(11)]],
                    uint2 pos [[thread_position_in_grid]], uint2 groups [[threadgroups_per_grid]]) {
    uint id=pos.x+pos.y*groups.x*128u;
    if (id>=s.n) return;
    ellipses[id].box=uint4(0);
    if (s.skip) {
        uint h=id^((s.iteration+7u)*0x9e3779b9u);
        h=(h^(h>>16))*0x7feb352du;
        h=(h^(h>>15))*0x846ca68bu;
        if (((h^(h>>16))>>8)<s.skip) return;
    }
    Gaussian g=model[id];
    float3x3 rt=float3x3(float3(c[0],c[1],c[2]),float3(c[4],c[5],c[6]),float3(c[8],c[9],c[10]));
    float3 p=g.centerLogit.xyz*rt+float3(c[3],c[7],c[11]);
    float2 uv;
    float3 u,v;
    if (!differential(c,p,uv,u,v) || !all(uv>=0 && uv<float2(s.w,s.h))) return;
    if (s.registration) {
        float2 xy=uv*(8.0f/float2(s.w,s.h));
        uint2 cell=min(uint2(xy),uint2(7));
        float2 f=xy-float2(cell);
        uint i=9*cell.y+cell.x;
        uv+=mix(mix(float2(s.offsets[i]),float2(s.offsets[i+1]),f.x),
                mix(float2(s.offsets[i+9]),float2(s.offsets[i+10]),f.x),f.y);
        if (!all(uv>=0 && uv<float2(s.w,s.h))) return;
    }
    u=rt*u;
    v=rt*v;
    float3x3 basis=axes(g);
    float3 x=u*basis, y=v*basis;
    float blur=s.variance;
    float a=dot(x,x)+blur, b=dot(x,y), d=dot(y,y)+blur;
    // The stabilizer can vanish when two nearly collinear axes have
    // large projections. Evaluate the Gram determinant before rounding.
    float3 normal=cross(x,y);
    // Preserve the original contraction and rounding for checkpoint replay.
    float det=s.iteration ? dot(normal,normal)+blur*(dot(x,x)+dot(y,y))+blur*blur
                          : dot(normal,normal)+0.3f*(dot(x,x)+dot(y,y))+0.09f;
    bool factored=det<0.001f*a*d;
    if (!(det>0 && isfinite(det)) || (factored && a>8.507059173023462e37f)) {
        atomic_fetch_or_explicit(&stats.error,1u,memory_order_relaxed);
        return;
    }
    float2 span=3*sqrt(float2(a,d));
    // Pixel centers lie half a pixel inside the tile. See spatial.splat.tile_span.
    if (s.iteration && !factored) span-=max(0.48f-0.002f*span,0.0f);
    uint2 lo=uint2(max(uv-span,0.0f))/8;
    uint2 hi=uint2(min(uv+span,float2(s.w-1,s.h-1)))/8+1;
    uint n=(hi.x-lo.x)*(hi.y-lo.y);
    // Reserve one contiguous slice per SIMD group. Every active lane has
    // at least one tile, so only its first lane has an empty prefix.
    uint offset=simd_prefix_exclusive_sum(n), count=simd_sum(n), base=0;
    if (!offset) base=atomic_fetch_add_explicit(&stats.refs,count,memory_order_relaxed);
    base=simd_sum(base);
    // Latch a hard overflow before adding the lane offset. Even if the
    // total later wraps, no retry can use the wrapped reference count.
    if (base>s.limit || count>s.limit-base) {
        atomic_fetch_or_explicit(&stats.error,8u,memory_order_relaxed);
        return;
    }
    if (base>s.capacity || count>s.capacity-base) {
        atomic_fetch_or_explicit(&stats.error,2u,memory_order_relaxed);
        return;
    }
    uint first=base+offset;
    Ellipse q;
    // Negative first coefficient encodes a completed square.
    float2 ab=factored ? float2(-1.0f/a,b/a) : float2(d/det,-b/det);
    q.centerAB=float4(uv,ab);
    float3 color=g.color.xyz;
    if (BSPLAT_DEGREE && s.bands) {
        float3 ray=g.centerLogit.xyz-float3(s.lens[0],s.lens[1],s.lens[2]);
        if (!(dot(ray,ray)>0 && isfinite(dot(ray,ray)))) {
            atomic_fetch_or_explicit(&stats.error,1u,memory_order_relaxed);
            return;
        }
        float4 basisValues[15];
        basisSH(normalize(ray),basisValues);
        for (uint channel=0;channel<3;channel++)
            for (uint j=0;j<s.bands*(s.bands+2);j++)
                color[channel]+=basisValues[j].x*coefficients[id*channels+channel*terms+j];
    }
    q.colorC=float4(color,a/det);
    q.opacity=1/(1+exp(-g.centerLogit.w));
    q.depth=dot(p,p);
    q.box=uint4(lo,hi);
    q.first=first;
    ellipses[id]=q;
    if (s.rate>0) jacobians[id]=Jacobian{u,v};
    uint nx=(s.w+7)/8;
    for (uint row=lo.y;row<hi.y;row++) for (uint col=lo.x;col<hi.x;col++)
        atomic_fetch_add_explicit(counts+row*nx+col,1,memory_order_relaxed);
}

// Every bounding-box reference has one index, identified by its Gaussian
// and row-major tile coordinates. Scatter order cannot affect a sum.
inline uint slot(Ellipse q, uint2 tile) {
    return q.first+(tile.y-q.box.y)*(q.box.z-q.box.x)+tile.x-q.box.x;
}

kernel void scan(device uint *counts [[buffer(2)]], device uint *offsets [[buffer(3)]],
                 constant Shape &s [[buffer(11)]], uint lane [[thread_index_in_simdgroup]]) {
    uint n=((s.w+7)/8)*((s.h+7)/8);
    uint sum=0;
    for (uint i=0;i<n;i+=32) {
        uint k=i+lane;
        uint a=k<n ? counts[k] : 0;
        uint pos=sum+simd_prefix_exclusive_sum(a);
        if (k<n) { offsets[k]=pos; counts[k]=pos; }
        sum+=simd_sum(a);
    }
    if (!lane) offsets[n]=sum;
}

// Minimize the positive quadratic on the rectangle of pixel centers.
// If the center is outside, the closest point is on a facing edge.
// Clamp the 1D minimizer on each such edge. Leave a roundoff margin
// for eccentric ellipses and retain all ill-conditioned cases.
inline bool touches(Ellipse g, uint2 tile) {
    float2 lo=float2(tile*8)+0.5f-g.centerAB.xy, hi=lo+7.0f;
    float2 edge=clamp(float2(0),lo,hi);
    float a=g.centerAB.z, b=g.centerAB.w, c=g.colorC.w;
    if (a<0 || b*b>0.999f*a*c) return true;
    float2 other=clamp(-b*edge/float2(c,a),lo.yx,hi.yx);
    float2 e=edge*edge*float2(a,c)+2*b*edge*other+other*other*float2(c,a);
    return !(min(e.x,e.y)>9.01f);
}

kernel void scatter(device const Ellipse *ellipses [[buffer(1)]], device atomic_uint *cursor [[buffer(2)]],
                    device uint2 *refs [[buffer(4)]],
                    device Stats &stats [[buffer(9)]], constant Shape &s [[buffer(11)]],
                    uint2 pos [[thread_position_in_grid]], uint2 groups [[threadgroups_per_grid]], uint lane [[thread_index_in_simdgroup]]) {
    uint id=pos.x+pos.y*groups.x*128u;
    // Keep the entire SIMD group live even in the last padded block.
    if (simd_any(atomic_load_explicit(&stats.error,memory_order_relaxed)!=0)) return;
    uint4 box=id<s.n ? ellipses[id].box : uint4(0);
    uint nx=(s.w+7)/8;
    uint n=(uint(box.z)-box.x)*(uint(box.w)-box.y);
    if (n && n<=16) {
        uint2 key=uint2(as_type<uint>(ellipses[id].depth),id);
        for (uint row=box.y;row<box.w;row++) for (uint col=box.x;col<box.z;col++) {
            uint2 tile=uint2(col,row);
            if (!touches(ellipses[id],tile)) continue;
            uint at=atomic_fetch_add_explicit(cursor+row*nx+col,1,memory_order_relaxed);
            refs[at]=key;
        }
    }
    // A few highly magnified ellipses must visit hundreds of tiles. Process
    // these with a full SIMD group so they do not stall every other lane.
    bool wide=n>16;
    for (;;) {
        uint item=simd_min(wide ? id : ~0u);
        if (item==~0u) break;
        wide=wide && id!=item;
        Ellipse e=ellipses[item];
        uint stride=uint(e.box.z)-e.box.x;
        uint area=stride*(uint(e.box.w)-e.box.y);
        for (uint i=lane;i<area;i+=32) {
            uint2 tile=uint2(e.box.x+i%stride,e.box.y+i/stride);
            if (!touches(e,tile)) continue;
            uint at=atomic_fetch_add_explicit(cursor+tile.y*nx+tile.x,1,memory_order_relaxed);
            refs[at]=uint2(as_type<uint>(e.depth),item);
        }
    }
}
)

// Merge ascending runs by mirroring the first compare. Missing elements
// act as +infinity at the end of a run and never need to be stored.
// Most tiles fit entirely in local memory. Dense tiles continue merging
// in their original slice, without a per-tile capacity or truncation.
BSPLAT_SHADER(
inline bool later(uint2 a,uint2 b) { return a.x>b.x || (a.x==b.x && a.y>b.y); }

// The last five distances of every merge stay inside 32 aligned keys.
// Keep those comparisons in registers. Every shuffle has all lanes
// participating, including sentinels in the final partial block.
inline uint2 merge_lanes(uint2 a,uint lane,uint span) {
    for (uint d=min(16u,span/2);d;d/=2) {
        uint2 b=simd_shuffle_xor(a,ushort(d==span/2 ? span-1 : d));
        if (later(a,b)==((lane&d)==0)) a=b;
    }
    return a;
}

kernel void order(device const uint *ends [[buffer(2)]], device const uint *offsets [[buffer(3)]], device uint2 *refs [[buffer(4)]],
                  device Stats &stats [[buffer(9)]], uint2 coord [[threadgroup_position_in_grid]], uint2 grid [[threadgroups_per_grid]],
                  uint index [[thread_index_in_simdgroup]], uint group [[simdgroup_index_in_threadgroup]],
                  uint2 extent [[threads_per_threadgroup]]) {
    const uint width=extent.x;
    if (atomic_load_explicit(&stats.error,memory_order_relaxed)) return;
    uint tile=coord.y*grid.x+coord.x;
    uint first=offsets[tile], n=ends[tile]-first;
    uint lane=group*32+index;
    device uint2 *list=refs+first;
    // The depth key is dead after sorting. Clear it on the final write
    // and here for every unsorted slot, including culled corners. This
    // leaves a zeroed gradient index beside the sorted Gaussian IDs.
    uint total=offsets[tile+1]-first;
    for (uint j=lane+(n<2 ? 0 : n);j<total;j+=width) list[j].x=0;
    if (n<2) return;
    threadgroup uint2 local[1024];
    for (uint start=0;start<n;start+=1024) {
        uint m=min(1024u,n-start), padded=(m+31)&~31u;
        for (uint j=lane;j<padded;j+=width) {
            uint2 a=j<m ? list[start+j] : uint2(~0u);
            for (uint span=2;span<=32;span*=2) a=merge_lanes(a,index,span);
            local[j]=a;
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        for (uint span=64;span/2<m;span*=2) {
            for (uint d=span/2;d>=32;d/=2) {
                for (uint j=lane;j<(m+d)/2;j+=width) {
                    uint i=j+(j&~(d-1));
                    uint k=i^((d==span/2)?span-1:d);
                    if (k<m) {
                        uint2 a=local[i], b=local[k];
                        if (later(a,b)) { local[i]=b; local[k]=a; }
                    }
                }
                threadgroup_barrier(mem_flags::mem_threadgroup);
            }
            for (uint j=lane;j<padded;j+=width) local[j]=merge_lanes(local[j],index,span);
            threadgroup_barrier(mem_flags::mem_threadgroup);
        }
        for (uint j=lane;j<m;j+=width) list[start+j]=n>1024 ? local[j] : uint2(0,local[j].y);
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    if (n<=1024) return;
    threadgroup_barrier(mem_flags::mem_device);
    for (uint span=2048;span/2<n;span*=2) {
        for (uint d=span/2;d>=32;d/=2) {
            for (uint j=lane;j<(n+d)/2;j+=width) {
                uint i=j+(j&~(d-1));
                uint k=i^((d==span/2)?span-1:d);
                if (k<n) {
                    uint2 a=list[i], b=list[k];
                    if (later(a,b)) { list[i]=b; list[k]=a; }
                }
            }
            threadgroup_barrier(mem_flags::mem_device);
        }
        for (uint j=lane;j<((n+31)&~31u);j+=width) {
            uint2 a=j<n ? list[j] : uint2(~0u);
            a=merge_lanes(a,index,span);
            if (span>=n) a.x=0;
            if (j<n) list[j]=a;
        }
        threadgroup_barrier(mem_flags::mem_device);
    }
}
)
