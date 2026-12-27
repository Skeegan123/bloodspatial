// Synchronous offscreen viewer. One upload owns the model, sort scratch
// and pipelines. Only the opaque pixel buffer crosses back on each draw.
#include <vulkan/vulkan.h>
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstring>
#include <memory>
#include <mutex>
#include <vector>
#include "shaders.h"

#ifdef _WIN32
#define BST_API extern "C" __declspec(dllexport)
#define BST_CALL __cdecl
#else
#define BST_API extern "C" __attribute__((visibility("default")))
#define BST_CALL
#endif

namespace {
struct Unsupported {};
struct AllocationFailure {};
void check(VkResult result) {
    if (result==VK_ERROR_OUT_OF_HOST_MEMORY || result==VK_ERROR_OUT_OF_DEVICE_MEMORY ||
        result==VK_ERROR_MEMORY_MAP_FAILED) throw AllocationFailure{};
    if (result!=VK_SUCCESS) throw Unsupported{};
}

// A failed Vulkan call may leave its output undefined. Only expose a
// single handle or mapping to cleanup after the call succeeds.
template<class T,class F,class... Args>
void acquire(T &out,F call,Args... args) {
    T value{};
    check(call(args...,&value));
    out=value;
}

constexpr VkFormat Format=VK_FORMAT_R32G32B32A32_SFLOAT;
constexpr VkImageUsageFlags Usage=VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT|VK_IMAGE_USAGE_STORAGE_BIT;
constexpr VkShaderStageFlags Stages=VK_SHADER_STAGE_COMPUTE_BIT|VK_SHADER_STAGE_VERTEX_BIT;
enum Binding { Rows, SH, Sprites, Keys, Temp, Scratch, Commands, Pixels, Image };
enum Kernel { Project, Histogram, Scan, Scatter, Verify, Pack, Quad, Blend };
struct View {
    float camera[26];
    uint32_t width, height;
    float focal;
    uint32_t count, shift, budget;
};
static_assert(sizeof(View)==128);

struct Buffer {
    VkBuffer handle{};
    VkDeviceMemory memory{};
    VkDeviceSize bytes{};
    void *mapped{};
};

class Viewer {
    VkInstance instance{};
    VkPhysicalDevice gpu{};
    VkPhysicalDeviceMemoryProperties memory{};
    VkPhysicalDeviceLimits limits{};
    VkDeviceSize maxAllocation{};
    VkExtent3D extent{};
    VkDevice device{};
    VkQueue queue{};
    VkCommandPool pool{};
    VkCommandBuffer cmd{};
    VkFence fence{};
    VkDescriptorPool descriptors{};
    VkDescriptorSetLayout bindings{};
    VkDescriptorSet set{};
    VkPipelineLayout layout{};
    VkShaderModule modules[Blend+1]{};
    VkPipeline pipelines[Quad+1]{};
    VkRenderPass pass{};
    VkImage image{};
    VkDeviceMemory storage{};
    VkImageView target{};
    VkFramebuffer framebuffer{};
    uint32_t width{}, height{}, count{}, budget{}, stride{};
    Buffer buffers[Image]{}, staging{};

    void select(VkDeviceSize largest,VkDeviceSize resident) {
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.pApplicationName="BloodSpatial Studio";
        app.apiVersion=VK_API_VERSION_1_1;
        VkInstanceCreateInfo info{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        info.pApplicationInfo=&app;
        acquire(instance,vkCreateInstance,&info,nullptr);
        uint32_t n=0, family=0;
        check(vkEnumeratePhysicalDevices(instance,&n,nullptr));
        std::vector<VkPhysicalDevice> devices(n);
        check(vkEnumeratePhysicalDevices(instance,&n,devices.data()));
        int best=0;
        for (auto candidate:devices) {
            VkPhysicalDeviceMaintenance3Properties alloc{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MAINTENANCE_3_PROPERTIES};
            VkPhysicalDeviceProperties2 props{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2,&alloc};
            vkGetPhysicalDeviceProperties2(candidate,&props);
            const auto &p=props.properties;
            const auto &l=p.limits;
            int score=p.deviceType==VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ? 3 :
                      p.deviceType==VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ? 2 : 1;
            if (score<=best || p.apiVersion<VK_API_VERSION_1_1 ||
                l.maxComputeWorkGroupInvocations<256 || l.maxComputeWorkGroupSize[0]<256 ||
                (count+255)/256>l.maxComputeWorkGroupCount[0] ||
                l.maxPerStageDescriptorStorageBuffers<Image || l.maxDescriptorSetStorageBuffers<Image ||
                largest>l.maxStorageBufferRange || largest>alloc.maxMemoryAllocationSize) continue;
            VkPhysicalDeviceMemoryProperties heaps{};
            vkGetPhysicalDeviceMemoryProperties(candidate,&heaps);
            VkDeviceSize local=0;
            for (uint32_t i=0;i<heaps.memoryHeapCount;i++)
                if (heaps.memoryHeaps[i].flags&VK_MEMORY_HEAP_DEVICE_LOCAL_BIT) local+=heaps.memoryHeaps[i].size;
            if (resident>local) continue;
            VkFormatProperties format{};
            VkImageFormatProperties supported{};
            vkGetPhysicalDeviceFormatProperties(candidate,Format,&format);
            if (!(format.optimalTilingFeatures&VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BLEND_BIT) ||
                vkGetPhysicalDeviceImageFormatProperties(candidate,Format,VK_IMAGE_TYPE_2D,
                    VK_IMAGE_TILING_OPTIMAL,Usage,0,&supported)!=VK_SUCCESS) continue;
            uint32_t size=0;
            vkGetPhysicalDeviceQueueFamilyProperties(candidate,&size,nullptr);
            std::vector<VkQueueFamilyProperties> families(size);
            vkGetPhysicalDeviceQueueFamilyProperties(candidate,&size,families.data());
            constexpr auto required=VK_QUEUE_COMPUTE_BIT|VK_QUEUE_GRAPHICS_BIT;
            for (uint32_t i=0;i<size;i++) {
                if ((families[i].queueFlags&required)!=required) continue;
                gpu=candidate;
                family=i;
                memory=heaps;
                limits=l;
                extent=supported.maxExtent;
                maxAllocation=alloc.maxMemoryAllocationSize;
                // Units of 4x4 pixel blocks. Bound software rasterization
                // more tightly than hardware to avoid prolonged stalls.
                budget=p.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU ? 1u<<21 : 1u<<26;
                best=score;
                break;
            }
        }
        if (!gpu) throw Unsupported{};
        float priority=1;
        VkDeviceQueueCreateInfo q{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        q.queueFamilyIndex=family;
        q.queueCount=1;
        q.pQueuePriorities=&priority;
        VkDeviceCreateInfo d{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        d.queueCreateInfoCount=1;
        d.pQueueCreateInfos=&q;
        acquire(device,vkCreateDevice,gpu,&d,nullptr);
        vkGetDeviceQueue(device,family,0,&queue);
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.queueFamilyIndex=family;
        acquire(pool,vkCreateCommandPool,device,&pi,nullptr);
        VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        ai.commandPool=pool;
        ai.commandBufferCount=1;
        acquire(cmd,vkAllocateCommandBuffers,device,&ai);
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        acquire(fence,vkCreateFence,device,&fi,nullptr);
    }

    void allocate(VkMemoryRequirements req,VkDeviceMemory &out,bool host=false) {
        if (req.size>maxAllocation) throw AllocationFailure{};
        VkMemoryPropertyFlags need=host ? VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT :
                                          VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        uint32_t index=UINT32_MAX;
        for (uint32_t i=0;i<memory.memoryTypeCount;i++) {
            auto type=memory.memoryTypes[i];
            if (!(req.memoryTypeBits&(1u<<i)) || (type.propertyFlags&need)!=need ||
                memory.memoryHeaps[type.heapIndex].size<req.size) continue;
            index=i;
            if (!host || (type.propertyFlags&VK_MEMORY_PROPERTY_HOST_CACHED_BIT)) break;
        }
        if (index==UINT32_MAX) throw AllocationFailure{};
        VkMemoryAllocateInfo info{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        info.allocationSize=req.size;
        info.memoryTypeIndex=index;
        acquire(out,vkAllocateMemory,device,&info,nullptr);
    }

    void buffer(Buffer &b,VkDeviceSize bytes,VkBufferUsageFlags usage,bool host=false) {
        VkBufferCreateInfo info{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        info.size=b.bytes=bytes;
        info.usage=usage;
        acquire(b.handle,vkCreateBuffer,device,&info,nullptr);
        VkMemoryRequirements req;
        vkGetBufferMemoryRequirements(device,b.handle,&req);
        allocate(req,b.memory,host);
        check(vkBindBufferMemory(device,b.handle,b.memory,0));
        if (host) acquire(b.mapped,vkMapMemory,device,b.memory,0,VK_WHOLE_SIZE,0);
    }

    void release(Buffer &b) {
        if (b.mapped) vkUnmapMemory(device,b.memory);
        vkDestroyBuffer(device,b.handle,nullptr);
        vkFreeMemory(device,b.memory,nullptr);
        b={};
    }

    void begin() {
        check(vkResetCommandPool(device,pool,0));
        VkCommandBufferBeginInfo info{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        info.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        check(vkBeginCommandBuffer(cmd,&info));
    }

    void submit() {
        check(vkEndCommandBuffer(cmd));
        check(vkResetFences(device,1,&fence));
        VkSubmitInfo info{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        info.commandBufferCount=1;
        info.pCommandBuffers=&cmd;
        check(vkQueueSubmit(queue,1,&info,fence));
        check(vkWaitForFences(device,1,&fence,VK_TRUE,UINT64_MAX));
    }

    void barrier(VkPipelineStageFlags from,VkAccessFlags writes,VkPipelineStageFlags to,VkAccessFlags reads) {
        VkMemoryBarrier memoryBarrier{VK_STRUCTURE_TYPE_MEMORY_BARRIER,nullptr,writes,reads};
        vkCmdPipelineBarrier(cmd,from,to,0,1,&memoryBarrier,0,nullptr,0,nullptr);
    }

    void transfer(Binding slot,const float *data) {
        auto &b=buffers[slot];
        for (VkDeviceSize offset=0;offset<b.bytes;offset+=staging.bytes) {
            VkDeviceSize n=std::min(staging.bytes,b.bytes-offset);
            const float *src=data+offset/4;
            for (size_t i=0;i<n/4;i++)
                if (!std::isfinite(src[i])) throw Unsupported{};
            if (slot==Rows) {
                // A chunk can begin partway through a 20-float CPU row.
                size_t first=(stride+3-(offset/4)%stride)%stride;
                for (size_t i=first;i<n/4;i+=stride)
                    if (src[i]<0 || src[i]>1) throw Unsupported{};
            }
            std::memcpy(staging.mapped,src,size_t(n));
            begin();
            VkBufferCopy copy{0,offset,n};
            vkCmdCopyBuffer(cmd,staging.handle,b.handle,1,&copy);
            barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,VK_ACCESS_TRANSFER_WRITE_BIT,
                    VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_ACCESS_SHADER_READ_BIT);
            submit();
        }
    }

    void descriptorsInit() {
        VkDescriptorSetLayoutBinding slots[Image+1]{};
        for (uint32_t i=0;i<=Image;i++) {
            auto type=i==Image ? VK_DESCRIPTOR_TYPE_STORAGE_IMAGE : VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            VkShaderStageFlags stages=VK_SHADER_STAGE_COMPUTE_BIT;
            if (i==Sprites || i==Keys) stages|=VK_SHADER_STAGE_VERTEX_BIT;
            slots[i]={i,type,1,stages,nullptr};
        }
        VkDescriptorSetLayoutCreateInfo li{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        li.bindingCount=Image+1;
        li.pBindings=slots;
        acquire(bindings,vkCreateDescriptorSetLayout,device,&li,nullptr);
        VkDescriptorPoolSize sizes[]={{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,Image},{VK_DESCRIPTOR_TYPE_STORAGE_IMAGE,1}};
        VkDescriptorPoolCreateInfo di{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        di.maxSets=1;
        di.poolSizeCount=2;
        di.pPoolSizes=sizes;
        acquire(descriptors,vkCreateDescriptorPool,device,&di,nullptr);
        VkDescriptorSetAllocateInfo ai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        ai.descriptorPool=descriptors;
        ai.descriptorSetCount=1;
        ai.pSetLayouts=&bindings;
        acquire(set,vkAllocateDescriptorSets,device,&ai);
        VkPushConstantRange range{Stages,0,sizeof(View)};
        VkPipelineLayoutCreateInfo pl{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        pl.setLayoutCount=1;
        pl.pSetLayouts=&bindings;
        pl.pushConstantRangeCount=1;
        pl.pPushConstantRanges=&range;
        acquire(layout,vkCreatePipelineLayout,device,&pl,nullptr);
    }

    template<size_t N>
    VkPipelineShaderStageCreateInfo shader(Kernel k,const uint32_t (&code)[N],VkShaderStageFlagBits stage) {
        VkShaderModuleCreateInfo info{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        info.codeSize=sizeof(code);
        info.pCode=code;
        acquire(modules[k],vkCreateShaderModule,device,&info,nullptr);
        return {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,nullptr,0,stage,modules[k],"main",nullptr};
    }

    template<size_t N>
    void compute(Kernel k,const uint32_t (&code)[N],uint32_t degree=0) {
        VkComputePipelineCreateInfo pipe{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        pipe.layout=layout;
        pipe.stage=shader(k,code,VK_SHADER_STAGE_COMPUTE_BIT);
        VkSpecializationMapEntry key{0,0,4};
        VkSpecializationInfo spec{1,&key,4,&degree};
        if (k==Project) pipe.stage.pSpecializationInfo=&spec;
        acquire(pipelines[k],vkCreateComputePipelines,device,VK_NULL_HANDLE,1,&pipe,nullptr);
    }

    void graphics() {
        VkAttachmentDescription color{};
        color.format=Format;
        color.samples=VK_SAMPLE_COUNT_1_BIT;
        color.loadOp=VK_ATTACHMENT_LOAD_OP_CLEAR;
        color.storeOp=VK_ATTACHMENT_STORE_OP_STORE;
        color.finalLayout=VK_IMAGE_LAYOUT_GENERAL;
        VkAttachmentReference reference{0,VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
        VkSubpassDescription subpass{};
        subpass.colorAttachmentCount=1;
        subpass.pColorAttachments=&reference;
        VkSubpassDependency ready{0,VK_SUBPASS_EXTERNAL,VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
            VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,VK_ACCESS_SHADER_READ_BIT,0};
        VkRenderPassCreateInfo ri{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
        ri.attachmentCount=1;
        ri.pAttachments=&color;
        ri.subpassCount=1;
        ri.pSubpasses=&subpass;
        ri.dependencyCount=1;
        ri.pDependencies=&ready;
        acquire(pass,vkCreateRenderPass,device,&ri,nullptr);

        VkPipelineShaderStageCreateInfo stages[]={shader(Quad,quadCode,VK_SHADER_STAGE_VERTEX_BIT),
                                                 shader(Blend,blendCode,VK_SHADER_STAGE_FRAGMENT_BIT)};
        VkPipelineVertexInputStateCreateInfo vi{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        VkPipelineInputAssemblyStateCreateInfo ia{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
        ia.topology=VK_PRIMITIVE_TOPOLOGY_TRIANGLE_STRIP;
        VkPipelineViewportStateCreateInfo vp{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
        vp.viewportCount=vp.scissorCount=1;
        VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
        rs.lineWidth=1;
        VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
        ms.rasterizationSamples=VK_SAMPLE_COUNT_1_BIT;
        // Destination alpha is remaining transmittance T. Each instance
        // adds T * alpha * rgb, then multiplies T by (1 - alpha).
        VkPipelineColorBlendAttachmentState blend{VK_TRUE,VK_BLEND_FACTOR_DST_ALPHA,VK_BLEND_FACTOR_ONE,
            VK_BLEND_OP_ADD,VK_BLEND_FACTOR_ZERO,VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA,VK_BLEND_OP_ADD,15};
        VkPipelineColorBlendStateCreateInfo cb{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
        cb.attachmentCount=1;
        cb.pAttachments=&blend;
        VkDynamicState dynamic[]={VK_DYNAMIC_STATE_VIEWPORT,VK_DYNAMIC_STATE_SCISSOR};
        VkPipelineDynamicStateCreateInfo ds{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
        ds.dynamicStateCount=2;
        ds.pDynamicStates=dynamic;
        VkGraphicsPipelineCreateInfo pipe{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
        pipe.stageCount=2;
        pipe.pStages=stages;
        pipe.pVertexInputState=&vi;
        pipe.pInputAssemblyState=&ia;
        pipe.pViewportState=&vp;
        pipe.pRasterizationState=&rs;
        pipe.pMultisampleState=&ms;
        pipe.pColorBlendState=&cb;
        pipe.pDynamicState=&ds;
        pipe.layout=layout;
        pipe.renderPass=pass;
        acquire(pipelines[Quad],vkCreateGraphicsPipelines,device,VK_NULL_HANDLE,1,&pipe,nullptr);
        for (auto &m:modules) {
            vkDestroyShaderModule(device,m,nullptr);
            m=VK_NULL_HANDLE;
        }
    }

    void releaseTarget() {
        vkDestroyFramebuffer(device,framebuffer,nullptr);
        vkDestroyImageView(device,target,nullptr);
        vkDestroyImage(device,image,nullptr);
        vkFreeMemory(device,storage,nullptr);
        framebuffer=VK_NULL_HANDLE;
        target=VK_NULL_HANDLE;
        image=VK_NULL_HANDLE;
        storage=VK_NULL_HANDLE;
        release(buffers[Pixels]);
        width=height=0;
    }

    bool resize(uint32_t w,uint32_t h) {
        if (w<=width && h<=height) return true;
        auto fits=[&](uint32_t x,uint32_t y) {
            VkDeviceSize area=VkDeviceSize(x)*y;
            return x<=extent.width && y<=extent.height && x<=limits.maxFramebufferWidth &&
                   y<=limits.maxFramebufferHeight && x<=limits.maxViewportDimensions[0] &&
                   y<=limits.maxViewportDimensions[1] && area<=33554432 &&
                   4*(area+1)<=limits.maxStorageBufferRange && 16*area<=maxAllocation;
        };
        if (!fits(w,h)) return false;
        // Keep capacity across full-size and interactive renders. Avoid a
        // large square allocation when switching between opposite aspects.
        uint32_t x=std::max(width,w), y=std::max(height,h);
        if (!fits(x,y) || uint64_t(x)*y>2*uint64_t(w)*h) { x=w; y=h; }
        releaseTarget();
        buffer(buffers[Pixels],4*(VkDeviceSize(x)*y+1),VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,true);
        VkImageCreateInfo ci{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ci.imageType=VK_IMAGE_TYPE_2D;
        ci.format=Format;
        ci.extent={x,y,1};
        ci.mipLevels=ci.arrayLayers=1;
        ci.samples=VK_SAMPLE_COUNT_1_BIT;
        ci.usage=Usage;
        acquire(image,vkCreateImage,device,&ci,nullptr);
        VkMemoryRequirements req;
        vkGetImageMemoryRequirements(device,image,&req);
        allocate(req,storage);
        check(vkBindImageMemory(device,image,storage,0));
        VkImageViewCreateInfo vi{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vi.image=image;
        vi.viewType=VK_IMAGE_VIEW_TYPE_2D;
        vi.format=Format;
        vi.subresourceRange={VK_IMAGE_ASPECT_COLOR_BIT,0,1,0,1};
        acquire(target,vkCreateImageView,device,&vi,nullptr);
        VkFramebufferCreateInfo fi{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
        fi.renderPass=pass;
        fi.attachmentCount=1;
        fi.pAttachments=&target;
        fi.width=x;
        fi.height=y;
        fi.layers=1;
        acquire(framebuffer,vkCreateFramebuffer,device,&fi,nullptr);

        VkDescriptorBufferInfo info[Image]{};
        VkDescriptorImageInfo attachment{VK_NULL_HANDLE,target,VK_IMAGE_LAYOUT_GENERAL};
        VkWriteDescriptorSet writes[Image+1]{};
        for (uint32_t i=0;i<=Image;i++) {
            auto &write=writes[i];
            write.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            write.dstSet=set;
            write.dstBinding=i;
            write.descriptorCount=1;
            if (i==Image) {
                write.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
                write.pImageInfo=&attachment;
            } else {
                info[i]={buffers[i].handle,0,buffers[i].bytes};
                write.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
                write.pBufferInfo=&info[i];
            }
        }
        vkUpdateDescriptorSets(device,Image+1,writes,0,nullptr);
        width=x;
        height=y;
        return true;
    }

    void dispatch(Kernel k,uint32_t groups=0) {
        vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipelines[k]);
        if (groups) vkCmdDispatch(cmd,groups,1,1);
        else vkCmdDispatchIndirect(cmd,buffers[Commands].handle,sizeof(VkDrawIndirectCommand));
        barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_ACCESS_SHADER_WRITE_BIT,
                VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT|VK_PIPELINE_STAGE_DRAW_INDIRECT_BIT|VK_PIPELINE_STAGE_VERTEX_SHADER_BIT,
                VK_ACCESS_SHADER_READ_BIT|VK_ACCESS_SHADER_WRITE_BIT|VK_ACCESS_INDIRECT_COMMAND_READ_BIT);
    }

public:
    ~Viewer() {
        if (device) {
            vkDeviceWaitIdle(device);
            vkDestroyFence(device,fence,nullptr);
            vkDestroyCommandPool(device,pool,nullptr);
            vkDestroyDescriptorPool(device,descriptors,nullptr);
            releaseTarget();
            release(staging);
            for (unsigned i=0;i<Pixels;i++) release(buffers[i]);
            for (auto m:modules) vkDestroyShaderModule(device,m,nullptr);
            for (auto p:pipelines) vkDestroyPipeline(device,p,nullptr);
            vkDestroyRenderPass(device,pass,nullptr);
            vkDestroyPipelineLayout(device,layout,nullptr);
            vkDestroyDescriptorSetLayout(device,bindings,nullptr);
            vkDestroyDevice(device,nullptr);
        }
        if (instance) vkDestroyInstance(instance,nullptr);
    }

    void upload(const float *rows,uint32_t n,const float *sh,uint32_t degree,uint32_t rowSize) {
        count=n;
        stride=rowSize;
        VkDeviceSize rowBytes=4ull*stride*n, shBytes=12ull*degree*(degree+2)*n;
        VkDeviceSize largest=std::max(rowBytes,shBytes);
        VkDeviceSize sizes[]={rowBytes,std::max<VkDeviceSize>(4,shBytes),64ull*n,8ull*n,8ull*n,
                              4ull*(3+256+256*((n+1023)/1024)),32};
        VkDeviceSize resident=0;
        for (auto bytes:sizes) resident+=bytes;
        select(largest,resident);
        for (unsigned i=0;i<Pixels;i++) {
            VkBufferUsageFlags usage=VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
            if (i==Rows || i==SH || i==Scratch) usage|=VK_BUFFER_USAGE_TRANSFER_DST_BIT;
            if (i==Commands) usage|=VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT;
            buffer(buffers[i],sizes[i],usage);
        }
        buffer(staging,std::min<VkDeviceSize>(largest,16u<<20),VK_BUFFER_USAGE_TRANSFER_SRC_BIT,true);
        transfer(Rows,rows);
        if (degree) transfer(SH,sh);
        release(staging);
        descriptorsInit();
        compute(Project,projectCode,degree);
        compute(Histogram,histogramCode);
        compute(Scan,scanCode);
        compute(Scatter,scatterCode);
        compute(Verify,verifyCode);
        compute(Pack,packCode);
        graphics();
    }

    int draw(const float *camera,uint32_t w,uint32_t h,float focal,uint32_t *rgba) {
        try {
            if (!resize(w,h)) return -2;
        } catch (AllocationFailure &) {
            // The previous submission has completed. Drop a partial surface,
            // keep the static model, and require fresh descriptors on retry.
            releaseTarget();
            return -2;
        }
        View view{{},w,h,focal,count,0,budget};
        std::memcpy(view.camera,camera,sizeof(view.camera));
        view.camera[15]=float(stride/4);
        begin();
        vkCmdFillBuffer(cmd,buffers[Scratch].handle,0,12,0);
        barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,VK_ACCESS_TRANSFER_WRITE_BIT,
                VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_ACCESS_SHADER_READ_BIT|VK_ACCESS_SHADER_WRITE_BIT);
        vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,layout,0,1,&set,0,nullptr);
        vkCmdPushConstants(cmd,layout,Stages,0,sizeof(view),&view);
        dispatch(Project,(count+255)/256);
        for (uint32_t shift=0;shift<32;shift+=8) {
            vkCmdPushConstants(cmd,layout,Stages,offsetof(View,shift),sizeof(shift),&shift);
            uint32_t groups=shift==0 ? (count+1023)/1024 : 0;
            dispatch(Histogram,groups);
            dispatch(Scan,256);
            dispatch(Scan,1);
            dispatch(Scatter,groups);
        }
        dispatch(Verify);

        VkClearValue clear{};
        clear.color.float32[3]=1;
        VkRenderPassBeginInfo ri{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
        ri.renderPass=pass;
        ri.framebuffer=framebuffer;
        ri.renderArea.extent={w,h};
        ri.clearValueCount=1;
        ri.pClearValues=&clear;
        vkCmdBeginRenderPass(cmd,&ri,VK_SUBPASS_CONTENTS_INLINE);
        VkViewport viewport{0,0,float(w),float(h),0,1};
        vkCmdSetViewport(cmd,0,1,&viewport);
        vkCmdSetScissor(cmd,0,1,&ri.renderArea);
        vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_GRAPHICS,pipelines[Quad]);
        vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_GRAPHICS,layout,0,1,&set,0,nullptr);
        vkCmdDrawIndirect(cmd,buffers[Commands].handle,0,1,sizeof(VkDrawIndirectCommand));
        vkCmdEndRenderPass(cmd);

        vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipelines[Pack]);
        vkCmdDispatch(cmd,(w+15)/16,(h+15)/16,1);
        barrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,VK_ACCESS_SHADER_WRITE_BIT,
                VK_PIPELINE_STAGE_HOST_BIT,VK_ACCESS_HOST_READ_BIT);
        submit();
        const auto *out=static_cast<const uint32_t *>(buffers[Pixels].mapped);
        if (*out & 4) return -1;
        if (*out) return *out==2 ? -2 : 0;
        std::memcpy(rgba,out+1,size_t(w)*h*4);
        return true;
    }
};

bool valid(const float *camera) {
    for (int i=0;i<26;i++) if (!std::isfinite(camera[i])) return false;
    for (int i=0;i<3;i++) {
        const float *a=camera+4*i, *b=camera+4*((i+1)%3), *c=camera+4*((i+2)%3);
        for (int j=0;j<3;j++) {
            int k=(j+1)%3, l=(j+2)%3;
            if (!(std::abs(a[k]*b[l]-a[l]*b[k]-c[j])<1e-3f)) return false;
        }
        if (!(std::abs(a[0]*a[0]+a[1]*a[1]+a[2]*a[2]-1)<1e-3f)) return false;
    }
    return true;
}

std::mutex lock;
std::unique_ptr<Viewer> viewer;
} // namespace

BST_API int BST_CALL bst_vk_upload_v3(const float *rows,uint64_t count,const float *sh,uint32_t degree,uint32_t stride) noexcept try {
    std::lock_guard<std::mutex> guard(lock);
    viewer.reset();
    if (!rows || !count || (stride!=16 && stride!=20) || count>UINT32_MAX/128 || degree>3 || (degree && !sh)) return 0;
    auto next=std::make_unique<Viewer>();
    next->upload(rows,uint32_t(count),sh,degree,stride);
    viewer=std::move(next);
    return 1;
} catch (...) { return 0; }

BST_API int BST_CALL bst_vk_draw_v3(const float *camera,uint32_t w,uint32_t h,float focal,uint32_t *rgba) noexcept try {
    if (!camera || !rgba || !w || !h || w>65535 || h>65535 || uint64_t(w)*h>33554432 ||
        !std::isfinite(focal) || focal<=0 || !valid(camera)) return 0;
    std::lock_guard<std::mutex> guard(lock);
    try {
        return viewer ? viewer->draw(camera,w,h,focal,rgba) : 0;
    } catch (...) {
        viewer.reset();
        return 0;
    }
} catch (...) { return 0; }

BST_API void BST_CALL bst_vk_close_v3() noexcept try {
    std::lock_guard<std::mutex> guard(lock);
    viewer.reset();
} catch (...) {}
