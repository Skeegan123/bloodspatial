// Perspective changes the distance to a Gaussian along each pixel ray.
// The two rows x,y are the scaled image derivatives and z is the
// fractional depth derivative, in principal-axis coordinates. Expand
// the regularized Gram solve so nearly parallel rows retain the filter.
#define BST_SUPPORT(V,W) \
W raySupport(V x,V y,V z,V normal,float det) { \
    float sigma=length(z); \
    if (sigma<=0.02f) return W(0.0f); \
    V xz=cross(x,z),zy=cross(z,y); \
    float px=(dot(zy,normal)+0.3f*dot(z,x))/det; \
    float py=(dot(xz,normal)+0.3f*dot(z,y))/det; \
    float volume=dot(normal,z); \
    float h=(volume*volume+0.3f*(dot(xz,xz)+dot(zy,zy))+0.09f*dot(z,z))/det; \
    return W(px,py,h,smoothstep(0.02f,0.12f,sigma)); \
} \
float rayDistance(float q,float dx,float dy,W support) { \
    if (support.w==0.0f) return q; \
    float s=max(0.0f,1.0f-(support.x*dx+support.y*dy)); \
    float denominator=clamp(s*s+support.z*q,1e-10f,1.0f); \
    return q+support.w*(q/denominator-q); \
}
