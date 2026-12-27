// Real SH in 3DGS order, omitting the constant color. Each row is
// (basis, dx, dy, dz). Differentiate on R^3 first and project the
// resulting force into the sightline tangent plane exactly once.
#define BSPLAT_SH_BASIS(V) \
    const float a=0.4886025119029199f, b=1.0925484305920792f, c=0.31539156525252005f; \
    const float e=-0.5900435899266435f, f=2.890611442640554f, g=-0.4570457994644658f, h=0.3731763325901154f; \
    float x=d.x,y=d.y,z=d.z,xx=x*x,yy=y*y,zz=z*z; \
    p[0]=V(-a*y,0,-a,0); \
    p[1]=V(a*z,0,0,a); \
    p[2]=V(-a*x,-a,0,0); \
    p[3]=V(b*x*y,b*y,b*x,0); \
    p[4]=V(-b*y*z,0,-b*z,-b*y); \
    p[5]=V(c*(3*zz-1),0,0,6*c*z); \
    p[6]=V(-b*x*z,-b*z,0,-b*x); \
    p[7]=V(0.5f*b*(xx-yy),b*x,-b*y,0); \
    p[8]=V(e*y*(3*xx-yy),6*e*x*y,3*e*(xx-yy),0); \
    p[9]=V(f*x*y*z,f*y*z,f*x*z,f*x*y); \
    p[10]=V(g*y*(5*zz-1),0,g*(5*zz-1),10*g*y*z); \
    p[11]=V(h*z*(5*zz-3),0,0,h*(15*zz-3)); \
    p[12]=V(g*x*(5*zz-1),g*(5*zz-1),0,10*g*x*z); \
    p[13]=V(0.5f*f*z*(xx-yy),f*x*z,-f*y*z,0.5f*f*(xx-yy)); \
    p[14]=V(e*x*(xx-3*yy),3*e*(xx-yy),-6*e*x*y,0);
