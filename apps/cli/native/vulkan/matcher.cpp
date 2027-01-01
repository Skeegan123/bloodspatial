// Optional plug-in. Compile separately, so non-Vulkan builds do not need
// an SDK or a loader. One context per CLI run, shared read-only pipelines,
// and three bounded sets of in-flight buffers for the Blood worker pool.
#include <vulkan/vulkan.h>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <vector>
#include "shaders.h"

#ifdef _WIN32
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif

namespace {
constexpr size_t batchMax = 16;
constexpr size_t lensMax = 640;
constexpr size_t inputMax = 10 * lensMax;

// Shared by the byte and graph shaders. Scratch offsets count partial
// records (uvec2 or uvec4). Output offsets count rows, not bytes.
struct Shape {
    uint32_t na, nb, a, b, scratch, row;
};
static_assert(sizeof(Shape) == 6 * sizeof(uint32_t), "Unexpected Vulkan shape padding");

#define CHECK(expr) do { VkResult result = (expr); if (result != VK_SUCCESS) { \
    std::fprintf(stderr, "Vulkan %s failed (%d)\n", #expr, int(result)); return false; \
} } while (0)

bool extension(const std::vector<VkExtensionProperties>& list, const char *name) {
    for (const auto& entry : list)
        if (std::strcmp(entry.extensionName,name) == 0) return true;
    return false;
}

struct Buffer {
    VkBuffer handle{};
    VkDeviceMemory memory{};
    VkDeviceSize capacity{};
    void *mapping{};

    void reset(VkDevice device) {
        if (mapping) vkUnmapMemory(device,memory);
        vkDestroyBuffer(device,handle,nullptr);
        vkFreeMemory(device,memory,nullptr);
        *this = {};
    }

    bool reserve(VkDevice device, const VkPhysicalDeviceMemoryProperties& types, VkDeviceSize size, bool host) {
        if (capacity >= size) return true;
        reset(device);
        VkBufferCreateInfo info{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        info.size = (size + 65535) & ~VkDeviceSize(65535);
        info.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
                     (host ? VK_BUFFER_USAGE_TRANSFER_SRC_BIT : VK_BUFFER_USAGE_TRANSFER_DST_BIT);
        CHECK(vkCreateBuffer(device, &info, nullptr, &handle));
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(device,handle,&req);
        VkMemoryPropertyFlags wanted = host ? VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
            VK_MEMORY_PROPERTY_HOST_COHERENT_BIT : VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        VkMemoryAllocateInfo alloc{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        alloc.allocationSize = req.size;
        uint32_t i = 0;
        while (i < types.memoryTypeCount &&
               (!(req.memoryTypeBits & (1u << i)) || (types.memoryTypes[i].propertyFlags & wanted) != wanted)) ++i;
        if (i == types.memoryTypeCount) return false;
        alloc.memoryTypeIndex = i;
        CHECK(vkAllocateMemory(device,&alloc,nullptr,&memory));
        CHECK(vkBindBufferMemory(device,handle,memory,0));
        if (host) CHECK(vkMapMemory(device,memory,0,VK_WHOLE_SIZE,0,&mapping));
        capacity = info.size;
        return true;
    }
};

struct Slot {
    std::mutex lock;
    VkCommandPool pool{};
    VkCommandBuffer commands{};
    VkDescriptorSet descriptors{};
    VkFence fence{};
    Buffer host, data;

    bool init(VkDevice device, uint32_t family, VkDescriptorPool sets, VkDescriptorSetLayout layout) {
        VkCommandPoolCreateInfo info{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        info.queueFamilyIndex = family;
        CHECK(vkCreateCommandPool(device,&info,nullptr,&pool));
        VkCommandBufferAllocateInfo cmd{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        cmd.commandPool = pool;
        cmd.commandBufferCount = 1;
        CHECK(vkAllocateCommandBuffers(device,&cmd,&commands));
        VkDescriptorSetAllocateInfo set{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        set.descriptorPool = sets;
        set.descriptorSetCount = 1;
        set.pSetLayouts = &layout;
        CHECK(vkAllocateDescriptorSets(device,&set,&descriptors));
        VkFenceCreateInfo f{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        CHECK(vkCreateFence(device,&f,nullptr,&fence));
        return true;
    }

    void reset(VkDevice device) {
        host.reset(device);
        data.reset(device);
        vkDestroyCommandPool(device,pool,nullptr);
        vkDestroyFence(device,fence,nullptr);
    }
};

struct Context {
    static constexpr unsigned depth = 3;
    VkInstance instance{};
    VkPhysicalDevice physical{};
    VkDevice device{};
    VkPhysicalDeviceMemoryProperties memory{};
    VkPhysicalDeviceLimits limits{};
    VkQueue queue{};
    std::mutex submission;
    uint32_t family{};
    VkDescriptorPool sets{};
    VkDescriptorSetLayout layout{};
    VkPipelineLayout pipelineLayout{};
    VkPipeline search{}, finish{}, rank{}, resolve{};
    Slot slots[depth];
    std::atomic<unsigned> ticket{};

    ~Context() {
        if (device) {
            vkDeviceWaitIdle(device);
            for (auto& slot : slots) slot.reset(device);
            vkDestroyPipeline(device,resolve,nullptr);
            vkDestroyPipeline(device,rank,nullptr);
            vkDestroyPipeline(device,finish,nullptr);
            vkDestroyPipeline(device,search,nullptr);
            vkDestroyPipelineLayout(device,pipelineLayout,nullptr);
            vkDestroyDescriptorPool(device,sets,nullptr);
            vkDestroyDescriptorSetLayout(device,layout,nullptr);
            vkDestroyDevice(device,nullptr);
        }
        if (instance) vkDestroyInstance(instance,nullptr);
    }

    bool choose() {
        uint32_t count = 0;
        CHECK(vkEnumeratePhysicalDevices(instance,&count,nullptr));
        std::vector<VkPhysicalDevice> devices(count);
        CHECK(vkEnumeratePhysicalDevices(instance,&count,devices.data()));
        int priority = 0;
        for (auto gpu : devices) {
            VkPhysicalDeviceProperties props{};
            vkGetPhysicalDeviceProperties(gpu,&props);
            // An explicit GPU run must not quietly benchmark a CPU driver.
            int score = props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ? 3 :
                        props.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ? 2 :
                        props.deviceType == VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU ? 1 : 0;
            if (score <= priority || props.apiVersion < VK_API_VERSION_1_1) continue;
            uint32_t n = 0;
            vkGetPhysicalDeviceQueueFamilyProperties(gpu,&n,nullptr);
            std::vector<VkQueueFamilyProperties> queues(n);
            vkGetPhysicalDeviceQueueFamilyProperties(gpu,&n,queues.data());
            for (uint32_t i = 0; i < n; ++i) {
                if (!(queues[i].queueFlags & VK_QUEUE_COMPUTE_BIT)) continue;
                physical = gpu;
                family = i;
                limits = props.limits;
                priority = score;
                break;
            }
        }
        return physical != VK_NULL_HANDLE;
    }

    bool pipeline(const uint32_t *code, size_t bytes, VkPipeline *out) {
        VkShaderModuleCreateInfo info{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        info.codeSize = bytes;
        info.pCode = code;
        VkShaderModule module{};
        CHECK(vkCreateShaderModule(device,&info,nullptr,&module));
        VkComputePipelineCreateInfo compute{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        compute.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        compute.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
        compute.stage.module = module;
        compute.stage.pName = "main";
        compute.layout = pipelineLayout;
        VkResult created = vkCreateComputePipelines(device,VK_NULL_HANDLE,1,&compute,nullptr,out);
        vkDestroyShaderModule(device,module,nullptr);
        CHECK(created);
        return true;
    }

    bool init() {
        uint32_t count = 0;
        CHECK(vkEnumerateInstanceExtensionProperties(nullptr,&count,nullptr));
        std::vector<VkExtensionProperties> ext(count);
        CHECK(vkEnumerateInstanceExtensionProperties(nullptr,&count,ext.data()));
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.pApplicationName = "Blood SfM";
        app.apiVersion = VK_API_VERSION_1_1;
        VkInstanceCreateInfo inst{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        inst.pApplicationInfo = &app;
        const char *portability = "VK_KHR_portability_enumeration";
        if (extension(ext,portability)) {
            inst.enabledExtensionCount = 1;
            inst.ppEnabledExtensionNames = &portability;
            inst.flags |= VK_INSTANCE_CREATE_ENUMERATE_PORTABILITY_BIT_KHR;
        }
        CHECK(vkCreateInstance(&inst,nullptr,&instance));
        if (!choose()) return false;
        vkGetPhysicalDeviceMemoryProperties(physical,&memory);
        CHECK(vkEnumerateDeviceExtensionProperties(physical,nullptr,&count,nullptr));
        ext.resize(count);
        CHECK(vkEnumerateDeviceExtensionProperties(physical,nullptr,&count,ext.data()));
        const char *subset = "VK_KHR_portability_subset";
        const float priority = 1.f;
        VkDeviceQueueCreateInfo q{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        q.queueFamilyIndex = family;
        q.queueCount = 1;
        q.pQueuePriorities = &priority;
        VkDeviceCreateInfo dev{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        dev.queueCreateInfoCount = 1;
        dev.pQueueCreateInfos = &q;
        if (extension(ext,subset)) {
            dev.enabledExtensionCount = 1;
            dev.ppEnabledExtensionNames = &subset;
        }
        CHECK(vkCreateDevice(physical,&dev,nullptr,&device));
        vkGetDeviceQueue(device,family,0,&queue);

        VkDescriptorSetLayoutBinding bindings[4]{};
        for (uint32_t i = 0; i < 4; ++i)
            bindings[i] = {i,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
        VkDescriptorSetLayoutCreateInfo desc{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        desc.bindingCount = 4;
        desc.pBindings = bindings;
        CHECK(vkCreateDescriptorSetLayout(device,&desc,nullptr,&layout));
        VkDescriptorPoolSize size{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,4*depth};
        VkDescriptorPoolCreateInfo pool{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pool.maxSets = depth;
        pool.poolSizeCount = 1;
        pool.pPoolSizes = &size;
        CHECK(vkCreateDescriptorPool(device,&pool,nullptr,&sets));
        VkPipelineLayoutCreateInfo pl{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        VkPushConstantRange range{VK_SHADER_STAGE_COMPUTE_BIT,0,2*sizeof(uint32_t)};
        pl.pushConstantRangeCount = 1;
        pl.pPushConstantRanges = &range;
        pl.setLayoutCount = 1;
        pl.pSetLayouts = &layout;
        CHECK(vkCreatePipelineLayout(device,&pl,nullptr,&pipelineLayout));
        if (!pipeline(searchCode,sizeof(searchCode),&search) || !pipeline(finishCode,sizeof(finishCode),&finish))
            return false;
        // Graph proposals are optional even on drivers with byte matching.
        if (pipeline(rankCode,sizeof(rankCode),&rank))
            pipeline(resolveCode,sizeof(resolveCode),&resolve);
        for (auto& slot : slots)
            if (!slot.init(device,family,sets,layout)) return false;
        return true;
    }

    bool submit(const uint8_t *a, size_t na, const uint8_t *b, size_t nb,
                const uint32_t *jobs, size_t count, uint32_t *out, bool graph = false) {
        // Keep large graph buffers on one slot. Upload the shared matrix
        // once and reuse bounded scratch across groups of unequal pairs.
        unsigned index = graph || count > 1 ? 0 : ticket.fetch_add(1, std::memory_order_relaxed) % depth;
        Slot& slot = slots[index];
        std::lock_guard<std::mutex> guard(slot.lock);
        struct Group { uint32_t start, nx, ny, groups, count; };
        Shape local[batchMax];
        Group single{};
        std::vector<Shape> large;
        std::vector<Group> ranges;
        if (graph) {
            if (!rank || !resolve) return false;
            large.resize(count);
            ranges.resize(count);
        }
        Shape *shapes = graph ? large.data() : local;
        Group *batches = graph ? ranges.data() : &single;
        size_t last = 0;
        uint32_t partial = 0, rows = 0, peak = 0;
        const bool both = !graph || !nb;
        const uint32_t width = both ? 64 : 32;
        for (uint32_t i = 0; i < count; ++i) {
            const uint32_t *job = jobs + 4 * i;
            uint32_t ja = job[0], jna = job[1], jb = job[2], jnb = job[3];
            if (graph && nb) jb += uint32_t(na);
            uint32_t x = (jna + 31) / 32, y = (jnb + 31) / 32, n = jna + (both ? jnb : 0);
            uint32_t tile = x*y*width;
            if (graph && (partial+tile > (1u<<20) || batches[last].count == 128)) {
                batches[++last].start = i;
                partial = 0;
            }
            shapes[i] = {jna, jnb, ja, jb, partial, rows};
            partial += tile;
            if (partial > peak) peak = partial;
            rows += n;
            auto& batch = batches[last];
            ++batch.count;
            if (x > batch.nx) batch.nx = x;
            if (y > batch.ny) batch.ny = y;
            uint32_t g = (n + 63) / 64;
            if (g > batch.groups) batch.groups = g;
        }
        const size_t rowBytes = graph ? 512 : 128;
        VkDeviceSize input = VkDeviceSize(na + nb) * rowBytes;
        VkDeviceSize shapeBytes = VkDeviceSize(count) * sizeof(Shape);
        VkDeviceSize output = VkDeviceSize(rows) * (graph ? 4 : 12);
        VkDeviceSize scratch = VkDeviceSize(peak) * (graph ? 16 : 8);
        VkDeviceSize mask = limits.minStorageBufferOffsetAlignment - 1;
        VkDeviceSize shapeOffset = (input + mask) & ~mask;
        VkDeviceSize scratchOffset = (shapeOffset + shapeBytes + mask) & ~mask;
        VkDeviceSize hostBytes = input + shapeBytes;
        if (output > hostBytes) hostBytes = output;
        // All grids fit Vulkan's required minimum of 65535 per axis.
        if (input > limits.maxStorageBufferRange || shapeBytes > limits.maxStorageBufferRange ||
            scratch > limits.maxStorageBufferRange || output > limits.maxStorageBufferRange) return false;
        if (!slot.host.reserve(device,memory,hostBytes,true) ||
            !slot.data.reserve(device,memory,scratchOffset+scratch,false)) return false;
        CHECK(vkResetCommandPool(device,slot.pool,0));
        CHECK(vkResetFences(device,1,&slot.fence));
        std::memcpy(slot.host.mapping,a,na*rowBytes);
        if (nb) std::memcpy(static_cast<uint8_t *>(slot.host.mapping)+na*rowBytes,b,nb*rowBytes);
        std::memcpy(static_cast<uint8_t *>(slot.host.mapping)+input,shapes,shapeBytes);
        VkDescriptorBufferInfo buffers[] = {
            {slot.data.handle,0,input},
            {slot.data.handle,scratchOffset,scratch},
            {slot.host.handle,0,output},
            {slot.data.handle,shapeOffset,shapeBytes},
        };
        VkWriteDescriptorSet writes[4]{};
        for (uint32_t i = 0; i < 4; ++i) {
            writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            writes[i].dstSet = slot.descriptors;
            writes[i].dstBinding = i;
            writes[i].descriptorCount = 1;
            writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            writes[i].pBufferInfo = &buffers[i];
        }
        vkUpdateDescriptorSets(device,4,writes,0,nullptr);
        auto cmd = slot.commands;
        VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        begin.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        CHECK(vkBeginCommandBuffer(cmd,&begin));
        auto barrier = [cmd](VkPipelineStageFlags src, VkAccessFlags write,
                             VkPipelineStageFlags dst, VkAccessFlags read) {
            VkMemoryBarrier m{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
            m.srcAccessMask = write;
            m.dstAccessMask = read;
            vkCmdPipelineBarrier(cmd,src,dst,0,1,&m,0,nullptr,0,nullptr);
        };
        constexpr auto compute = VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT;
        // Read input and job shapes once from mapped memory. The final kernel
        // reuses that host buffer for the result after the transfer completes.
        VkBufferCopy copies[2] = {
            {0,0,input},
            {input,shapeOffset,shapeBytes},
        };
        vkCmdCopyBuffer(cmd,slot.host.handle,slot.data.handle,2,copies);
        barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,VK_ACCESS_TRANSFER_WRITE_BIT,compute,VK_ACCESS_SHADER_READ_BIT);
        vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipelineLayout,0,1,&slot.descriptors,0,nullptr);
        for (size_t i = 0; i <= last; ++i) {
            const auto& batch = batches[i];
            if (i) barrier(compute,VK_ACCESS_SHADER_READ_BIT,compute,VK_ACCESS_SHADER_WRITE_BIT);
            if (graph) {
                const uint32_t range[] = {batch.start, uint32_t(both)};
                vkCmdPushConstants(cmd,pipelineLayout,VK_SHADER_STAGE_COMPUTE_BIT,0,sizeof(range),range);
            }
            vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,graph ? rank : search);
            vkCmdDispatch(cmd,batch.nx,batch.ny,batch.count);
            barrier(compute,VK_ACCESS_SHADER_WRITE_BIT,compute,VK_ACCESS_SHADER_READ_BIT);
            vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,graph ? resolve : finish);
            vkCmdDispatch(cmd,batch.groups,1,batch.count);
        }
        barrier(compute,VK_ACCESS_SHADER_WRITE_BIT,VK_PIPELINE_STAGE_HOST_BIT,VK_ACCESS_HOST_READ_BIT);
        CHECK(vkEndCommandBuffer(cmd));
        VkSubmitInfo info{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        info.commandBufferCount = 1;
        info.pCommandBuffers = &cmd;
        {
            std::lock_guard<std::mutex> lock(submission);
            CHECK(vkQueueSubmit(queue,1,&info,slot.fence));
        }
        CHECK(vkWaitForFences(device,1,&slot.fence,VK_TRUE,UINT64_MAX));
        std::memcpy(out,slot.host.mapping,output);
        return true;
    }
};
Context& context() {
    // Repeated walk probes must keep the device that owns the mapped slots.
    // An unsuccessful initialization unwinds before another probe can retry.
    auto create = [] {
        auto next = std::make_unique<Context>();
        if (!next->init()) throw std::runtime_error("Vulkan matcher unavailable");
        return next;
    };
#ifdef _WIN32
    // The host keeps this DLL loaded for the process lifetime. Calling the
    // driver from a static destructor during DLL_PROCESS_DETACH can crash.
    // Let Windows reclaim the single context when the process exits.
    static Context* const instance = create().release();
#else
    static const auto instance = create();
#endif
    return *instance;
}
} // namespace

API int bsfm_vk_init_v1() {
    try { (void)context(); return 1; } catch (...) { return 0; }
}

API int bsfm_vk_nearest_v1(const uint8_t *a, size_t na, const uint8_t *b, size_t nb, uint32_t *out) {
    if (!a || !b || !out || na < 2 || nb < 2 || na > 16384 || nb > 16384) return 0;
    const uint32_t job[] = {0, uint32_t(na), uint32_t(na), uint32_t(nb)};
    try { return context().submit(a,na,b,nb,job,1,out); } catch (...) { return 0; }
}

API int bsfm_vk_batch_v1(const uint8_t *input, size_t rows, const uint32_t *jobs, size_t count, uint32_t *out) {
    if (!input || !jobs || !out || !rows || rows > inputMax || !count || count > batchMax) return 0;
    for (size_t i = 0; i < count; ++i) {
        size_t a = jobs[4*i], na = jobs[4*i+1], b = jobs[4*i+2], nb = jobs[4*i+3];
        if (na < 2 || na > lensMax || a > rows || na > rows-a ||
            nb < 2 || nb > lensMax || b > rows || nb > rows-b) return 0;
    }
    try { return context().submit(input,rows,nullptr,0,jobs,count,out); } catch (...) { return 0; }
}

API int bsfm_vk_rank_v1(const float *a, size_t la, const float *b, size_t lb,
                        const uint32_t *jobs, size_t len, uint32_t *out, size_t words) {
    // A failed or oversized request goes back to the ordered CPU matcher.
    if (!a || !la || la%128 || lb%128 || (lb && !b) || !jobs || !out ||
        !len || len%4 || len > 4*65536 || la > (32u<<20) || lb > (32u<<20)-la ||
        words > (16u<<20)) return 0;
    size_t rows = 0;
    for (size_t i=0; i<len; i+=4) {
        size_t x=jobs[i], m=jobs[i+1], y=jobs[i+2], n=jobs[i+3];
        if (m<32 || m>4096 || n<32 || n>4096 || x>la/128 || m>la/128-x ||
            y>(lb ? lb : la)/128 || n>(lb ? lb : la)/128-y) return 0;
        rows += m+(lb ? 0 : n);
    }
    if (rows != words) return 0;
    try {
        return context().submit(reinterpret_cast<const uint8_t *>(a),la/128,
                                reinterpret_cast<const uint8_t *>(b),lb/128,jobs,len/4,out,true);
    } catch (...) { return 0; }
}
