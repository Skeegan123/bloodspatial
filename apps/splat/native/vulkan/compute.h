// Vulkan resources for one synchronous CLI session. The transfer buffer is
// host visible. Per-view inputs are too if the GPU exposes mappable local
// memory. Training never maps device-local optimizer state.
#pragma once
#include <vulkan/vulkan.h>
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <vector>
#include "shaders.h"

namespace bsplat {
inline void check(VkResult result, const char *operation) {
    if (result != VK_SUCCESS) {
        std::fprintf(stderr,"BloodSplat Vulkan error %d: ",int(result));
        throw std::runtime_error(operation);
    }
}
#define VK_CHECK(expr) check((expr),#expr)

enum Binding {
    Model, Projections, Bins, References, Gradients, History, Coefficients, Targets,
    Render, Counts, Frame, Derivatives, Scores, Planes, Bounds, BandMoments, Transfers, BufferCount
};
// Rasterization reads measured ranges. Optimization and density edits
// use that same slot for SH moments. Keeping two sets preserves the
// original 15-storage-buffer limit and camera arithmetic.
constexpr uint32_t BindingCount=Bounds+1;
enum Kernel { Project, Scan, Scatter, Order, Tiles, Optimize, Edit, LateTiles, Reduce, ReducedOptimize, KernelCount };

struct Buffer {
    VkBuffer handle{};
    VkDeviceMemory memory{};
    void *mapping{};
    VkDeviceSize bytes{};
};

class Compute {
    VkInstance instance{};
    VkPhysicalDevice gpu{};
    VkPhysicalDeviceProperties props{};
    VkPhysicalDeviceMemoryProperties memory{};
    VkDevice device{};
    VkQueue queue{};
    uint32_t family{}, timestampBits{};
    // A view can submit its first half while the host stages the second.
    // One fence covers both, so neither pool resets with work in flight.
    VkCommandPool pools[2]{};
    VkCommandBuffer commands[2]{};
    VkCommandBuffer cmd{};
    VkFence fence{};
    VkDescriptorPool descriptors{};
    VkDescriptorSetLayout layout{};
    VkDescriptorSet sets[2]{};
    VkDescriptorSet bound{};
    VkPipelineLayout pipelineLayout{};
    VkPipeline pipelines[KernelCount]{};
    uint32_t tilePhase[2]{};
    Buffer buffers[BufferCount]{};
    VkDeviceSize peakBytes{}, maxAllocation{};
    uint32_t bufferRange{};
    VkQueryPool queries{};
    double elapsed[KernelCount]{};
    uint32_t samples[KernelCount]{};
    Kernel dispatches[KernelCount]{};
    uint32_t dispatchCount{};

    void select() {
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.pApplicationName="BloodSplat";
        app.apiVersion=VK_API_VERSION_1_3;
        VkInstanceCreateInfo info{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        info.pApplicationInfo=&app;
        VK_CHECK(vkCreateInstance(&info,nullptr,&instance));
        uint32_t count=0;
        VK_CHECK(vkEnumeratePhysicalDevices(instance,&count,nullptr));
        std::vector<VkPhysicalDevice> devices(count);
        VK_CHECK(vkEnumeratePhysicalDevices(instance,&count,devices.data()));
        int best=0;
        for (auto candidate:devices) {
            VkPhysicalDeviceMaintenance4Properties sizes{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MAINTENANCE_4_PROPERTIES};
            VkPhysicalDeviceMaintenance3Properties alloc{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MAINTENANCE_3_PROPERTIES,&sizes};
            VkPhysicalDeviceSubgroupSizeControlProperties control{
                VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_SIZE_CONTROL_PROPERTIES,&alloc};
            VkPhysicalDeviceSubgroupProperties sub{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_PROPERTIES,&control};
            VkPhysicalDeviceProperties2 p{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2,&sub};
            vkGetPhysicalDeviceProperties2(candidate,&p);
            auto &d=p.properties;
            int score=d.deviceType==VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ? 2 :
                      d.deviceType==VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ? 1 : 0;
            const auto required=VK_SUBGROUP_FEATURE_BASIC_BIT | VK_SUBGROUP_FEATURE_VOTE_BIT | VK_SUBGROUP_FEATURE_BALLOT_BIT |
                VK_SUBGROUP_FEATURE_ARITHMETIC_BIT | VK_SUBGROUP_FEATURE_SHUFFLE_BIT;
            if (score<=best || d.apiVersion<VK_API_VERSION_1_3 ||
                (sub.supportedOperations&required)!=required ||
                !(control.requiredSubgroupSizeStages&VK_SHADER_STAGE_COMPUTE_BIT) ||
                control.minSubgroupSize>32 || control.maxSubgroupSize<32 ||
                control.maxComputeWorkgroupSubgroups<8 || d.limits.maxComputeWorkGroupInvocations<256 ||
                d.limits.maxComputeWorkGroupSize[0]<256 ||
                d.limits.maxDescriptorSetStorageBuffers<BindingCount ||
                d.limits.maxPerStageDescriptorStorageBuffers<BindingCount) continue;
            // Pixel rejection, variable-size footprints and projection
            // all branch within a subgroup before the next collective.
            VkPhysicalDeviceShaderMaximalReconvergenceFeaturesKHR uniform{
                VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_MAXIMAL_RECONVERGENCE_FEATURES_KHR};
            VkPhysicalDeviceSubgroupSizeControlFeatures size{
                VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_SIZE_CONTROL_FEATURES,&uniform};
            VkPhysicalDeviceFeatures2 features{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2,&size};
            vkGetPhysicalDeviceFeatures2(candidate,&features);
            if (!size.subgroupSizeControl || !size.computeFullSubgroups || !uniform.shaderMaximalReconvergence) continue;
            uint32_t n=0;
            vkGetPhysicalDeviceQueueFamilyProperties(candidate,&n,nullptr);
            std::vector<VkQueueFamilyProperties> queues(n);
            vkGetPhysicalDeviceQueueFamilyProperties(candidate,&n,queues.data());
            for (uint32_t i=0;i<n;i++) {
                if (!(queues[i].queueFlags&VK_QUEUE_COMPUTE_BIT)) continue;
                gpu=candidate;
                family=i;
                props=d;
                maxAllocation=alloc.maxMemoryAllocationSize;
                bufferRange=uint32_t(std::min<VkDeviceSize>(d.limits.maxStorageBufferRange,
                                     std::min(sizes.maxBufferSize,maxAllocation)));
                timestampBits=queues[i].timestampValidBits;
                best=score;
                break;
            }
        }
        if (!gpu) throw std::runtime_error("need a Vulkan 1.3 GPU with full 32-lane compute subgroups and maximal reconvergence");
        vkGetPhysicalDeviceMemoryProperties(gpu,&memory);
        float priority=1;
        VkDeviceQueueCreateInfo q{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        q.queueFamilyIndex=family;
        q.queueCount=1;
        q.pQueuePriorities=&priority;
        const char *extension=VK_KHR_SHADER_MAXIMAL_RECONVERGENCE_EXTENSION_NAME;
        VkPhysicalDeviceShaderMaximalReconvergenceFeaturesKHR uniform{
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_MAXIMAL_RECONVERGENCE_FEATURES_KHR,nullptr,VK_TRUE};
        VkPhysicalDeviceSubgroupSizeControlFeatures size{
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_SIZE_CONTROL_FEATURES,&uniform,VK_TRUE,VK_TRUE};
        VkDeviceCreateInfo d{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,&size};
        d.enabledExtensionCount=1;
        d.ppEnabledExtensionNames=&extension;
        d.queueCreateInfoCount=1;
        d.pQueueCreateInfos=&q;
        VK_CHECK(vkCreateDevice(gpu,&d,nullptr,&device));
        vkGetDeviceQueue(device,family,0,&queue);
    }

    template<size_t N>
    void pipeline(Kernel index, const uint32_t (&code)[N], uint32_t phase=0, bool refine=false) {
        VkShaderModuleCreateInfo info{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        info.codeSize=sizeof(code);
        info.pCode=code;
        VkShaderModule module{};
        VK_CHECK(vkCreateShaderModule(device,&info,nullptr,&module));
        VkPipelineShaderStageRequiredSubgroupSizeCreateInfo size{
            VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_REQUIRED_SUBGROUP_SIZE_CREATE_INFO,nullptr,32};
        VkComputePipelineCreateInfo pipe{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        pipe.stage={VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,&size};
        pipe.stage.flags=VK_PIPELINE_SHADER_STAGE_CREATE_REQUIRE_FULL_SUBGROUPS_BIT;
        pipe.stage.stage=VK_SHADER_STAGE_COMPUTE_BIT;
        pipe.stage.module=module;
        pipe.stage.pName="main";
        // Specialize legacy projection too. A runtime branch can change
        // instruction contraction and move a bound across a tile edge.
        const VkSpecializationMapEntry keys[]={{0,0,4},{1,4,4}};
        const uint32_t values[]={phase,1};
        const uint32_t count=(index==ReducedOptimize || refine) ? 2 : 1;
        const VkSpecializationInfo mode{count,keys,count*sizeof(uint32_t),values};
        if (index==Tiles || index==LateTiles || index==Project || index==Optimize || index==ReducedOptimize || index==Edit)
            pipe.stage.pSpecializationInfo=&mode;
        pipe.layout=pipelineLayout;
        VkResult result=vkCreateComputePipelines(device,VK_NULL_HANDLE,1,&pipe,nullptr,&pipelines[index]);
        vkDestroyShaderModule(device,module,nullptr);
        check(result,"vkCreateComputePipelines");
    }

    void release(Buffer &b) {
        if (b.mapping) vkUnmapMemory(device,b.memory);
        vkDestroyBuffer(device,b.handle,nullptr);
        vkFreeMemory(device,b.memory,nullptr);
        b={};
    }

public:
    Compute()=default;
    Compute(const Compute &)=delete;
    Compute &operator=(const Compute &)=delete;
    ~Compute() {
        if (device) {
            vkDeviceWaitIdle(device);
            if (queries) {
                std::fprintf(stderr,"Vulkan peak buffer bytes: %llu\n",(unsigned long long)peakBytes);
                const char *names[]={"project","scan","scatter","order","tiles","optimize","edit","late_tiles","reduce","reduced_optimize"};
                static_assert(sizeof(names)/sizeof(*names)==KernelCount);
                for (unsigned i=0;i<KernelCount;i++) if (samples[i])
                    std::fprintf(stderr,"Vulkan %s: %.3f ms/dispatch (%u samples)\n",
                                 names[i],elapsed[i]/samples[i],samples[i]);
            }
            vkDestroyQueryPool(device,queries,nullptr);
            vkDestroyFence(device,fence,nullptr);
            for (auto pool:pools) vkDestroyCommandPool(device,pool,nullptr);
            vkDestroyDescriptorPool(device,descriptors,nullptr);
            for (auto &b:buffers) release(b);
            for (auto p:pipelines) vkDestroyPipeline(device,p,nullptr);
            vkDestroyPipelineLayout(device,pipelineLayout,nullptr);
            vkDestroyDescriptorSetLayout(device,layout,nullptr);
            vkDestroyDevice(device,nullptr);
        }
        if (instance) vkDestroyInstance(instance,nullptr);
    }

    void init(uint32_t degree, bool refined) {
        select();
        VkCommandPoolCreateInfo pi{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pi.queueFamilyIndex=family;
        for (uint32_t i=0;i<2;i++) {
            VK_CHECK(vkCreateCommandPool(device,&pi,nullptr,&pools[i]));
            VkCommandBufferAllocateInfo ai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
            ai.commandPool=pools[i];
            ai.commandBufferCount=1;
            VK_CHECK(vkAllocateCommandBuffers(device,&ai,&commands[i]));
        }
        VkFenceCreateInfo fi{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        VK_CHECK(vkCreateFence(device,&fi,nullptr,&fence));
        VkDescriptorSetLayoutBinding slots[BindingCount]{};
        for (uint32_t i=0;i<BindingCount;i++)
            slots[i]={i,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
        VkDescriptorSetLayoutCreateInfo li{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        li.bindingCount=BindingCount;
        li.pBindings=slots;
        VK_CHECK(vkCreateDescriptorSetLayout(device,&li,nullptr,&layout));
        VkDescriptorPoolSize count{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,2*BindingCount};
        VkDescriptorPoolCreateInfo di{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        di.maxSets=2;
        di.poolSizeCount=1;
        di.pPoolSizes=&count;
        VK_CHECK(vkCreateDescriptorPool(device,&di,nullptr,&descriptors));
        VkDescriptorSetAllocateInfo si{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        si.descriptorPool=descriptors;
        si.descriptorSetCount=1;
        si.pSetLayouts=&layout;
        for (auto &set:sets) VK_CHECK(vkAllocateDescriptorSets(device,&si,&set));
        VkPipelineLayoutCreateInfo pl{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        pl.setLayoutCount=1;
        pl.pSetLayouts=&layout;
        VK_CHECK(vkCreatePipelineLayout(device,&pl,nullptr,&pipelineLayout));
        pipeline(Project,projectCode,degree,refined);
        pipeline(Scan,scanCode);
        pipeline(Scatter,scatterCode);
        pipeline(Order,orderCode);
        pipeline(Optimize,optimizeCode,degree);
        pipeline(Edit,editCode,degree);
        pipeline(Reduce,reduceCode);
        pipeline(ReducedOptimize,optimizeCode,degree);
        const char *profile=std::getenv("BSPLAT_VULKAN_PROFILE");
        if (profile && !std::strcmp(profile,"1") && timestampBits) {
            VkQueryPoolCreateInfo qp{VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO};
            qp.queryType=VK_QUERY_TYPE_TIMESTAMP;
            qp.queryCount=KernelCount*2;
            VK_CHECK(vkCreateQueryPool(device,&qp,nullptr,&queries));
        }
        std::fprintf(stderr,"BloodSplat Vulkan: %s\n",props.deviceName);
    }

    uint32_t maxBufferRange() const { return bufferRange; }

    // Grow scratch between submissions. No old contents survive reallocation.
    void ensure(Binding index, VkDeviceSize bytes) {
        if (bytes>buffers[index].bytes) reserve(index,bytes);
    }

    void reserve(Binding index, VkDeviceSize bytes) {
        Buffer &b=buffers[index];
        if (bytes==b.bytes) return;
        if (!bytes || bytes>bufferRange)
            throw std::runtime_error("storage buffer exceeds GPU limit");
        release(b);
        VkBufferCreateInfo bi{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bi.usage=VK_BUFFER_USAGE_STORAGE_BUFFER_BIT|VK_BUFFER_USAGE_TRANSFER_SRC_BIT|VK_BUFFER_USAGE_TRANSFER_DST_BIT;
        if (index==Counts) bi.usage|=VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT;
        bi.size=b.bytes=bytes;
        VK_CHECK(vkCreateBuffer(device,&bi,nullptr,&b.handle));
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(device,b.handle,&req);
        if (req.size>maxAllocation) throw std::runtime_error("aligned allocation exceeds GPU limit");
        constexpr VkMemoryPropertyFlags visible=VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT|VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
        constexpr VkMemoryPropertyFlags local=VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        VkMemoryAllocateInfo alloc{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        alloc.allocationSize=req.size;
        auto choose=[&](VkMemoryPropertyFlags wanted) {
            alloc.memoryTypeIndex=UINT32_MAX;
            for (uint32_t i=0;i<memory.memoryTypeCount;i++) {
                auto flags=memory.memoryTypes[i].propertyFlags;
                if ((req.memoryTypeBits&(1u<<i)) && (flags&wanted)==wanted &&
                    memory.memoryHeaps[memory.memoryTypes[i].heapIndex].size>=req.size) {
                    alloc.memoryTypeIndex=i;
                    if (index!=Transfers || (flags&VK_MEMORY_PROPERTY_HOST_CACHED_BIT)) break;
                }
            }
            return alloc.memoryTypeIndex!=UINT32_MAX;
        };
        // The mappable heap can be small and shared. Its exhaustion only
        // means this input needs the ordinary staged copy.
        const bool input=index==Targets || index==Bounds;
        bool mapped=input && choose(visible|local) &&
                    vkAllocateMemory(device,&alloc,nullptr,&b.memory)==VK_SUCCESS;
        if (!mapped) {
            b.memory=VK_NULL_HANDLE;
            mapped=index==Transfers;
            if (!choose(mapped ? visible : local)) throw std::runtime_error("no compatible GPU memory type");
            VK_CHECK(vkAllocateMemory(device,&alloc,nullptr,&b.memory));
        }
        VK_CHECK(vkBindBufferMemory(device,b.handle,b.memory,0));
        if (mapped) {
            void *ptr=nullptr;
            const VkResult result=vkMapMemory(device,b.memory,0,VK_WHOLE_SIZE,0,&ptr);
            if (result==VK_SUCCESS) b.mapping=ptr;
            else if (!input || result!=VK_ERROR_MEMORY_MAP_FAILED) VK_CHECK(result);
        }
        VkDescriptorBufferInfo info{b.handle,0,bytes};
        VkWriteDescriptorSet write{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        write.dstBinding=index==BandMoments ? Bounds : index;
        write.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        write.descriptorCount=1;
        write.pBufferInfo=&info;
        for (uint32_t i=0;i<2;i++) {
            if (index==Transfers || (index==Bounds && i==1) || (index==BandMoments && i==0)) continue;
            write.dstSet=sets[i];
            vkUpdateDescriptorSets(device,1,&write,0,nullptr);
        }
        VkDeviceSize total=0;
        for (const auto &buffer:buffers) total+=buffer.bytes;
        peakBytes=std::max(peakBytes,total);
    }

    // The first view carries the checkpoint's color rule. Specialize it
    // before recording commands. Even an inactive runtime branch can change
    // contraction and eventually change the parents selected for a split.
    Kernel prepareTiles(bool late, bool clearance, uint32_t degree, bool corrected, bool filtered) {
        const Kernel k=late ? LateTiles : Tiles;
        const uint32_t phase=(late ? 2u : clearance ? 1u : 0u) | (degree ? 4u : 0u) |
                             (corrected ? 8u : 0u) | (filtered ? 16u : 0u);
        if (!pipelines[k] || tilePhase[late]!=phase) {
            // submit() waits for the previous view's fence.
            vkDestroyPipeline(device,pipelines[k],nullptr);
            pipelines[k]=VK_NULL_HANDLE;
            pipeline(k,tilesCode,phase);
            tilePhase[late]=phase;
        }
        return k;
    }

    uint8_t *host() { return static_cast<uint8_t *>(buffers[Transfers].mapping); }
    // Null if this input still needs a copy from the transfer buffer.
    // The mapping may be write combined. Only write to it, in order.
    uint8_t *direct(Binding i) { return static_cast<uint8_t *>(buffers[i].mapping); }

    void barrier(bool indirect=false) {
        VkMemoryBarrier memoryBarrier{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        memoryBarrier.srcAccessMask=VK_ACCESS_SHADER_WRITE_BIT|VK_ACCESS_TRANSFER_WRITE_BIT;
        memoryBarrier.dstAccessMask=VK_ACCESS_SHADER_READ_BIT|VK_ACCESS_SHADER_WRITE_BIT|
                                    VK_ACCESS_TRANSFER_READ_BIT|VK_ACCESS_TRANSFER_WRITE_BIT;
        const auto stages=VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT|VK_PIPELINE_STAGE_TRANSFER_BIT;
        if (indirect) memoryBarrier.dstAccessMask|=VK_ACCESS_INDIRECT_COMMAND_READ_BIT;
        const auto dst=indirect ? stages|VK_PIPELINE_STAGE_DRAW_INDIRECT_BIT : stages;
        vkCmdPipelineBarrier(cmd,stages,dst,0,1,&memoryBarrier,0,nullptr,0,nullptr);
    }

    void record(uint32_t half) {
        VK_CHECK(vkResetCommandPool(device,pools[half],0));
        cmd=commands[half];
        VkCommandBufferBeginInfo info{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        info.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        VK_CHECK(vkBeginCommandBuffer(cmd,&info));
        bound=VK_NULL_HANDLE;
    }

    void begin() {
        record(0);
        dispatchCount=0;
        if (queries) vkCmdResetQueryPool(cmd,queries,0,2*KernelCount);
        barrier();
    }

    // Start the commands recorded since begin() and continue in the second
    // buffer. Call at most once before submit(), which waits for both. Until
    // then, neither reallocate a buffer nor write one the first half uses.
    void flush() {
        VK_CHECK(vkEndCommandBuffer(cmd));
        VkSubmitInfo info{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        info.commandBufferCount=1;
        info.pCommandBuffers=&cmd;
        VK_CHECK(vkQueueSubmit(queue,1,&info,VK_NULL_HANDLE));
        record(1);
        // Submission order extends this barrier to the first half.
        barrier();
    }

    void clear(Binding i) { vkCmdFillBuffer(cmd,buffers[i].handle,0,VK_WHOLE_SIZE,0); }
    void update(const void *frame, size_t bytes) { vkCmdUpdateBuffer(cmd,buffers[Frame].handle,0,bytes,frame); }
    void copy(Binding src, Binding dst, size_t bytes, size_t from=0, size_t to=0) {
        if (!bytes || from>buffers[src].bytes || bytes>buffers[src].bytes-from ||
            to>buffers[dst].bytes || bytes>buffers[dst].bytes-to)
            throw std::runtime_error("invalid Vulkan copy bounds");
        VkBufferCopy region{from,to,bytes};
        vkCmdCopyBuffer(cmd,buffers[src].handle,buffers[dst].handle,1,&region);
    }

    void dispatch(Kernel k, uint32_t groups, uint32_t rows=1) {
        if (groups>props.limits.maxComputeWorkGroupCount[0] || rows>props.limits.maxComputeWorkGroupCount[1])
            throw std::runtime_error("Vulkan dispatch exceeds device limits");
        const bool indirect=k==Reduce || k==ReducedOptimize || k==Optimize;
        barrier(indirect);
        VkDescriptorSet set=sets[k==Optimize || k==ReducedOptimize || k==Edit ? 1 : 0];
        if (bound!=set) {
            vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipelineLayout,0,1,&set,0,nullptr);
            bound=set;
        }
        vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipelines[k]);
        if (queries) vkCmdWriteTimestamp(cmd,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,queries,2*dispatchCount);
        if (indirect) {
            const uint32_t slot=k==Reduce ? 0 : k==ReducedOptimize ? 1 : 2;
            vkCmdDispatchIndirect(cmd,buffers[Counts].handle,16+slot*sizeof(VkDispatchIndirectCommand));
        } else vkCmdDispatch(cmd,groups,rows,1);
        if (queries) {
            vkCmdWriteTimestamp(cmd,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,queries,2*dispatchCount+1);
            dispatches[dispatchCount++]=k;
        }
    }

    void submit() {
        VkMemoryBarrier ready{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
        ready.srcAccessMask=VK_ACCESS_SHADER_WRITE_BIT|VK_ACCESS_TRANSFER_WRITE_BIT;
        ready.dstAccessMask=VK_ACCESS_HOST_READ_BIT;
        vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT|VK_PIPELINE_STAGE_TRANSFER_BIT,
                             VK_PIPELINE_STAGE_HOST_BIT,0,1,&ready,0,nullptr,0,nullptr);
        VK_CHECK(vkEndCommandBuffer(cmd));
        VK_CHECK(vkResetFences(device,1,&fence));
        VkSubmitInfo info{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        info.commandBufferCount=1;
        info.pCommandBuffers=&cmd;
        VK_CHECK(vkQueueSubmit(queue,1,&info,fence));
        VK_CHECK(vkWaitForFences(device,1,&fence,VK_TRUE,UINT64_MAX));
        if (queries && dispatchCount) {
            uint64_t ts[2*KernelCount]{};
            VK_CHECK(vkGetQueryPoolResults(device,queries,0,2*dispatchCount,sizeof(ts),ts,sizeof(uint64_t),
                                         VK_QUERY_RESULT_64_BIT|VK_QUERY_RESULT_WAIT_BIT));
            for (uint32_t i=0;i<dispatchCount;i++) {
                auto ticks=(ts[2*i+1]-ts[2*i])&(UINT64_MAX>>(64-timestampBits));
                elapsed[dispatches[i]]+=double(ticks)*props.limits.timestampPeriod/1e6;
                ++samples[dispatches[i]];
            }
        }
    }
};

#undef VK_CHECK
} // namespace bsplat
