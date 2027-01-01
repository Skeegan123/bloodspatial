// A SIMD group owns one 8x8 tile. Two pixels per lane share each ellipse.
// A second traversal differentiates the entire composited suffix. Early
// termination is collective, so every lane participates in the reductions.
BSPLAT_SHADER(
inline float4 sample_target(device const uint *data, uint i, constant Shape &s) {
    if (!s.bits) return as_type<float4>(uint4(data[4*i],data[4*i+1],data[4*i+2],data[4*i+3]));
    uint base=2*(i/32), bit=1u<<(i%32), valid=data[base+1];
    if (!(valid&bit)) return 0;
    uint offset=(data[base]+popcount(valid&(bit-1)))*3*s.bits;
    uint at=2*((s.w*s.h+31)/32)+offset/32;
    ulong block=(ulong(data[at]) | (ulong(data[at+1])<<32))>>(offset%32);
    uint mask=(1u<<s.bits)-1;
    uint3 rgb=uint3(uint(block),uint(block>>s.bits),uint(block>>(2*s.bits)))&mask;
    if (s.denominator&0x80000000u) {
        uint3 code=rgb+(s.denominator&0x7fffffffu);
        return float4(as_type<float3>(uint3(data[code.x],data[code.y],data[code.z])),1);
    }
    return float4(float3(rgb)/float(s.denominator),1);
}

// Match filter_target on the original, exposure-corrected lens samples.
inline float4 training_target(device const uint *data, uint x, uint y, constant Shape &s) {
    uint i=y*s.w+x;
    float4 center=sample_target(data,i,s);
    if (s.filterStrength==0 || center.w==0 || x==0 || y==0 || x+1>=s.w || y+1>=s.h) return center;
    float4 l=sample_target(data,i-1,s), r=sample_target(data,i+1,s);
    float4 u=sample_target(data,i-s.w,s), d=sample_target(data,i+s.w,s);
    if (min(min(l.w,r.w),min(u.w,d.w))==0) return center;
    float3 delta=.25f*(l.rgb+r.rgb+u.rgb+d.rgb)-center.rgb;
    float3 contrast=max(abs(l.rgb-r.rgb),abs(u.rgb-d.rgb));
    float edge=max(contrast.x,max(contrast.y,contrast.z));
    float peak=max(abs(delta.x),max(abs(delta.y),abs(delta.z)));
    float weight=(1.f-smoothstep(.03f,.105f,edge))*(1.f-smoothstep(.021f,.057f,peak));
    return float4(center.rgb+delta*weight*.65f*s.filterStrength,center.w);
}

struct Samples {
    float3 result[2], error[2];
    float4 truth[2];
    float energy[2], measured[2], cost[2];
    float mass[2], inverseDepth[2];
    float consistency;
};

// One SIMD group covers a complete structural window. Use only
// valid samples, including at partial border tiles and mask boundaries.
inline float structure(thread Samples &p, uint iteration, float localColor, bool filtered) {
    float a=p.truth[0].w, b=p.truth[1].w;
    float n=simd_sum(a+b);
    if (n<8) return 0.0f;
    float3 u=simd_sum(a*p.result[0]+b*p.result[1])/n;
    float3 v=simd_sum(a*p.truth[0].xyz+b*p.truth[1].xyz)/n;
    float3 x0=a*(p.result[0]-u), x1=b*(p.result[1]-u);
    float3 y0=a*(p.truth[0].xyz-v), y1=b*(p.truth[1].xyz-v);
    if (localColor>0 && iteration>500) {
        const float3 Y=float3(.2126f,.7152f,.0722f);
        float follow=localColor*.85f*smoothstep(500.f,1800.f,float(iteration));
        float3 bias=(u+.08f)*clamp(dot(u-v,Y)/(.08f+dot(u,Y)),-.35f,.35f);
        for (int i=0;i<2;i++) {
            float amount=follow*p.truth[i].w*smoothstep(.70f,.95f,p.mass[i]);
            float3 r=p.result[i]-p.truth[i].xyz-amount*bias;
            p.energy[i]=min(dot(r,r),.27f);
            p.error[i]=r*rsqrt(r*r+.0016f);
        }
        float variance=simd_sum(dot(y0,y0)+dot(y1,y1))/(3.f*n);
        float smoothness=1.f-smoothstep(.000225f,.003025f,variance);
        float limit=filtered ? 4.f : 1.f;
        p.consistency=localColor*.75f*smoothstep(500.f,2300.f,float(iteration))*mix(.18f,limit,smoothness);
    }
    float3 m=u*u+v*v+0.0001f;
    float3 d=simd_sum(x0*x0+x1*x1+y0*y0+y1*y1)/n+0.0009f;
    float3 l=(2*u*v+0.0001f)/m;
    float3 s=(2*simd_sum(x0*y0+x1*y1)/n+0.0009f)/d;
    float3 mean=(l*u-v)*s/m;
    float weight=iteration ? 0.29f : 0.2f;
    p.error[0]+=weight*(a*mean+l*(s*x0-y0)/d);
    p.error[1]+=weight*(b*mean+l*(s*x1-y1)/d);
    if (iteration<=1100) return 0.0f;
    float r=dot(u-v,u-v)/(3.0f*.09f*.09f);
    float phase=smoothstep(1100.0f,2200.0f,float(iteration));
    return .98f*phase*(1.0f-1.0f/(1.0f+r*r));
}

// One SIMD group owns the tile. Discard pairs crossing the mask or image edge.
inline void registration(thread const Samples &p, uint lane, device float *out) {
    const float3 Y=float3(.2126f,.7152f,.0722f);
    float a=p.truth[0].w,b=p.truth[1].w;
    float3 residual=a*(p.result[0]-p.truth[0].xyz)+b*(p.result[1]-p.truth[1].xyz);
    float bias=.63f*simd_sum(dot(residual,Y))/max(1.0f,simd_sum(a+b));
    float3 m=0;
    float2 rhs=0;
    for (int i=0;i<2;i++) {
        float r=dot(p.result[i],Y), t=dot(p.truth[i].xyz,Y);
        float mid=mix(r,t,.48f), valid=p.truth[i].w;
        float2 x=simd_shuffle_xor(float2(mid,valid),1);
        float2 y=simd_shuffle_xor(float2(mid,valid),8);
        float u=(x.x-mid)*((lane&1)==0 ? 1.0f : -1.0f)*valid*x.y;
        float v=(y.x-mid)*((lane&8)==0 ? 1.0f : -1.0f)*valid*y.y;
        float d=r-t-bias, w=rsqrt(1.0f+125.0f*d*d);
        m+=w*float3(u*u,u*v,v*v);
        rhs+=w*d*float2(u,v);
    }
    m=simd_sum(m);
    rhs=simd_sum(rhs);
    if (!lane) {
        out[0]=m.x; out[1]=m.y; out[2]=m.z;
        out[3]=rhs.x; out[4]=rhs.y;
    }
}

inline float uncoveredCost(bool measured) {
    float empty=BSPLAT_SURFACE ? (measured ? 0.36f : 0.24f) : 0.12f;
    return BSPLAT_SURFACE==2 ? empty+0.12f : empty;
}

// Specialize the color and derivative traversals of the same layer
// equation. The forward loop never needs a gradient or a scatter slot.
template<bool differentiate, bool haveRanges, bool collect>
inline uint composite(device const Ellipse *ellipses, device uint *refs, device Gradient *gradient,
                      device float2 *partial, constant Shape &s, uint2 coord, uint lane,
                      uint first, uint last, uint base, thread Samples &p) {
    uint x=8*coord.x+lane%8, y=8*coord.y+lane/8;
    float penalty[2]={0,0};
    bool separate=(BSPLAT_SURFACE==2 || (s.iteration && !s.geometry)) && s.rate>0 && s.rate<1;
    float strength=separate ? 0.40f*smoothstep(0.0f,0.6f,1.0f-s.rate) : 0.0f;
    float depthPrefix[2]={0,0}, inversePrefix[2]={0,0}, spread[2]={0,0};
    float3 prefix[2]={float3(0),float3(0)};
    float trans[2]={p.truth[0].w,p.truth[1].w};
    // Each lane fetches one sorted ellipse. Broadcast in depth order
    // so long lists avoid two dependent device reads per iteration.
    for (uint j0=first;j0<last;j0+=32) {
        uint j1=min(j0+32,last);
        Ellipse own=ellipses[refs[2*min(j0+lane,j1-1)+1]];
        uint dest=slot(own,coord);
        // The sort key stores squared range. Measurements use lens distance.
        float range=haveRanges || separate ? sqrt(own.depth) : 0.0f;
        Gradient reduced={};
        float2 metrics=0;
        for (uint j=j0;j<j1;j++) {
            if (!differentiate && !simd_any(max(trans[0],trans[1])>=0.0001f)) { last=j; break; }
            ushort owner=ushort(j-j0);
            float4 centerAB=simd_broadcast(own.centerAB,owner);
            float4 colorC=simd_broadcast(own.colorC,owner);
            float opacity=simd_broadcast(own.opacity,owner);
            float depth=haveRanges || separate ? simd_broadcast(range,owner) : 0.0f;
            float3 color=BSPLAT_DEGREE ? max(colorC.xyz,0.0f) : colorC.xyz;
            float2 centerGrad=0;
            float3 covGrad=0, colorGrad=0;
            float opacityGrad=0, residual=0, peak=0;
            for (uint i=0;i<2;i++) {
                if (trans[i]<0.0001f) continue;
                float2 d=float2(x,y+4*i)+0.5f-centerAB.xy;
                float2 q=float2(dot(centerAB.zw,d),centerAB.w*d.x+colorC.w*d.y);
                float r=dot(d,q);
                if (centerAB.z<0) {
                    float residual=d.y-centerAB.w*d.x;
                    q.y=colorC.w*residual;
                    q.x=-centerAB.z*d.x-centerAB.w*q.y;
                    r=-centerAB.z*d.x*d.x+q.y*residual;
                }
                if (r>9.0f) continue;
                float a=opacity*exp(-0.5f*r);
                if (a<s.filterStrength/255.f) continue;
                float weight=trans[i]*a;
                prefix[i]+=weight*color;
                float price=0;
                if (haveRanges && p.measured[i]>0) {
                    if (BSPLAT_SURFACE) {
                        float ratio=depth/p.measured[i];
                        price=2.0f*clamp((0.95f-ratio)/0.15f,0.0f,1.0f)
                            +0.12f*clamp((ratio-1.10f)/0.20f,0.0f,1.0f);
                    } else {
                        price=2.0f*clamp((0.95f-depth/p.measured[i])/0.15f,0.0f,1.0f);
                    }
                }
                float violation=max(0.0f,price-0.6f);
                if (separate) {
                    if (!differentiate) spread[i]+=weight*max(0.0f,1.0f-trans[i]-depthPrefix[i]/depth);
                    depthPrefix[i]+=weight*depth;
                    inversePrefix[i]+=weight/depth;
                    if (differentiate)
                        price+=strength*clamp(p.mass[i]-depthPrefix[i]/depth-depth*(p.inverseDepth[i]-inversePrefix[i]),0.0f,1.0f);
                }
                penalty[i]+=weight*price;
                if (differentiate) {
                    if (collect) {
                        // Only a visible two-sigma core in measured free
                        // space can reverse a split vote. Exclude spread.
                        float vote=p.energy[i];
                        if (BSPLAT_SURFACE && haveRanges && violation>0 && r<=4.0f && weight>=0.005f)
                            vote-=0.5f*violation;
                        residual+=weight*vote;
                        peak=max(peak,weight);
                    }
                    // A fully opaque sample leaves only the uncovered-ray cost.
                    float3 suffix=a==1.0f ? float3(0) : (p.result[i]-prefix[i])/(1.0f-a);
                    float v=a*dot(p.error[i],trans[i]*color-suffix);
                    if (s.geometry || s.iteration) {
                        float cost=a==1.0f ? trans[i]*uncoveredCost(haveRanges && p.measured[i]>0)
                                           : (p.cost[i]-penalty[i])/(1.0f-a);
                        v+=a*(trans[i]*price-cost);
                    }
                    if (BSPLAT_SURFACE==2) v+=a*0.35f*violation;
                    centerGrad+=v*q;
                    covGrad+=v*float3(0.5f*q.x*q.x,q.x*q.y,0.5f*q.y*q.y);
                    opacityGrad+=v*(1.0f-opacity);
                    colorGrad+=weight*p.error[i];
                    if (s.localColor>0)
                        colorGrad+=weight*p.consistency*(p.mass[i]*color-p.result[i]);
                }
                trans[i]*=1.0f-a;
            }
            if (differentiate) {
                float3 a=simd_sum(float3(centerGrad,covGrad.x));
                float3 b=simd_sum(float3(covGrad.yz,opacityGrad));
                float3 c=simd_sum(colorGrad);
                float2 score=0;
                if (collect) score=float2(simd_sum(residual),simd_max(peak));
                if (lane==owner) {
                    reduced=Gradient{a,b,c};
                    metrics=score;
                }
            }
        }
        // Odd words are sorted IDs throughout rendering. Even words
        // map each Gaussian's row-major slot to a one-based gradient.
        if (differentiate && j0+lane<j1) {
            uint at=base+(j0-first)+lane;
            refs[2*dest]=at+1;
            gradient[at]=reduced;
            if (collect) partial[at]=metrics;
        }
    }
    if (!differentiate) for (uint i=0;i<2;i++) {
        float terminal=uncoveredCost(haveRanges && p.measured[i]>0);
        p.mass[i]=1.0f-trans[i];
        p.inverseDepth[i]=inversePrefix[i];
        p.cost[i]=penalty[i]+terminal*trans[i]+2.0f*strength*spread[i];
        p.result[i]=prefix[i];
    }
    return last;
}

kernel void tiles(device const Ellipse *ellipses [[buffer(1)]], device const uint *ends [[buffer(2)]],
                  device const uint *offsets [[buffer(3)]],
                  device uint *refs [[buffer(4)]], device Gradient *gradient [[buffer(5)]],
                  device float2 *partial [[buffer(12)]],
                  device const float *ranges [[buffer(15)]],
                  device const uint *target [[buffer(7)]], device float *rgb [[buffer(8)]],
                  device Stats &stats [[buffer(9)]], constant Shape &s [[buffer(11)]],
                  uint2 coord [[threadgroup_position_in_grid]], uint lane [[thread_index_in_simdgroup]]) {
    // A gradient overflow in another tile still needs this tile's count.
    uint status=atomic_load_explicit(&stats.error,memory_order_relaxed);
    if (status && status!=4) return;
    uint w=s.w, h=s.h, nx=(w+7)/8;
    uint tile=coord.y*nx+coord.x;
    uint x=8*coord.x+lane%8, y=8*coord.y+lane/8;
    Samples p={};
    bool geometry=s.geometry && s.rate>0;
    for (uint i=0;i<2;i++) {
        uint row=y+4*i;
        p.truth[i]=(x<w && row<h) ? training_target(target,x,row,s) : float4(0);
        if (geometry && p.truth[i].w) p.measured[i]=ranges[row*w+x];
    }
    bool haveRanges=geometry && simd_any(p.measured[0]>0 || p.measured[1]>0);
    uint first=offsets[tile];
    uint last=haveRanges ? composite<false,true,false>(ellipses,refs,gradient,partial,s,coord,lane,first,ends[tile],0,p)
                         : composite<false,false,false>(ellipses,refs,gradient,partial,s,coord,lane,first,ends[tile],0,p);
    for (uint i=0;i<2;i++) {
        uint row=y+4*i;
        if (x<w && row<h) {
            uint pos=row*w+x;
            p.error[i]=p.result[i]-p.truth[i].xyz;
            if (s.collect) p.energy[i]=min(dot(p.error[i],p.error[i]),0.27f);
            if (s.robust) p.error[i]/=sqrt(p.error[i]*p.error[i]+0.0016f);
            if (s.rate==0) for (uint c=0;c<3;c++) rgb[3*pos+c]=p.result[i][c];
        }
    }
    if (s.rate==0) return;
    if (s.registration) registration(p,lane,rgb+nx*((h+7)/8)+5*tile);
    if (s.robust==2) {
        float score=structure(p,s.iteration,s.localColor,s.filterStrength>0);
        if (s.iteration>1100) for (uint i=0;i<2;i++) {
            float trust=1.0f-score*smoothstep(.58f,.91f,p.mass[i]);
            p.error[i]*=trust;
            if (s.collect) p.energy[i]*=trust;
        }
    }
    float3 e0=p.result[0]-p.truth[0].xyz, e1=p.result[1]-p.truth[1].xyz;
    float loss=simd_sum(dot(e0,e0)+dot(e1,e1));
    if (!lane) rgb[tile]=loss;
    uint n=last-first, base=0;
    if (!n) return;
    if (!lane) base=atomic_fetch_add_explicit(&stats.rendered,n,memory_order_relaxed);
    base=simd_broadcast(base,0);
    if (base+n>s.slots) {
        if (!lane) atomic_fetch_or_explicit(&stats.error,4u,memory_order_relaxed);
        return;
    }
    if (s.collect) {
        if (haveRanges) composite<true,true,true>(ellipses,refs,gradient,partial,s,coord,lane,first,last,base,p);
        else composite<true,false,true>(ellipses,refs,gradient,partial,s,coord,lane,first,last,base,p);
    } else {
        if (haveRanges) composite<true,true,false>(ellipses,refs,gradient,partial,s,coord,lane,first,last,base,p);
        else composite<true,false,false>(ellipses,refs,gradient,partial,s,coord,lane,first,last,base,p);
    }
}
)
