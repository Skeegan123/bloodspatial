// Every Gaussian has an independent Adam clock. The last two unused
// scale lanes store 1-beta^t and advance only when a pixel contributed.
BSPLAT_SHADER(
struct Moments { float4 m[4], v[4]; };
kernel void optimize(device Gaussian *model [[buffer(0)]], device const Ellipse *ellipses [[buffer(1)]],
                     device const Jacobian *jacobians [[buffer(16)]],
                     device float *coefficients [[buffer(17)]], device float2 *history [[buffer(18)]],
                     device const uint2 *refs [[buffer(4)]],
                     device const Gradient *gradient [[buffer(5)]], device Moments *moments [[buffer(6)]],
                     device const float2 *partial [[buffer(12)]], device float4 *evidence [[buffer(13)]],
                     device const float4 *patches [[buffer(14)]],
                     device Stats &stats [[buffer(9)]], constant Shape &s [[buffer(11)]],
                     uint2 pos [[thread_position_in_grid]], uint2 groups [[threadgroups_per_grid]], uint lane [[thread_index_in_simdgroup]]) {
    uint id=pos.x+pos.y*groups.x*128u;
    if (simd_any(atomic_load_explicit(&stats.error,memory_order_relaxed)!=0)) return;
    Ellipse q={};
    if (id<s.n && ellipses[id].box.z) q=ellipses[id];
    float3 a=0, b=0, color=0;
    float residual=0, peak=0;
    uint n=(uint(q.box.z)-q.box.x)*(uint(q.box.w)-q.box.y);
    if (n && n<=16) {
        for (uint i=q.first;i<q.first+n;i++) {
            uint index=refs[i].x;
            if (!index) continue;
            if (s.collect) {
                residual+=partial[index-1].x;
                peak=max(peak,partial[index-1].y);
            }
            Gradient d=gradient[index-1];
            a+=float3(d.xyA);
            b+=float3(d.bcOpacity);
            color+=float3(d.color);
        }
    }
    // Large footprints use the whole group for indirect reads. Add only
    // nonempty contributions in row-major order on the original lane.
    // A reduction tree would change the Adam trajectory.
    bool wide=n>16;
    for (;;) {
        uint chosen=simd_min(wide ? lane : ~0u);
        if (chosen==~0u) break;
        wide=wide && lane!=chosen;
        uint start=simd_broadcast(q.first,ushort(chosen)), count=simd_broadcast(n,ushort(chosen));
        for (uint i=0;i<count;i+=32) {
            uint index=i+lane<count ? refs[start+i+lane].x : 0;
            Gradient g={};
            float2 m=0;
            if (index) {
                g=gradient[index-1];
                if (s.collect) m=partial[index-1];
            }
            for (;;) {
                uint src=simd_min(index ? lane : ~0u);
                if (src==~0u) break;
                if (lane==src) index=0;
                float3 x=simd_broadcast(float3(g.xyA),ushort(src));
                float3 y=simd_broadcast(float3(g.bcOpacity),ushort(src));
                float3 z=simd_broadcast(float3(g.color),ushort(src));
                float2 score=simd_broadcast(m,ushort(src));
                if (lane==chosen) {
                    a+=x; b+=y; color+=z;
                    if (s.collect) {
                        residual+=score.x;
                        peak=max(peak,score.y);
                    }
                }
            }
        }
    }
    if (!n) return;
    if (s.collect) {
        float4 prev=evidence[id];
        // Score residual per tile. A single near-camera outlier cannot
        // dominate the next round solely by covering the whole image.
        // Inverse covariance determinant <= 1 means the product of
        // filtered standard deviations is at least one square pixel.
        float det=q.centerAB.z<0 ? -q.centerAB.z*q.colorC.w :
                  q.centerAB.z*q.colorC.w-q.centerAB.w*q.centerAB.w;
        bool resolved=(s.iteration || n<=128) && det<=1.0f;
        float score=0, hits=prev.z;
        if (BSPLAT_SURFACE && s.geometry && residual<0) {
            // Even a wide or unresolved footprint can violate clearance.
            // Exact fractions count up to 500 negative observations.
            // They can never supply a whole resolved hit toward a split.
            score=-sqrt(-residual/float(n));
            if (score < -0.005f && hits-floor(hits)<500.0f/512.0f) hits+=1.0f/512.0f;
        } else if (resolved) {
            score=sqrt(residual/float(n));
            if (peak>0.0001f) hits+=1.0f;
        }
        evidence[id]=float4(prev.x+score,max(prev.y,peak),hits,prev.w+1.0f);
    }
    if (all(a==0) && all(b==0) && all(color==0)) return;
    Gaussian g=model[id];
    float3 u=float3(jacobians[id].du), v=float3(jacobians[id].dv);
    float3x3 basis=axes(g);
    float3 scale, turn=0;
    for (uint i=0;i<3;i++) {
        float3 axis=basis[i];
        float x=dot(axis,u), y=dot(axis,v);
        float3 force=u*(2*a.z*x+b.x*y)+v*(b.x*x+2*b.y*y);
        scale[i]=dot(force,axis);
        turn+=cross(axis,force);
    }
    float3 center=u*a.x+v*a.y;
    if (BSPLAT_DEGREE && s.bands) {
        color=select(color,float3(0),q.colorC.xyz<0.0f);
        float3 ray=g.centerLogit.xyz-float3(s.lens[0],s.lens[1],s.lens[2]);
        float r=length(ray);
        float3 d=ray/r, force=0;
        float4 values[15];
        basisSH(d,values);
        uint offset=id*(channels+BSPLAT_DEGREE);
        for (uint l=1;l<=s.bands;l++) {
            uint k=offset+channels+l-1;
            float2 clock=float2(0.9f,0.999f)*history[k]+float2(0.1f,0.001f);
            history[k]=clock;
            for (uint c=0;c<3;c++) {
                for (uint j=l*l-1;j<l*(l+2);j++) {
                    uint term=c*terms+j, slot=id*channels+term;
                    float value=coefficients[slot];
                    force+=values[j].yzw*(color[c]*value);
                    float grad=color[c]*values[j].x;
                    float2 m=float2(0.9f,0.999f)*history[offset+term]+float2(0.1f*grad,0.001f*grad*grad);
                    float delta=(s.rate/clock.x)*m.x/(sqrt(m.y/clock.y)+1e-8f);
                    if (!isfinite(delta) || !isfinite(m.y)) {
                        atomic_fetch_or_explicit(&stats.error,16u,memory_order_relaxed);
                        return;
                    }
                    coefficients[slot]=clamp(value-(s.iteration ? 0.0005f : 0.003f)*delta,-2.0f,2.0f);
                    history[offset+term]=m;
                }
            }
        }
        center+=(force-d*dot(d,force))/r;
    }
    float radius=0, energy=0;
    if (s.iteration) {
        // axes() includes the radii. Use unit columns for the change
        // of basis in spatial.splat.condition.
        float3 width=exp(g.scaleBase.xyz);
        radius=max(width.x,max(width.y,width.z));
        float angle=radius/max(radius,sqrt(q.depth));
        energy=angle*angle*dot(center,center)/3.0f;
        float3 r=width/radius;
        for (uint j=0;j<3;j++) basis[j]/=width[j];
        center=basis*((center*basis)*(0.1f+0.9f*r));
        float total=dot(r,r), peakRatio=1.0f/total;
        if (peakRatio>0.75f) {
            float3 excess=select(-r*r/max(total-1.0f,1e-6f),float3(1),width==radius);
            scale+=0.014f*smoothstep(0.75f,0.94f,peakRatio)*excess;
        }
        b.z+=s.pressure*(q.opacity>0.5f ? 0.25f : q.opacity*(1-q.opacity));
        float3 edge=g.color.xyz-0.5f;
        color+=0.055f*edge*smoothstep(float3(0.30f),float3(0.52f),abs(edge));
    }
    float4 grad[4]={float4(center,b.z),float4(scale,0),float4(turn,0),float4(color,0)};
    Moments state=moments[id];
    float b1=0.9f*state.m[1].w+0.1f, b2=0.999f*state.v[1].w+0.001f;
    float4 step[4];
    for (uint i=0;i<4;i++) {
        state.m[i]=0.9f*state.m[i]+0.1f*grad[i];
        float4 square=0.001f*grad[i]*grad[i];
        if (s.iteration && i==0) square.xyz=float3(0.001f*energy);
        state.v[i]=0.999f*state.v[i]+square;
        step[i]=(s.rate/b1)*state.m[i]/(sqrt(state.v[i]/b2)+1e-8f);
        if (!all(isfinite(step[i])) || !all(isfinite(state.v[i]))) {
            atomic_fetch_or_explicit(&stats.error,16u,memory_order_relaxed);
            return;
        }
    }
    state.m[1].w=b1;
    state.v[1].w=b2;
    moments[id]=state;
    float base=g.scaleBase.w;
    uint seed=s.geometry ? uint(g.color.w<0.0 ? 16777216-int(g.color.w) : int(g.color.w)) : 0u;
    bool planar=s.geometry && patches[2*seed+1].w>0;
    float distance=s.iteration ? s.movement*radius*(planar ? 0.3f : 1.0f) : (planar ? 0.012f : 0.04f)*exp(base);
    g.centerLogit.xyz-=distance*step[0].xyz;
    g.centerLogit.w=clamp(g.centerLogit.w-s.opacityRate*step[0].w,-7.0f,4.0f);
    g.scaleBase.xyz=clamp(g.scaleBase.xyz-s.widthRate*step[1].xyz,base-2,base+(s.iteration ? 1.35f : 1.5f));
    float3 d=-0.5f*s.turnRate*step[2].xyz;
    if (planar) {
        float4 a=patches[2*seed], qn=patches[2*seed+1];
        float3 n=qn.xyz, offset=g.centerLogit.xyz-a.xyz;
        float h=dot(offset,n);
        float3 side=offset-h*n;
        float limit=a.w*3.5f;
        g.centerLogit.xyz=a.xyz+side*(limit/max(limit,length(side)))+n*clamp(h,-qn.w,qn.w);
        g.scaleBase.z=min(g.scaleBase.z,base+log(0.5f));
        d=n*dot(n,d);
    } else if (s.iteration) {
        float3 v=g.scaleBase.xyz;
        g.scaleBase.xyz=max(v,float3(max(v.x,max(v.y,v.z))-log(6.0f)));
    }
    if (s.limitStretch) {
        float3 v=g.scaleBase.xyz;
        float middle=max(min(v.x,v.y),min(max(v.x,v.y),v.z));
        g.scaleBase.xyz=min(v,float3(middle+1.3862943611198906f));
    }
    g.spin=normalize(float4(g.spin.xyz+d*g.spin.w+cross(d,g.spin.xyz),g.spin.w-dot(d,g.spin.xyz)));
    g.color.xyz=clamp(g.color.xyz-s.colorRate*step[3].xyz,0.0f,1.0f);
    model[id]=g;
    uint changed=simd_sum(1u);
    if (!simd_prefix_exclusive_sum(1u))
        atomic_fetch_add_explicit(&stats.changed,changed,memory_order_relaxed);
}
)
