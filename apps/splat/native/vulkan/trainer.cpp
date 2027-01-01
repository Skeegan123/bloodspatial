// Optional Vulkan adapter. The Blood host owns input checks, training order,
// split policy, staged publication and all project I/O.
#include "../device.h"
#include "compute.h"
#include <algorithm>
#include <cmath>
#include <memory>

#ifdef _WIN32
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif

namespace {
using namespace bsplat;
constexpr uint32_t ExposureFlag=0x80000000u;

struct Shape {
    uint32_t w, h, n, capacity;
    float rate;
    uint32_t bits, denominator, robust, collect, geometry, surface, op;
    float camera[31];
    uint32_t count, limitStretch, bands;
    float lens[3];
    BSplatRefinement fit;
};
static_assert(sizeof(Shape)==892 && offsetof(Shape,camera)==48 && offsetof(Shape,limitStretch)==176 && offsetof(Shape,fit)==196);

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

bool finite(const float *p, size_t n) {
    for (size_t i=0;i<n;i++) if (!std::isfinite(p[i])) return false;
    return true;
}

struct Session {
    Compute gpu;
    Shape shape{};
    uint32_t cap{}, limit{}, seeds{}, pixels{}, tiles{}, staged{}, reloaded{}, restored{};
    bool training{}, rangePages{}, refined{};
    uint32_t degree{};
    uint32_t channels() const { return 3*degree*(degree+2); }
    uint32_t moments() const { return 2*(channels()+degree); }
    std::vector<uint32_t> ancestry;

    void reserveReferences(uint32_t count) {
        gpu.reserve(References,8ull*count);
        shape.capacity=count;
    }

    // No gradients are live between training steps. Size both sides of
    // an edit transfer for the actual batch before writing any input.
    void payload(size_t bytes) {
        gpu.ensure(Gradients,bytes);
        gpu.ensure(Transfers,bytes);
    }

    void edit(uint32_t op, size_t n) {
        shape.op=op;
        shape.count=uint32_t(n);
        gpu.begin();
        gpu.update(&shape,sizeof(shape));
        if (op==2) gpu.copy(Transfers,Gradients,4*n);
        if (op==3) gpu.copy(Transfers,Gradients,68*n);
        const auto grid=bsplat_grid(shape.count);
        gpu.dispatch(Edit,grid.x,grid.y);
        if (op!=3) {
            gpu.barrier();
            if (op==1) gpu.copy(Gradients,Transfers,20*n);
            else gpu.copy(Gradients,Transfers,64*n,4*n,4*n);
        }
        gpu.submit();
    }
};

std::unique_ptr<Session> session;

// There is no CPU retry after device work begins. Invalidate the complete
// session on error, including a partially applied optimizer step.
template<class F>
int invoke(F fn) noexcept {
    if (!session) return 0;
    try {
        int status=fn(*session);
        if (status!=1) session.reset();
        return status;
    } catch (const std::exception &e) {
        std::fprintf(stderr,"BloodSplat Vulkan: %s\n",e.what());
        session.reset();
        return 0;
    }
}

int load(uint32_t w, uint32_t h, uint32_t mode, uint32_t refs, uint32_t cap, const float *model, size_t n) {
    return invoke([&](Session &a) {
        auto &s=a.shape;
        auto &gpu=a.gpu;
        require(!s.n && !a.staged && bsplat_valid_dimensions(w,h) && model && n && n%16==0 &&
                cap<=BSPLAT_MAX_SPLATS && n<=16ull*cap && refs && refs<=BSPLAT_MAX_REFERENCES && mode<=3 &&
                cap<=gpu.maxBufferRange()/(mode ? 128u : 64u) && 20ull*w*h+16<=gpu.maxBufferRange() &&
                refs<=gpu.maxBufferRange()/(mode ? 48u : 8u) && finite(model,n),
                "invalid model or training bounds");
        s.w=w;
        s.h=h;
        s.n=a.seeds=uint32_t(n/16);
        s.robust=mode>1 ? mode-1 : 0;
        a.training=mode!=0;
        a.limit=refs;
        a.cap=a.training ? cap : s.n;
        s.collect=a.cap>s.n;
        a.pixels=w*h;
        a.tiles=((w+7)/8)*((h+7)/8);
        gpu.reserve(Model,64ull*a.cap);
        gpu.reserve(Projections,64ull*s.n);
        gpu.reserve(Bins,8*(a.tiles+1));
        // Grow only after a checked overflow, using the ordinary per-step
        // readback. Smaller scenes do not pay for worst-case magnification.
        a.reserveReferences(std::min(a.limit,std::max(65536u,2*s.n)));
        gpu.reserve(History,a.training ? 128ull*a.cap : 128);
        gpu.reserve(Coefficients,a.degree ? 4ull*a.channels()*a.cap : 4);
        gpu.reserve(BandMoments,a.training && a.degree ? 4ull*a.moments()*a.cap : 8);
        gpu.reserve(Transfers,4*n);
        gpu.reserve(Counts,16+3*sizeof(VkDispatchIndirectCommand));
        gpu.reserve(Frame,sizeof(Shape));
        gpu.reserve(Scores,s.collect ? 16*a.cap : 16);
        // Keep valid descriptors even for edits before the first view.
        gpu.reserve(Gradients,48);
        gpu.reserve(Derivatives,32);
        gpu.reserve(Targets,4);
        gpu.reserve(Render,4);
        gpu.reserve(Planes,32);
        gpu.reserve(Bounds,4);
        std::memcpy(gpu.host(),model,4*n);
        // Carry the seed index in the spare color lane in case the
        // host subsequently uploads surface constraints.
        if (a.training) {
            auto *rows=reinterpret_cast<float *>(gpu.host());
            for (uint32_t i=0;i<s.n;i++) rows[16*i+15]=bsplat_seed(i);
        }
        gpu.begin();
        gpu.copy(Transfers,Model,4*n);
        if (s.collect) gpu.clear(Scores);
        if (a.training) gpu.clear(History);
        if (a.training && a.degree) {
            gpu.clear(Coefficients);
            gpu.clear(BandMoments);
        }
        gpu.submit();
        return 1;
    });
}

int surfaces(const float *rows, size_t n) {
    return invoke([&](Session &a) {
        auto &s=a.shape;
        auto &gpu=a.gpu;
        require(a.training && !s.geometry && s.n==a.seeds && rows && n==8*s.n && finite(rows,n),
                "invalid geometry support");
        gpu.reserve(Planes,n*4);
        gpu.ensure(Transfers,4*n);
        a.ancestry.resize(a.cap);
        for (uint32_t i=0;i<s.n;i++) a.ancestry[i]=i;
        std::memcpy(gpu.host(),rows,4*n);
        gpu.begin();
        gpu.copy(Transfers,Planes,4*n);
        gpu.submit();
        s.geometry=1;
        return 1;
    });
}

// Reject malformed sparse offsets *before* allowing the shader to use them
// as indices, including stray mask bits in the last partial 32-pixel word.
bool targetShape(const uint32_t *p, size_t n, uint32_t bits, uint32_t denom, uint32_t pixels) {
    return p && (bits==8 || bits==10 || bits==12 || bits==16) &&
           denom && denom<(1u<<bits) && n<=4*pixels && n>=2*((pixels+31)/32)+1;
}

bool validTarget(const uint32_t *p, size_t n, uint32_t bits, uint32_t pixels) {
    const uint32_t words=(pixels+31)/32;
    uint32_t count=0;
    for (uint32_t i=0;i<words;i++) {
        if (p[2*i]!=count) return false;
        uint32_t mask=p[2*i+1];
        if (i+1==words && pixels%32 && (mask>>(pixels%32))) return false;
        // Portable SWAR population count without an extra ISA requirement.
        mask-=((mask>>1)&0x55555555u);
        mask=(mask&0x33333333u)+((mask>>2)&0x33333333u);
        count+=(((mask+(mask>>4))&0x0f0f0f0fu)*0x01010101u)>>24;
    }
    return n==2*words+(count*3*bits+31)/32+1;
}

// Verify every shader address before staging. Canonical offsets reject
// missing, repeated and truncated pages, including a stale trailing page.
bool validRangePages(const float *ranges, size_t n, uint32_t tiles) {
    if (n<tiles || (n-tiles)%64) return false;
    size_t next=tiles;
    for (uint32_t i=0;i<tiles;i++) {
        uint32_t offset;
        std::memcpy(&offset,ranges+i,sizeof(offset));
        if (!offset) continue;
        if (offset!=next) return false;
        next+=64;
    }
    return next==n;
}

int step(const float *camera, size_t nc, const float *target, size_t nt, const uint32_t *packed, size_t np,
         uint32_t bits, uint32_t denom, float rate, const float *ranges, size_t countRanges,
         float *rgb, size_t nr, uint32_t *stats, size_t ns) {
    return invoke([&](Session &a) {
        auto &s=a.shape;
        auto &gpu=a.gpu;
        require(s.n && bsplat_view(&s.fit,a.refined && rate>0,a.degree,camera,nc) &&
                finite(camera,nc) && rgb && nr==(rate>0 ? a.tiles*(s.fit.registration ? 6 : 1) : 3*a.pixels) &&
                rate>=0 && rate<=1 && (!rate || a.training) && stats && ns==2,"invalid view");
        const bool measured=rate>0 && s.geometry;
        const bool paged=measured && a.rangePages && countRanges<a.pixels;
        if (paged) require(ranges && validRangePages(ranges,countRanges,a.tiles),"invalid measurement pages");
        else require(measured ? (ranges && countRanges==a.pixels) : countRanges==0,"invalid measurement grid");
        // Layout can change on every view. Both nonzero values keep
        // geometry active even if the current view has no accepted rays.
        if (s.geometry) s.geometry=paged ? 2 : 1;
        const bool hasTable=(denom&ExposureFlag)!=0;
        // Bound the allocation here. The mask check can overlap projection.
        require(bits ? targetShape(packed,np,bits,denom&~ExposureFlag,a.pixels)
                     : (!hasTable && target && nt==4*a.pixels),"invalid target");
        if (hasTable) {
            require(target && nt==(1u<<bits) && np+nt<=4*a.pixels &&
                    std::all_of(target,target+nt,[](float x) { return x>=0 && x<=1; }),
                    "invalid exposure table");
        }
        if (a.degree) {
            require(camera[31]>=0 && camera[31]<=a.degree && camera[31]==uint32_t(camera[31]),
                    "invalid SH degree");
            s.bands=uint32_t(camera[31]);
            std::memcpy(s.lens,camera+32,sizeof(s.lens));
        }
        s.bits=bits;
        // The host supplies the original denominator for validation. The
        // shader needs the table offset, including the packed lookahead.
        s.denominator=hasTable ? ExposureFlag | uint32_t(np) : denom;
        std::memcpy(s.camera,camera,sizeof(s.camera));
        const size_t packedBytes=bits ? 4*np : 0;
        const size_t floatBytes=(!bits || hasTable) ? 4*nt : 0;
        const size_t bytes=packedBytes+floatBytes;
        const size_t rangeBytes=4*countRanges, renderBytes=4*nr;
        gpu.ensure(Targets,bytes);
        gpu.ensure(Bounds,rangeBytes);
        const bool directTarget=gpu.direct(Targets)!=nullptr, directRanges=gpu.direct(Bounds)!=nullptr;
        const size_t rangeOffset=directTarget ? 0 : bytes;
        const size_t staging=std::max(rangeOffset+(directRanges ? 0 : rangeBytes),16+renderBytes);
        // The readback reuses the upload mapping. Drop full RGB scratch
        // on entry to training, then grow only as larger views arrive.
        gpu.reserve(Render,renderBytes);
        if (rate>0 && s.rate==0) gpu.reserve(Transfers,staging);
        else gpu.ensure(Transfers,staging);
        // A restore or a split can change the active prefix between views.
        gpu.ensure(Projections,64ull*s.n);
        if (rate>0) gpu.ensure(Derivatives,32ull*s.n);
        s.rate=rate;
        s.count=a.limit;
        const auto grid=bsplat_grid(s.n);
        const bool spread=s.surface==2 || (s.fit.iteration && !s.geometry);
        const auto tiles=gpu.prepareTiles(spread && rate>0 && rate<1,s.surface==2,a.degree,
                                          s.fit.localColor>0,s.fit.filterStrength>0);
        for (;;) {
            if (rate>0) gpu.ensure(Gradients,40ull*s.capacity);
            gpu.begin();
            gpu.update(&s,sizeof(s));
            gpu.clear(Counts);
            gpu.clear(Bins);
            gpu.dispatch(Project,grid.x,grid.y);
            gpu.dispatch(Scan,1);
            gpu.dispatch(Scatter,grid.x,grid.y);
            // A flat 2048-square image already needs 65536 tile groups,
            // one more than the portable single-axis dispatch limit.
            gpu.dispatch(Order,(s.w+7)/8,(s.h+7)/8);
            // Nothing above reads the photo or its ranges, or changes the
            // model. Check and stage them while the GPU projects and sorts.
            gpu.flush();
            require(!bits || validTarget(packed,np,bits,a.pixels),"invalid target");
            // Each readback overwrites the previous input staging bytes.
            uint8_t *photo=directTarget ? gpu.direct(Targets) : gpu.host();
            if (packedBytes) std::memcpy(photo,packed,packedBytes);
            if (floatBytes) std::memcpy(photo+packedBytes,target,floatBytes);
            if (rangeBytes) std::memcpy(directRanges ? gpu.direct(Bounds) : gpu.host()+rangeOffset,ranges,rangeBytes);
            if (!directTarget) gpu.copy(Transfers,Targets,bytes);
            if (rangeBytes && !directRanges) gpu.copy(Transfers,Bounds,rangeBytes,rangeOffset);
            gpu.dispatch(tiles,(s.w+7)/8,(s.h+7)/8);
            if (rate>0) {
                // The scan chose the dispatches for this view, even if the
                // camera just changed or the model came from a checkpoint.
                gpu.dispatch(Reduce,0);
                gpu.dispatch(ReducedOptimize,0);
                gpu.dispatch(Optimize,0);
            }
            gpu.barrier();
            gpu.copy(Counts,Transfers,16);
            gpu.copy(Render,Transfers,renderBytes,0,16);
            gpu.submit();
            auto *data=reinterpret_cast<const uint32_t *>(gpu.host());
            if (data[2]&2) return -2;
            // A soft overflow skips every downstream kernel, including Adam.
            // No gradient or density history from this view has been applied.
            if (data[2]==4 && data[0]>s.capacity && data[0]<=a.limit) {
                // Each spare reference costs another 48 bytes in training.
                a.reserveReferences(std::min(a.limit,std::max(data[0]+data[0]/16,s.capacity+s.capacity/8)));
                continue;
            }
            require(!data[2] && !data[3] && data[0]<=s.capacity && data[1]<=s.n,"invalid projection or Adam state");
            std::memcpy(stats,data,8);
            std::memcpy(rgb,gpu.host()+16,renderBytes);
            return 1;
        }
    });
}

int window(float *metrics, size_t nm, float *logits, size_t n, uint32_t last) {
    return invoke([&](Session &a) {
        require(a.training && a.shape.collect && metrics && logits && n==a.shape.n && nm==4*n && last<=1,
                "invalid density window");
        a.payload(20*n);
        a.edit(1,n);
        std::memcpy(metrics,a.gpu.host(),4*nm);
        std::memcpy(logits,a.gpu.host()+4*nm,4*n);
        if (last) {
            // The final replacements reset Adam but no later view needs
            // density evidence. Retain just a valid descriptor.
            a.shape.collect=0;
            a.gpu.reserve(Scores,16);
        }
        return 1;
    });
}

int gather(const uint32_t *ids, size_t n, float *rows, size_t nr) {
    return invoke([&](Session &a) {
        require(a.training && a.cap>a.seeds && ids && rows && n && n<=a.shape.n && nr==16*n,
                "invalid split batch");
        for (size_t i=0;i<n;i++) require(ids[i]<a.shape.n,"invalid split parent");
        a.payload(68*n);
        std::memcpy(a.gpu.host(),ids,4*n);
        a.edit(2,n);
        std::memcpy(rows,a.gpu.host()+4*n,4*nr);
        return 1;
    });
}

int replace(const uint32_t *ids, size_t n, const float *rows, size_t nr, uint32_t active) {
    return invoke([&](Session &a) {
        auto &s=a.shape;
        require(a.training && a.cap>a.seeds && ids && rows && n && n%2==0 && n<=a.cap && nr==16*n &&
                active>=s.n && active<=a.cap && finite(rows,nr),"invalid replacement rows");
        std::vector<uint8_t> used(active);
        uint32_t next=s.n;
        for (size_t i=0;i<n;i++) {
            uint32_t id=ids[i];
            require(id<active && id<=next && !used[id] && (i%2 || id<s.n),"invalid or repeated replacement slot");
            if (id==next) next++;
            used[id]=1;
            if (s.geometry) {
                uint32_t parent=ids[i&~size_t(1)];
                require(rows[16*i+15]==bsplat_seed(a.ancestry[parent]),"lost surface lineage");
                a.ancestry[id]=a.ancestry[parent];
            }
        }
        require(next==active,"incomplete replacement batch");
        a.payload(68*n);
        std::memcpy(a.gpu.host(),ids,4*n);
        std::memcpy(a.gpu.host()+4*n,rows,4*nr);
        a.edit(3,n);
        s.n=active;
        return 1;
    });
}

int finish(uint32_t n) {
    return invoke([&](Session &a) {
        require(a.training && n && n==a.shape.n,"invalid final vertex count");
        // Retire training buffers before staging the complete fitted model.
        a.staged=n;
        a.training=false;
        a.shape.n=0;
        a.shape.geometry=a.shape.collect=0;
        a.gpu.reserve(History,128);
        a.gpu.reserve(Gradients,48);
        a.gpu.reserve(Derivatives,32);
        a.gpu.reserve(Scores,16);
        a.gpu.reserve(Planes,32);
        a.gpu.reserve(Bounds,4);
        if (a.degree) a.gpu.reserve(BandMoments,8);
        // Keep the staged base model intact across both PLY passes.
        a.gpu.ensure(Transfers,64ull*n+4ull*a.channels()*std::min(n,BSPLAT_MODEL_BLOCK));
        a.gpu.begin();
        a.gpu.copy(Model,Transfers,64*n);
        a.gpu.submit();
        return 1;
    });
}

// The host hashes and encodes the final model, then reloads the staged
// PLY. Do not allow evaluation of the unrounded, in-memory training rows.
int modelBlock(uint32_t first, uint32_t upload, float *rows, size_t n) {
    return invoke([&](Session &a) {
        require(rows && n && n%16==0 && upload<=1 && first<a.staged && n<=16*(a.staged-first),
                "invalid model block");
        uint8_t *at=a.gpu.host()+64*first;
        if (!upload) {
            require(!a.reloaded,"model reload already started");
            std::memcpy(rows,at,4*n);
        } else {
            require(first==a.reloaded && finite(rows,n),"invalid model reload");
            std::memcpy(at,rows,4*n);
            a.reloaded+=uint32_t(n/16);
            if (a.reloaded==a.staged) {
                a.gpu.begin();
                a.gpu.copy(Transfers,Model,64*a.staged);
                a.gpu.submit();
                a.shape.n=a.staged;
                a.staged=0;
            }
        }
        return 1;
    });
}
} // namespace

API int bsplat_vk_exposure_table_v1() { return 1; }

API int bsplat_vk_range_pages_v1() {
    if (!session || !session->shape.geometry) return 0;
    session->rangePages=true;
    return 1;
}

// Called only between synchronous steps. Keep the ordinary plugin ABI
// usable without the state extension and only stage the requested block.
API int bsplat_vk_state_v1(uint32_t first, uint32_t active, uint32_t restore, float *rows, size_t n,
                           float *adam, size_t nm, float *votes, size_t nv) {
    return invoke([&](Session &a) {
        auto &s=a.shape;
        auto &gpu=a.gpu;
        require(a.training && rows && adam && (!nv || votes) &&
                bsplat_state_shape(first,active,restore,n,nm,nv,s.n,a.cap,s.collect),
                "invalid training state transfer");
        const size_t m=4*n, v=m+4*nm, bytes=v+4*nv;
        gpu.ensure(Transfers,bytes);
        if (!restore) {
            gpu.begin();
            gpu.copy(Model,Transfers,m,64ull*first);
            gpu.copy(History,Transfers,4*nm,128ull*first,m);
            if (nv) gpu.copy(Scores,Transfers,4*nv,16ull*first,v);
            gpu.submit();
            std::memcpy(rows,gpu.host(),m);
            std::memcpy(adam,gpu.host()+m,4*nm);
            if (nv) std::memcpy(votes,gpu.host()+v,4*nv);
        } else {
            require(first==a.restored && finite(rows,n) && finite(adam,nm) && finite(votes,nv),
                    "invalid restoration sequence or nonfinite state");
            if (s.geometry) {
                for (size_t j=0;j<n/16;j++) {
                    double id=bsplat_seed_id(rows[16*j+15]);
                    require(id>=0 && id<a.seeds && id==uint32_t(id),"lost constraint lineage");
                    a.ancestry[first+j]=uint32_t(id);
                }
            }
            std::memcpy(gpu.host(),rows,m);
            std::memcpy(gpu.host()+m,adam,4*nm);
            if (nv) std::memcpy(gpu.host()+v,votes,4*nv);
            gpu.begin();
            gpu.copy(Transfers,Model,m,0,64ull*first);
            gpu.copy(Transfers,History,4*nm,m,128ull*first);
            if (nv) gpu.copy(Transfers,Scores,4*nv,v,16ull*first);
            gpu.submit();
            a.restored+=uint32_t(n/16);
            if (active==a.restored) {
                s.n=active;
                s.collect=nv!=0;
            }
        }
        return 1;
    });
}

API int bsplat_vk_sh_v1(uint32_t first, uint32_t upload, float *rest, size_t n, float *moments, size_t nm) {
    return invoke([&](Session &a) {
        auto &gpu=a.gpu;
        const uint32_t end=a.staged ? a.staged : (a.training && upload ? a.restored : a.shape.n);
        require(a.degree && rest && n && n%a.channels()==0 && upload<=1 && first<end,
                "invalid SH transfer");
        const size_t rows=n/a.channels();
        require(rows<=end-first && rows<=BSPLAT_MODEL_BLOCK &&
                nm==(a.training ? a.moments()*rows : 0) && (!nm || moments),"invalid SH block size");
        const size_t offset=64ull*a.staged, at=4ull*first*a.channels(), state=4ull*first*a.moments();
        if (a.staged) require(upload ? first==a.reloaded : !a.reloaded,"invalid SH staging sequence");
        else gpu.ensure(Transfers,4*(n+nm));
        auto *p=gpu.host()+offset;
        if (upload) {
            require(finite(rest,n) && finite(moments,nm),"invalid SH state");
            std::memcpy(p,rest,4*n);
            if (nm) std::memcpy(p+4*n,moments,4*nm);
            gpu.begin();
            gpu.copy(Transfers,Coefficients,4*n,offset,at);
            if (nm) gpu.copy(Transfers,BandMoments,4*nm,offset+4*n,state);
            gpu.submit();
        } else {
            gpu.begin();
            gpu.copy(Coefficients,Transfers,4*n,at,offset);
            if (nm) gpu.copy(BandMoments,Transfers,4*nm,state,offset+4*n);
            gpu.submit();
            std::memcpy(rest,p,4*n);
            if (nm) std::memcpy(moments,p+4*n,4*nm);
        }
        return 1;
    });
}

API const BSplatDevice *bsplat_vk_init_v2(uint32_t policy, uint32_t *buffer) {
    static const BSplatDevice api{load,surfaces,step,window,gather,replace,finish,modelBlock,[]{session.reset();}};
    if (!buffer || !bsplat_valid_policy(policy)) return nullptr;
    try {
        session=std::make_unique<Session>();
        session->shape.surface=policy & 3u;
        session->degree=(policy & BSPLAT_DEGREE)>>3;
        session->shape.limitStretch=policy & BSPLAT_LIMIT_STRETCH;
        session->refined=(policy & BSPLAT_REFINED)!=0;
        session->gpu.init(session->degree,session->refined);
        *buffer=session->gpu.maxBufferRange();
        return &api;
    } catch (const std::exception &e) {
        std::fprintf(stderr,"BloodSplat Vulkan: %s\n",e.what());
        session.reset();
        return nullptr;
    }
}
