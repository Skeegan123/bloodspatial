#include "../harmonics.h"

// Specialize on the stored degree. DC sessions use the ordinary kernels
// without a runtime color branch. A stage can enable fewer bands.
layout(constant_id=0) const uint degree=0;
const uint terms=degree*(degree+2);
const uint channels=3*terms;
layout(std430,binding=6) buffer Coefficients { float coefficients[]; };

void basisSH(vec3 d,out vec4 p[15]) { BSPLAT_SH_BASIS(vec4) }

vec3 radiance(uint id,vec3 ray,vec3 rgb) {
    vec4 p[15];
    basisSH(normalize(ray),p);
    uint n=s.bands*(s.bands+2);
    for (uint c=0;c<3;c++)
        for (uint j=0;j<n;j++)
            rgb[c]+=p[j].x*coefficients[channels*id+c*terms+j];
    return rgb;
}

#ifdef UPDATE_MODEL
vec3 updateSH(uint id,vec3 ray,vec3 color) {
    float r=length(ray);
    vec3 d=ray/r, force=vec3(0);
    vec4 p[15];
    basisSH(d,p);
    uint offset=id*(channels+degree);
    for (uint l=1;l<=s.bands;l++) {
        // Exactly one clock per contributing slot and active band.
        uint k=offset+channels+l-1;
        vec2 clock=vec2(0.9,0.999)*history[k]+vec2(0.1,0.001);
        history[k]=clock;
        for (uint c=0;c<3;c++) {
            for (uint j=l*l-1;j<l*(l+2);j++) {
                uint term=c*terms+j;
                uint slot=id*channels+term;
                float value=coefficients[slot];
                force+=p[j].yzw*(color[c]*value);
                float grad=color[c]*p[j].x;
                vec2 m=vec2(0.9,0.999)*history[offset+term]+vec2(0.1*grad,0.001*grad*grad);
                float delta=(s.rate/clock.x)*m.x/(sqrt(m.y/clock.y)+1e-8);
                if (!finite(delta) || !finite(m.y)) { atomicOr(stats.invalidStep,1); return vec3(0); }
                coefficients[slot]=clamp(value-(s.iteration!=0 ? 0.0005 : 0.003)*delta,-2.0,2.0);
                history[offset+term]=m;
            }
        }
    }
    return (force-d*dot(d,force))/r;
}
#endif
